from __future__ import annotations

import json
import shlex
import subprocess
from typing import Protocol

from backend.configs.model_runtime import RERANK_COMMAND, RERANK_MODEL
from backend.configs.settings import Settings, get_settings
from backend.transcript_rag.dtos.contracts import RetrievedTranscriptChunk


class TranscriptRerankProviderError(RuntimeError):
    pass


class TranscriptRerankProvider(Protocol):
    provider_name: str
    model_name: str

    def rerank(
        self,
        *,
        query: str,
        candidates: list[RetrievedTranscriptChunk],
        output_k: int,
    ) -> list[RetrievedTranscriptChunk]:
        ...


class LocalTranscriptRerankProvider:
    provider_name = "local-model-rerank"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        command_template: str = RERANK_COMMAND,
        model_name: str = RERANK_MODEL,
    ) -> None:
        self.settings = settings or get_settings()
        self.command_template = command_template
        self.model_name = model_name

    def rerank(
        self,
        *,
        query: str,
        candidates: list[RetrievedTranscriptChunk],
        output_k: int,
    ) -> list[RetrievedTranscriptChunk]:
        if not candidates:
            return []
        payload = {
            "model": self.model_name,
            "query": query,
            "chunks": [
                {
                    "chunkId": item.record.chunk_id,
                    "sourceType": "transcript",
                    "sectionType": "transcript.chunk",
                    "text": item.record.text,
                    "score": float(item.score),
                }
                for item in candidates
            ],
            "outputK": output_k,
        }
        try:
            completed = subprocess.run(
                shlex.split(self.command_template),
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                timeout=self.settings.transcript_rag_rerank_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TranscriptRerankProviderError("Transcript reranker timed out.") from exc
        except OSError as exc:
            raise TranscriptRerankProviderError(
                "Transcript reranker could not start."
            ) from exc
        if completed.returncode != 0:
            raise TranscriptRerankProviderError("Transcript reranker failed.")
        try:
            response = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise TranscriptRerankProviderError(
                "Transcript reranker returned invalid JSON."
            ) from exc
        ranked_ids = response.get("rankedChunkIds")
        if not isinstance(ranked_ids, list):
            raise TranscriptRerankProviderError(
                "Transcript reranker did not return rankedChunkIds."
            )
        by_id = {item.record.chunk_id: item for item in candidates}
        ranked = [
            by_id[chunk_id]
            for chunk_id in ranked_ids
            if isinstance(chunk_id, str) and chunk_id in by_id
        ]
        seen = {item.record.chunk_id for item in ranked}
        ranked.extend(
            item for item in candidates if item.record.chunk_id not in seen
        )
        return ranked[:output_k]


def get_transcript_rerank_provider(
    settings: Settings | None = None,
) -> TranscriptRerankProvider:
    return LocalTranscriptRerankProvider(settings or get_settings())
