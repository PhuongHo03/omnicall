from __future__ import annotations

import time

from backend.configs.settings import Settings, get_settings
from backend.providers.embedding_provider import (
    EmbeddingProviderError,
    TextEmbeddingProvider,
    get_embedding_provider,
)
from backend.transcript_rag.configs.settings import TranscriptRAGSettings
from backend.transcript_rag.dtos.contracts import RetrievedTranscriptChunk
from backend.transcript_rag.providers.rerank_provider import (
    TranscriptRerankProvider,
    TranscriptRerankProviderError,
    get_transcript_rerank_provider,
)
from backend.transcript_rag.providers.vector_provider import (
    TranscriptVectorProvider,
    TranscriptVectorProviderError,
    get_transcript_vector_provider,
)
from backend.transcript_rag.repositories.transcript_repository import (
    TranscriptRAGRepository,
)


class TranscriptRetrievalService:
    def __init__(
        self,
        session,
        *,
        embedding_provider: TextEmbeddingProvider | None = None,
        vector_provider: TranscriptVectorProvider | None = None,
        rerank_provider: TranscriptRerankProvider | None = None,
        settings: Settings | None = None,
        transcript_settings: TranscriptRAGSettings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.transcript_settings = transcript_settings or TranscriptRAGSettings.from_app_settings(
            self.settings
        )
        self.repository = TranscriptRAGRepository(session)
        self.embedding_provider = embedding_provider or get_embedding_provider(self.settings)
        self.vector_provider = vector_provider or get_transcript_vector_provider(
            self.settings, self.transcript_settings
        )
        self.rerank_provider = rerank_provider or get_transcript_rerank_provider(
            self.settings
        )
        self.last_metadata: dict = {}

    def retrieve(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        query: str,
    ) -> list:
        started = time.perf_counter()
        candidate_limit = self.transcript_settings.candidate_limit
        lexical_started = time.perf_counter()
        lexical_rows = self.repository.lexical_search(
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
            query=query,
            limit=candidate_limit,
        )
        lexical = [
            RetrievedTranscriptChunk(
                record=record,
                score=score,
                lexical_rank=rank,
            )
            for rank, (record, score) in enumerate(lexical_rows, start=1)
        ]
        lexical_duration = _elapsed_ms(lexical_started)

        embedding_started = time.perf_counter()
        embedding_error: str | None = None
        query_vector: list[float] = []
        try:
            query_vector = self.embedding_provider.embed_text(query).vector
        except EmbeddingProviderError as exc:
            embedding_error = str(exc)
        embedding_duration = _elapsed_ms(embedding_started)

        vector_started = time.perf_counter()
        vector_error: str | None = None
        vector: list[RetrievedTranscriptChunk] = []
        if query_vector and self.vector_provider.enabled:
            try:
                hits = self.vector_provider.search(
                    meeting_id=meeting_id,
                    query_vector=query_vector,
                    limit=candidate_limit,
                )
                records = self.repository.list_by_chunk_ids(
                    meeting_id=meeting_id,
                    owner_user_id=owner_user_id,
                    chunk_ids=[hit.chunk_id for hit in hits],
                )
                score_by_id = {hit.chunk_id: hit.score for hit in hits}
                rank_by_id = {
                    hit.chunk_id: rank for rank, hit in enumerate(hits, start=1)
                }
                vector = [
                    RetrievedTranscriptChunk(
                        record=record,
                        score=score_by_id.get(record.chunk_id, 0.0),
                        vector_rank=rank_by_id.get(record.chunk_id),
                    )
                    for record in records
                ]
            except TranscriptVectorProviderError as exc:
                vector_error = str(exc)
        vector_duration = _elapsed_ms(vector_started)

        fused = _rrf(
            lexical,
            vector,
            limit=candidate_limit,
            rrf_k=self.transcript_settings.rrf_k,
            vector_weight=self.transcript_settings.vector_weight,
        )[: self.transcript_settings.rerank_candidate_limit]
        rerank_started = time.perf_counter()
        rerank_error: str | None = None
        try:
            reranked = self.rerank_provider.rerank(
                query=query,
                candidates=fused,
                output_k=min(
                    self.transcript_settings.rerank_output_k,
                    len(fused),
                ),
            )
            rerank_status = "reranked"
        except TranscriptRerankProviderError as exc:
            rerank_error = str(exc)
            reranked = fused[: self.transcript_settings.rerank_output_k]
            rerank_status = "fallback_rrf"
        rerank_duration = _elapsed_ms(rerank_started)

        primary_records = [item.record for item in reranked]
        expanded = self.repository.expand_neighbors(
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
            chunks=primary_records,
            max_chunks=self.transcript_settings.context_max_chunks,
        )
        self.last_metadata = {
            "lexical": {
                "candidateCount": len(lexical),
                "durationMs": lexical_duration,
            },
            "embedding": {
                "provider": self.embedding_provider.provider_name,
                "model": self.embedding_provider.model_name,
                "status": "failed" if embedding_error else "ready",
                "error": embedding_error,
                "durationMs": embedding_duration,
            },
            "vector": {
                "provider": self.vector_provider.provider_name,
                "candidateCount": len(vector),
                "status": (
                    "failed"
                    if vector_error
                    else "ready"
                    if vector
                    else "unavailable"
                ),
                "error": vector_error,
                "durationMs": vector_duration,
            },
            "fusion": {
                "candidateCount": len(fused),
                "rrfK": self.transcript_settings.rrf_k,
                "vectorWeight": self.transcript_settings.vector_weight,
            },
            "rerank": {
                "provider": self.rerank_provider.provider_name,
                "model": self.rerank_provider.model_name,
                "status": rerank_status,
                "error": rerank_error,
                "inputCount": len(fused),
                "outputCount": len(reranked),
                "durationMs": rerank_duration,
            },
            "primaryChunkIds": [record.chunk_id for record in primary_records],
            "expandedChunkIds": [record.chunk_id for record in expanded],
            "durationMs": _elapsed_ms(started),
        }
        return expanded


def _rrf(
    lexical: list[RetrievedTranscriptChunk],
    vector: list[RetrievedTranscriptChunk],
    *,
    limit: int,
    rrf_k: int,
    vector_weight: float,
) -> list[RetrievedTranscriptChunk]:
    state: dict[str, dict] = {}
    for source, candidates, weight in (("lexical", lexical, 1.0), ("vector", vector, vector_weight)):
        for rank, candidate in enumerate(candidates, start=1):
            item = state.setdefault(
                candidate.record.chunk_id,
                {
                    "record": candidate.record,
                    "score": 0.0,
                    "raw": candidate.score,
                    "lexical_rank": None,
                    "vector_rank": None,
                },
            )
            item["score"] += weight / (rrf_k + rank)
            item["raw"] = max(float(item["raw"]), float(candidate.score))
            item[f"{source}_rank"] = rank
    ranked = sorted(
        state.values(),
        key=lambda item: (
            -float(item["score"]),
            -float(item["raw"]),
            item["record"].sequence_no,
        ),
    )
    return [
        RetrievedTranscriptChunk(
            record=item["record"],
            score=float(item["score"]),
            lexical_rank=item["lexical_rank"],
            vector_rank=item["vector_rank"],
        )
        for item in ranked[:limit]
    ]


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
