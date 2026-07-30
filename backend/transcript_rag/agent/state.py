from __future__ import annotations

import json

from backend.transcript_rag.dtos.agent_contracts import (
    AgentToolCall,
    AgentToolExecution,
)


class TranscriptEvidenceLedger:
    def __init__(
        self,
        *,
        max_chunks: int,
        max_tool_calls: int,
        max_chars: int,
    ) -> None:
        self.max_chunks = max_chunks
        self.max_tool_calls = max_tool_calls
        self.max_chars = max_chars
        self._characters = 0
        self._records: dict[str, object] = {}
        self._call_signatures: set[str] = set()
        self.executions: list[AgentToolExecution] = []

    @property
    def records(self) -> list:
        return list(self._records.values())

    @property
    def remaining_tool_calls(self) -> int:
        return max(0, self.max_tool_calls - len(self.executions))

    def should_execute(self, call: AgentToolCall) -> bool:
        return (
            self.remaining_tool_calls > 0
            and self.signature(call) not in self._call_signatures
        )

    def record(
        self,
        call: AgentToolCall,
        records: list,
        execution: AgentToolExecution,
    ) -> None:
        self._call_signatures.add(self.signature(call))
        self.executions.append(execution)
        for record in records:
            if len(self._records) >= self.max_chunks:
                break
            if record.chunk_id in self._records:
                continue
            size = len(record.text)
            if self._records and self._characters + size > self.max_chars:
                continue
            self._records.setdefault(record.chunk_id, record)
            self._characters += size

    def evidence_payload(self) -> list[dict]:
        return [
            {
                "chunkId": record.chunk_id,
                "sequence": record.sequence_no,
                "speakers": list(record.speaker_names or []),
                "startMs": record.start_ms,
                "endMs": record.end_ms,
                "text": record.text,
            }
            for record in self.records
        ]

    def trace_payload(self) -> dict:
        return {
            "toolCallCount": len(self.executions),
            "evidenceChunkIds": list(self._records),
            "executions": [
                {
                    "tool": item.tool,
                    "arguments": item.arguments,
                    "status": item.status,
                    "chunkIds": list(item.chunk_ids),
                    "details": item.details,
                    "durationMs": item.duration_ms,
                    "error": item.error,
                }
                for item in self.executions
            ],
        }

    @staticmethod
    def signature(call: AgentToolCall) -> str:
        return json.dumps(
            {
                "tool": call.tool,
                "arguments": call.arguments,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
