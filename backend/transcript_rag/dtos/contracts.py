from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.dtos.chat_errors import ChatErrorCode


@dataclass(frozen=True)
class TranscriptChunkDraft:
    chunk_id: str
    sequence_no: int
    text: str
    retrieval_text: str
    segment_ids: tuple[str, ...]
    speaker_names: tuple[str, ...]
    start_ms: int | None
    end_ms: int | None
    token_count: int
    previous_chunk_id: str | None = None
    next_chunk_id: str | None = None
    embedding: tuple[float, ...] | None = None


@dataclass(frozen=True)
class RetrievedTranscriptChunk:
    record: Any
    score: float
    lexical_rank: int | None = None
    vector_rank: int | None = None


@dataclass(frozen=True)
class TranscriptRAGResult:
    answer: str
    evidence_state: str
    answer_origin_kind: str
    citations: tuple[dict[str, Any], ...] = ()
    retrieved_chunk_ids: tuple[str, ...] = ()
    provider: str | None = None
    model: str | None = None
    pipeline_trace: dict[str, Any] = field(default_factory=dict)
    terminal_status: str = "completed"
    answer_quality: str = "accepted"
    error_code: ChatErrorCode | None = None


@dataclass(frozen=True)
class TranscriptAnswerAttempt:
    profile_id: str
    provider: str
    model: str
    outcome: str
    duration_ms: int
    timeout_seconds: float
    repair: bool = False
    error_code: str | None = None
    validation_errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class TranscriptAnswerExecution:
    payload: dict[str, Any]
    profile_id: str
    provider: str
    model: str
    attempts: tuple[TranscriptAnswerAttempt, ...] = ()
