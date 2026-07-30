from __future__ import annotations

import time
from typing import Any

from backend.providers.embedding_provider import EmbeddingProviderError
from backend.transcript_rag.dtos.agent_contracts import (
    AgentToolCall,
    AgentToolExecution,
)
from backend.transcript_rag.providers.vector_provider import (
    TranscriptVectorProviderError,
)
from backend.transcript_rag.repositories.transcript_repository import (
    TranscriptRAGRepository,
)
from backend.transcript_rag.services.retrieval import TranscriptRetrievalService


TOOL_DEFINITIONS = (
    {
        "name": "hybrid_search",
        "description": (
            "Lexical and semantic retrieval with RRF, reranking, and local "
            "conversation expansion. Use for ordinary meeting questions."
        ),
        "arguments": {"query": "string", "limit": "integer 1-12"},
    },
    {
        "name": "lexical_search",
        "description": (
            "Exact-term transcript search. Use for names, numbers, quoted "
            "phrases, acronyms, or terms likely present verbatim."
        ),
        "arguments": {"query": "string", "limit": "integer 1-12"},
    },
    {
        "name": "semantic_search",
        "description": (
            "Embedding-only transcript search. Use for paraphrases and "
            "cross-language or concept-level queries."
        ),
        "arguments": {"query": "string", "limit": "integer 1-12"},
    },
    {
        "name": "transcript_overview",
        "description": (
            "Return chronological coverage of the meeting. Use for summaries, "
            "topics, decisions across the whole meeting, or opening-to-closing "
            "coverage."
        ),
        "arguments": {"limit": "integer 1-20"},
    },
    {
        "name": "speaker_roster",
        "description": (
            "Return transcript evidence carrying the distinct diarized speaker "
            "labels. Use for participant counts, who participated, participant "
            "names, or follow-up identity questions. A speaker label proves a "
            "distinct voice, but a real name is known only when spoken in text."
        ),
        "arguments": {"limit": "integer 1-20"},
    },
    {
        "name": "time_range",
        "description": (
            "Return chunks overlapping a millisecond range. Use when the user "
            "or a previous review identifies a specific time window."
        ),
        "arguments": {
            "startMs": "integer >= 0",
            "endMs": "integer >= startMs",
            "limit": "integer 1-12",
        },
    },
    {
        "name": "expand_context",
        "description": (
            "Fetch neighboring chunks around already known chunk IDs. Use when "
            "an answer is cut off or surrounding context is missing."
        ),
        "arguments": {
            "chunkIds": "array of known chunk IDs",
            "limit": "integer 1-12",
        },
    },
)
TOOL_NAMES = frozenset(item["name"] for item in TOOL_DEFINITIONS)


def validate_tool_arguments(
    tool: str,
    arguments: object,
) -> tuple[str, ...]:
    if tool not in TOOL_NAMES:
        return ("unknown_tool",)
    if not isinstance(arguments, dict):
        return ("arguments_must_be_object",)
    if "limit" in arguments and (
        not isinstance(arguments["limit"], int)
        or isinstance(arguments["limit"], bool)
        or arguments["limit"] < 1
        or arguments["limit"] > 20
    ):
        return ("limit_invalid",)
    if tool in {"hybrid_search", "lexical_search", "semantic_search"}:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            return ("query_required",)
    if tool == "time_range":
        start_ms = arguments.get("startMs")
        end_ms = arguments.get("endMs")
        if (
            not isinstance(start_ms, int)
            or isinstance(start_ms, bool)
            or start_ms < 0
            or not isinstance(end_ms, int)
            or isinstance(end_ms, bool)
            or end_ms < start_ms
        ):
            return ("time_range_invalid",)
    if tool == "expand_context":
        chunk_ids = arguments.get("chunkIds")
        if (
            not isinstance(chunk_ids, list)
            or not chunk_ids
            or not all(isinstance(item, str) and item for item in chunk_ids)
        ):
            return ("chunk_ids_required",)
    return ()


class TranscriptAgentToolCatalog:
    def __init__(
        self,
        repository: TranscriptRAGRepository,
        retrieval: TranscriptRetrievalService,
    ) -> None:
        self.repository = repository
        self.retrieval = retrieval

    def execute(
        self,
        *,
        call: AgentToolCall,
        meeting_id: str,
        owner_user_id: str,
    ) -> tuple[list, AgentToolExecution]:
        started = time.perf_counter()
        try:
            records = self._execute(
                call=call,
                meeting_id=meeting_id,
                owner_user_id=owner_user_id,
            )
            return records, AgentToolExecution(
                tool=call.tool,
                arguments=dict(call.arguments),
                status="succeeded",
                chunk_ids=tuple(record.chunk_id for record in records),
                details=self._execution_details(call.tool, records),
                duration_ms=_elapsed_ms(started),
            )
        except Exception as exc:
            return [], AgentToolExecution(
                tool=call.tool,
                arguments=dict(call.arguments),
                status="failed",
                duration_ms=_elapsed_ms(started),
                error=type(exc).__name__,
            )

    def _execute(
        self,
        *,
        call: AgentToolCall,
        meeting_id: str,
        owner_user_id: str,
    ) -> list:
        if call.tool not in TOOL_NAMES:
            raise ValueError("unknown_transcript_agent_tool")
        arguments = call.arguments
        limit = _limit(arguments.get("limit"), default=8, maximum=20)
        if call.tool == "hybrid_search":
            query = _query(arguments)
            return self.retrieval.retrieve(
                meeting_id=meeting_id,
                owner_user_id=owner_user_id,
                query=query,
            )[:limit]
        if call.tool == "lexical_search":
            query = _query(arguments)
            return [
                record
                for record, _score in self.repository.lexical_search(
                    meeting_id=meeting_id,
                    owner_user_id=owner_user_id,
                    query=query,
                    limit=limit,
                    threshold=self.retrieval.transcript_settings.lexical_threshold,
                )
            ]
        if call.tool == "semantic_search":
            query = _query(arguments)
            try:
                query_vector = self.retrieval.embedding_provider.embed_text(
                    query
                ).vector
                hits = self.retrieval.vector_provider.search(
                    meeting_id=meeting_id,
                    query_vector=query_vector,
                    limit=limit,
                )
            except (EmbeddingProviderError, TranscriptVectorProviderError):
                return []
            return self.repository.list_by_chunk_ids(
                meeting_id=meeting_id,
                owner_user_id=owner_user_id,
                chunk_ids=[hit.chunk_id for hit in hits],
            )
        if call.tool == "transcript_overview":
            return self.repository.list_chunks(
                meeting_id=meeting_id,
                owner_user_id=owner_user_id,
                limit=limit,
            )
        if call.tool == "speaker_roster":
            return self.repository.list_chunks(
                meeting_id=meeting_id,
                owner_user_id=owner_user_id,
                limit=limit,
            )
        if call.tool == "time_range":
            start_ms = _non_negative_int(arguments.get("startMs"))
            end_ms = _non_negative_int(arguments.get("endMs"))
            if end_ms < start_ms:
                raise ValueError("invalid_time_range")
            return self.repository.list_time_range(
                meeting_id=meeting_id,
                owner_user_id=owner_user_id,
                start_ms=start_ms,
                end_ms=end_ms,
                limit=limit,
            )
        chunk_ids = arguments.get("chunkIds")
        if not isinstance(chunk_ids, list) or not all(
            isinstance(item, str) and item for item in chunk_ids
        ):
            raise ValueError("chunk_ids_required")
        selected = self.repository.list_by_chunk_ids(
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
            chunk_ids=chunk_ids[:limit],
        )
        return self.repository.expand_neighbors(
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
            chunks=selected,
            max_chunks=limit,
        )

    def _execution_details(self, tool: str, records: list) -> dict:
        if tool == "hybrid_search":
            return dict(self.retrieval.last_metadata)
        details: dict[str, Any] = {"resultCount": len(records)}
        if tool == "speaker_roster":
            speakers = sorted(
                {
                    name
                    for record in records
                    for name in (record.speaker_names or ())
                    if isinstance(name, str) and name
                }
            )
            details.update(
                {
                    "speakerCount": len(speakers),
                    "speakerNames": speakers,
                    "identityLimit": (
                        "Diarized labels are not real names unless the "
                        "transcript states a name."
                    ),
                }
            )
        return details


def tool_definitions_for_prompt() -> list[dict[str, Any]]:
    return [dict(item) for item in TOOL_DEFINITIONS]


def _query(arguments: dict[str, Any]) -> str:
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("tool_query_required")
    return query.strip()[:1200]


def _limit(value: Any, *, default: int, maximum: int) -> int:
    if not isinstance(value, int):
        return default
    return min(maximum, max(1, value))


def _non_negative_int(value: Any) -> int:
    if not isinstance(value, int):
        raise ValueError("integer_argument_required")
    return max(0, value)


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
