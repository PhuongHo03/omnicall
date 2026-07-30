from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


AgentAction = Literal["respond", "retrieve"]
AgentReviewAction = Literal[
    "accept",
    "rewrite",
    "retrieve",
    "stop_insufficient",
]


@dataclass(frozen=True)
class AgentToolCall:
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentDecision:
    action: AgentAction
    response_language: str
    language_source: str
    language_confidence: float
    sensitive_data_requested: bool = False
    goals: tuple[str, ...] = ()
    tool_calls: tuple[AgentToolCall, ...] = ()
    direct_answer: str | None = None


@dataclass(frozen=True)
class AgentReview:
    action: AgentReviewAction
    reason_code: str
    revision_instructions: tuple[str, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    tool_calls: tuple[AgentToolCall, ...] = ()


@dataclass(frozen=True)
class AgentToolExecution:
    tool: str
    arguments: dict[str, Any]
    status: str
    chunk_ids: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0
    error: str | None = None
