from __future__ import annotations

import hashlib
import json
from dataclasses import replace

from backend.configs.settings import Settings, get_settings
from backend.providers.embedding_provider import (
    EmbeddingProviderError,
    TextEmbeddingProvider,
    get_embedding_provider,
)
from backend.transcript_rag.configs.settings import TranscriptRAGSettings
from backend.transcript_rag.providers.vector_provider import (
    TranscriptVectorProvider,
    TranscriptVectorProviderError,
    get_transcript_vector_provider,
)
from backend.transcript_rag.repositories.transcript_repository import (
    TranscriptRAGRepository,
)
from backend.transcript_rag.services.chunking import TranscriptChunkingService


TRANSCRIPT_RAG_CONTRACT = "transcript-rag.v1"


class TranscriptRAGIndexService:
    def __init__(
        self,
        session,
        *,
        embedding_provider: TextEmbeddingProvider | None = None,
        vector_provider: TranscriptVectorProvider | None = None,
        settings: Settings | None = None,
        transcript_settings: TranscriptRAGSettings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.transcript_settings = transcript_settings or TranscriptRAGSettings.from_app_settings(
            self.settings
        )
        self.repository = TranscriptRAGRepository(session)
        self.embedding_provider = embedding_provider or get_embedding_provider(self.settings)
        self.vector_provider = vector_provider or get_transcript_vector_provider(
            self.settings, self.transcript_settings
        )
        self.chunking = TranscriptChunkingService(self.transcript_settings)
        self.last_metadata: dict = {}

    def rebuild(
        self,
        *,
        meeting,
        segments: list,
        language: str | None,
    ) -> dict:
        if not self.transcript_settings.enabled:
            self.last_metadata = {"status": "disabled"}
            return self.last_metadata
        generation = _generation(
            segments,
            embedding_identity=_embedding_identity(self.embedding_provider),
        )
        index = self.repository.begin_rebuild(
            meeting_id=meeting.id,
            generation=generation,
            transcript_version=TRANSCRIPT_RAG_CONTRACT,
        )
        segment_records = self.repository.replace_segments(
            meeting_id=meeting.id,
            transcript_version=TRANSCRIPT_RAG_CONTRACT,
            language=language,
            segments=segments,
        )
        drafts = self.chunking.build(
            meeting_title=meeting.title,
            segments=segments,
            language=language,
        )
        if not drafts:
            self.repository.replace_chunks(
                meeting_id=meeting.id,
                generation=generation,
                transcript_version=TRANSCRIPT_RAG_CONTRACT,
                chunks=[],
                metadata={"contract": TRANSCRIPT_RAG_CONTRACT},
            )
            self.repository.finish_rebuild(
                index,
                status="failed",
                vector_status="unavailable",
                chunk_count=0,
                segment_count=len(segment_records),
                embedding_provider=None,
                embedding_model=None,
                embedding_dimensions=None,
                error="transcript_has_no_searchable_text",
            )
            self.last_metadata = {
                "status": "failed",
                "generation": generation,
                "chunkCount": 0,
                "segmentCount": len(segment_records),
            }
            return self.last_metadata

        embedding_error: str | None = None
        try:
            embeddings = self.embedding_provider.embed_texts(
                [draft.retrieval_text for draft in drafts]
            )
            drafts = [
                replace(draft, embedding=tuple(embedding.vector))
                for draft, embedding in zip(drafts, embeddings, strict=True)
            ]
        except (EmbeddingProviderError, ValueError) as exc:
            embedding_error = str(exc)

        records = self.repository.replace_chunks(
            meeting_id=meeting.id,
            generation=generation,
            transcript_version=TRANSCRIPT_RAG_CONTRACT,
            chunks=drafts,
            metadata={
                "contract": TRANSCRIPT_RAG_CONTRACT,
                "language": language,
                "embeddingIdentity": _embedding_identity(self.embedding_provider),
            },
        )
        vector_status = "unavailable"
        vector_error: str | None = None
        vector_metadata = {
            "provider": self.vector_provider.provider_name,
            "status": "unavailable",
            "chunkCount": 0,
        }
        if embedding_error is None and self.vector_provider.enabled:
            try:
                vector_metadata = self.vector_provider.upsert(
                    meeting_id=meeting.id,
                    chunks=records,
                )
                vector_status = "ready"
            except TranscriptVectorProviderError as exc:
                vector_status = "failed"
                vector_error = str(exc)
        elif embedding_error is not None:
            vector_status = "failed"

        error = embedding_error or vector_error
        status = "ready" if vector_status == "ready" else "degraded"
        dimensions = next(
            (
                len(record.embedding)
                for record in records
                if isinstance(record.embedding, list)
            ),
            None,
        )
        self.repository.finish_rebuild(
            index,
            status=status,
            vector_status=vector_status,
            chunk_count=len(records),
            segment_count=len(segment_records),
            embedding_provider=(
                self.embedding_provider.provider_name if embedding_error is None else None
            ),
            embedding_model=(
                self.embedding_provider.model_name if embedding_error is None else None
            ),
            embedding_dimensions=dimensions,
            error=error,
        )
        self.last_metadata = {
            "status": status,
            "generation": generation,
            "chunkCount": len(records),
            "segmentCount": len(segment_records),
            "embeddingStatus": "failed" if embedding_error else "ready",
            "embeddingError": embedding_error,
            "vectorStatus": vector_status,
            "vectorError": vector_error,
            "vector": vector_metadata,
            "contract": TRANSCRIPT_RAG_CONTRACT,
        }
        return self.last_metadata


def _embedding_identity(provider) -> str:
    return (
        f"{provider.provider_name}:{provider.model_name}:"
        f"{getattr(provider, 'contract_version', 'v1')}:"
        f"{getattr(provider, 'expected_dimensions', getattr(provider, 'dimensions', 0))}"
    )


def _generation(segments: list, *, embedding_identity: str) -> str:
    material = {
        "contract": TRANSCRIPT_RAG_CONTRACT,
        "embedding": embedding_identity,
        "segments": [
            {
                "id": getattr(segment, "id", None),
                "speaker": getattr(segment, "speaker", None),
                "startMs": getattr(segment, "start_ms", None),
                "endMs": getattr(segment, "end_ms", None),
                "text": getattr(segment, "text", None),
            }
            for segment in segments
        ],
    }
    return hashlib.sha256(
        json.dumps(
            material,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()[:64]
