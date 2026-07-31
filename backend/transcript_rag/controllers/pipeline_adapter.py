from __future__ import annotations

from backend.dtos.chat_pipeline import ChatPipelineResult
from backend.transcript_rag.services.pipeline import TranscriptRAGPipeline


class TranscriptRAGPipelineAdapter:
    """Adapt the isolated transcript pipeline to the durable chat contract."""

    def __init__(self, pipeline: TranscriptRAGPipeline) -> None:
        self.pipeline = pipeline

    def is_available(
        self, *, meeting_id: str, owner_user_id: str | None = None
    ) -> bool:
        return self.pipeline.is_available(
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
        )

    def run(self, **kwargs) -> ChatPipelineResult:
        result = self.pipeline.run(**kwargs)
        return ChatPipelineResult(
            answer=result.answer,
            evidence_state=result.evidence_state,
            answer_origin_kind=result.answer_origin_kind,
            citations=result.citations,
            retrieved_chunk_ids=result.retrieved_chunk_ids,
            provider=result.provider,
            model=result.model,
            pipeline_trace=result.pipeline_trace,
            terminal_status=result.terminal_status,
            query_graph=None,
            answer_quality=result.answer_quality,
            error_code=result.error_code,
        )
