from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.dtos.chat_errors import ChatErrorCode


@dataclass(frozen=True)
class ChatPipelineResult:
    """Durable result contract shared by chat pipeline adapters."""

    answer: str
    evidence_state: str
    answer_origin_kind: str
    citations: tuple[dict[str, Any], ...] = ()
    retrieved_chunk_ids: tuple[str, ...] = ()
    provider: str | None = None
    model: str | None = None
    pipeline_trace: dict[str, Any] = field(default_factory=dict)
    terminal_status: str = "completed"
    query_graph: dict[str, Any] | None = None
    answer_quality: str = "accepted"
    error_code: ChatErrorCode | None = None
