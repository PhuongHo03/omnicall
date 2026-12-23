from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TranscriptRAGSettings:
    """Small runtime contract derived from the application settings."""

    enabled: bool
    chat_enabled: bool
    collection_name: str
    target_tokens: int
    hard_limit_tokens: int
    overlap_segments: int
    candidate_limit: int
    rerank_output_k: int
    context_max_chunks: int
    answer_context_max_chars: int = 8000
    answer_max_output_tokens: int = 2048
    answer_attempt_timeout_seconds: float = 180.0
    answer_stage_deadline_seconds: float = 300.0
    answer_repair_count: int = 2
    agent_max_rounds: int = 2
    agent_max_tool_calls: int = 4
    agent_max_goals: int = 4
    agent_max_evidence_chunks: int = 10
    # Chosen on the QMSum validation meetings with bge-m3. The reranker sees fewer, better candidates.
    rrf_k: int = 10
    vector_weight: float = 3.0
    rerank_candidate_limit: int = 20

    @classmethod
    def from_app_settings(cls, settings) -> "TranscriptRAGSettings":
        return cls(
            enabled=bool(getattr(settings, "transcript_rag_enabled", True)),
            chat_enabled=bool(getattr(settings, "transcript_rag_chat_enabled", True)),
            collection_name=str(
                getattr(
                    settings,
                    "transcript_rag_milvus_collection",
                    "meeting_transcript_chunks",
                )
            ),
            target_tokens=max(
                64, int(getattr(settings, "transcript_rag_chunk_target_tokens", 420))
            ),
            hard_limit_tokens=max(
                96, int(getattr(settings, "transcript_rag_chunk_hard_limit_tokens", 560))
            ),
            overlap_segments=max(
                0, int(getattr(settings, "transcript_rag_chunk_overlap_segments", 1))
            ),
            candidate_limit=max(
                4, int(getattr(settings, "transcript_rag_candidate_limit", 40))
            ),
            rerank_output_k=max(
                1, int(getattr(settings, "transcript_rag_rerank_output_k", 8))
            ),
            context_max_chunks=max(
                1, int(getattr(settings, "transcript_rag_context_max_chunks", 12))
            ),
            answer_context_max_chars=max(
                1000,
                int(
                    getattr(
                        settings,
                        "transcript_rag_answer_context_max_chars",
                        8000,
                    )
                ),
            ),
            answer_max_output_tokens=max(
                64,
                int(
                    getattr(
                        settings,
                        "transcript_rag_answer_max_output_tokens",
                        1200,
                    )
                ),
            ),
            answer_attempt_timeout_seconds=max(
                10.0,
                float(
                    getattr(
                        settings,
                        "transcript_rag_answer_attempt_timeout_seconds",
                        180.0,
                    )
                ),
            ),
            answer_stage_deadline_seconds=max(
                30.0,
                float(
                    getattr(
                        settings,
                        "transcript_rag_answer_stage_deadline_seconds",
                        300.0,
                    )
                ),
            ),
            answer_repair_count=max(
                0,
                int(
                    getattr(
                        settings,
                        "transcript_rag_answer_repair_count",
                        1,
                    )
                ),
            ),
            agent_max_rounds=max(
                1,
                int(getattr(settings, "transcript_rag_agent_max_rounds", 2)),
            ),
            agent_max_tool_calls=max(
                1,
                int(
                    getattr(
                        settings,
                        "transcript_rag_agent_max_tool_calls",
                        4,
                    )
                ),
            ),
            agent_max_goals=max(
                1,
                int(getattr(settings, "transcript_rag_agent_max_goals", 4)),
            ),
            agent_max_evidence_chunks=max(
                2,
                int(
                    getattr(
                        settings,
                        "transcript_rag_agent_max_evidence_chunks",
                        10,
                    )
                ),
            ),
        )
