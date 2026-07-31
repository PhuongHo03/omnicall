from __future__ import annotations

import time

from backend.configs.settings import Settings, get_settings
from backend.providers.embedding_provider import TextEmbeddingProvider
from backend.transcript_rag.agent.orchestrator import TranscriptAgentOrchestrator
from backend.transcript_rag.configs.settings import TranscriptRAGSettings
from backend.transcript_rag.dtos.contracts import TranscriptRAGResult
from backend.transcript_rag.providers.agent_provider import TranscriptAgentProvider
from backend.transcript_rag.providers.llm_provider import (
    get_transcript_answer_provider,
)
from backend.transcript_rag.providers.rerank_provider import TranscriptRerankProvider
from backend.transcript_rag.providers.vector_provider import TranscriptVectorProvider
from backend.transcript_rag.repositories.transcript_repository import (
    TranscriptRAGRepository,
)
from backend.transcript_rag.services.language import TranscriptLanguageService
from backend.transcript_rag.services.retrieval import TranscriptRetrievalService
from backend.transcript_rag.tools.catalog import TranscriptAgentToolCatalog


class TranscriptRAGPipeline:
    def __init__(
        self,
        session,
        *,
        llm_provider=None,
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
        self.languages = TranscriptLanguageService()
        self.retrieval = TranscriptRetrievalService(
            session,
            embedding_provider=embedding_provider,
            vector_provider=vector_provider,
            rerank_provider=rerank_provider,
            settings=self.settings,
            transcript_settings=self.transcript_settings,
        )
        answer_executor = get_transcript_answer_provider(
            self.settings,
            transcript_settings=self.transcript_settings,
            explicit_provider=llm_provider,
        )
        self.agent = TranscriptAgentOrchestrator(
            provider=TranscriptAgentProvider(answer_executor),
            tools=TranscriptAgentToolCatalog(
                self.repository,
                self.retrieval,
            ),
            repository=self.repository,
            settings=self.transcript_settings,
        )

    def is_available(
        self, *, meeting_id: str, owner_user_id: str | None = None
    ) -> bool:
        return (
            self.transcript_settings.chat_enabled
            and self.repository.is_available(
                meeting_id=meeting_id,
                owner_user_id=owner_user_id,
            )
        )

    def run(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        question: str,
        history=(),
        language_hint: str | None = None,
        deadline_monotonic: float | None = None,
        stage_callback=None,
    ) -> TranscriptRAGResult:
        started = time.perf_counter()
        language_fallback = self.languages.fallback(question, history)
        trace: list[dict] = [
            _stage(
                "request_gate",
                "succeeded",
                {
                    "pipeline": "transcript-agent.v1",
                    "languageMode": "auto",
                    "clientLanguageIgnored": bool(language_hint),
                    "fallbackLanguage": language_fallback.code,
                    "fallbackLanguageSource": language_fallback.source,
                },
                started,
            )
        ]
        if not self.is_available(
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
        ):
            return TranscriptRAGResult(
                answer=(
                    "Transcript chưa sẵn sàng để tìm kiếm."
                    if language_fallback.code == "vi"
                    else "The transcript is not ready for search."
                ),
                evidence_state="not_enough_evidence",
                answer_origin_kind="control",
                pipeline_trace={
                    "version": 1,
                    "contract": "transcript-agent.v1",
                    "stages": [
                        *trace,
                        {
                            "stage": "retrieval",
                            "status": "failed",
                            "durationMs": 0,
                            "provider": None,
                            "model": None,
                            "details": {"reason": "transcript_index_unavailable"},
                        },
                    ],
                },
            )
        result = self.agent.run(
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
            question=question,
            history=history,
            language_fallback=language_fallback,
            deadline_monotonic=deadline_monotonic,
            stage_callback=stage_callback,
        )
        trace.extend(self.agent.last_metadata.get("stages", []))
        citation_details = {
            "citationCount": len(result.citations),
            "validatedAgainstTranscriptSegments": bool(result.citations),
        }
        terminal_error = result.terminal_status == "error"
        citation_status = (
            "skipped"
            if result.evidence_state == "direct" or terminal_error
            else "succeeded"
            if result.citations
            else "insufficient"
        )
        trace.append(
            {
                "stage": "citation_validation",
                "status": citation_status,
                "durationMs": 0,
                "provider": "deterministic",
                "model": None,
                "details": citation_details,
            }
        )
        if stage_callback and citation_status == "succeeded":
            stage_callback("citation_validation", citation_details)
        return TranscriptRAGResult(
            **{
                **result.__dict__,
                "pipeline_trace": {
                    "version": 1,
                    "contract": "transcript-agent.v1",
                    "durationMs": _elapsed_ms(started),
                    "route": self.agent.last_metadata.get("route"),
                    "roundCount": self.agent.last_metadata.get(
                        "roundCount",
                        0,
                    ),
                    "responseLanguage": self.agent.last_metadata.get(
                        "responseLanguage",
                        language_fallback.code,
                    ),
                    "answerQuality": result.answer_quality,
                    "stages": trace,
                },
            }
        )

def _stage(name: str, status: str, details: dict, started: float) -> dict:
    return {
        "stage": name,
        "status": status,
        "durationMs": _elapsed_ms(started),
        "provider": None,
        "model": None,
        "details": details,
    }


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
