from __future__ import annotations

import json

from backend.transcript_rag.dtos.contracts import RetrievedTranscriptChunk
from backend.transcript_rag.providers.vector_provider import TranscriptVectorHit
from backend.transcript_rag.services.language import detect_language
from backend.providers.contracts.llm import LLMProviderError


class InMemoryTranscriptVectorProvider:
    enabled = True
    provider_name = "test-transcript-vector"

    def __init__(self) -> None:
        self.chunk_ids: list[str] = []
        self.upsert_calls = 0
        self.search_calls = 0

    def upsert(self, *, meeting_id: str, chunks: list) -> dict:
        self.upsert_calls += 1
        self.chunk_ids = [
            chunk.chunk_id for chunk in chunks if isinstance(chunk.embedding, list)
        ]
        return {
            "provider": self.provider_name,
            "status": "ready",
            "chunkCount": len(self.chunk_ids),
        }

    def search(
        self, *, meeting_id: str, query_vector: list[float], limit: int
    ) -> list[TranscriptVectorHit]:
        self.search_calls += 1
        return [
            TranscriptVectorHit(chunk_id=chunk_id, score=1.0 - (rank * 0.01))
            for rank, chunk_id in enumerate(self.chunk_ids[:limit])
        ]


class RecordingTranscriptReranker:
    provider_name = "test-reranker"
    model_name = "test-cross-encoder"

    def __init__(self) -> None:
        self.calls = 0

    def rerank(
        self,
        *,
        query: str,
        candidates: list[RetrievedTranscriptChunk],
        output_k: int,
    ) -> list[RetrievedTranscriptChunk]:
        self.calls += 1
        return sorted(
            candidates,
            key=lambda item: (
                "lan" not in item.record.text.casefold(),
                -item.score,
            ),
        )[:output_k]


class VerbatimAnswerLLM:
    provider_name = "test-answer-llm"
    model_name = "test-verbatim-model"

    def __init__(
        self,
        *,
        direct_answer: str | None = None,
        require_second_round: bool = False,
        require_rewrite: bool = False,
        stop_insufficient: bool = False,
        speaker_roster: bool = False,
    ) -> None:
        self.direct_answer = direct_answer
        self.require_second_round = require_second_round
        self.require_rewrite = require_rewrite
        self.stop_insufficient = stop_insufficient
        self.speaker_roster = speaker_roster
        self.calls: list[str] = []
        self.review_calls = 0
        self.synthesis_calls = 0
        self.synthesis_prompts: list[dict] = []

    def generate_json(
        self,
        *,
        user_prompt: str,
        response_schema: dict,
        **_kwargs,
    ) -> dict:
        properties = response_schema.get("properties", {})
        if "reasonCode" in properties:
            self.calls.append("review")
            self.review_calls += 1
            if self.require_second_round and self.review_calls == 1:
                return {
                    "action": "retrieve",
                    "reasonCode": "missing_evidence",
                    "revisionInstructions": [],
                    "missingEvidence": ["Cần kiểm tra phần còn lại của cuộc họp."],
                    "toolCalls": [
                        {
                            "tool": "transcript_overview",
                            "arguments": {"limit": 8},
                        }
                    ],
                }
            if self.stop_insufficient:
                return {
                    "action": "stop_insufficient",
                    "reasonCode": "transcript_insufficient",
                    "revisionInstructions": [],
                    "missingEvidence": ["Không có ngày hoàn thành chính xác."],
                    "toolCalls": [],
                }
            return {
                "action": "accept",
                "reasonCode": "complete",
                "revisionInstructions": [],
                "missingEvidence": [],
                "toolCalls": [],
            }
        if "action" in properties:
            self.calls.append("decision")
            if self.direct_answer is not None:
                return {
                    "action": "respond",
                    "directAnswer": self.direct_answer,
                    "responseLanguage": "vi",
                    "languageSource": "current_question",
                    "languageConfidence": 0.99,
                    "sensitiveDataRequested": False,
                    "goals": [],
                    "toolCalls": [],
                }
            contract = json.loads(user_prompt)
            if self.speaker_roster:
                return {
                    "action": "retrieve",
                    "directAnswer": "",
                    "responseLanguage": "vi",
                    "languageSource": "current_question",
                    "languageConfidence": 0.99,
                    "sensitiveDataRequested": False,
                    "goals": ["Đếm người tham gia từ nhãn người nói."],
                    "toolCalls": [
                        {
                            "tool": "speaker_roster",
                            "arguments": {"limit": 20},
                        }
                    ],
                }
            return {
                "action": "retrieve",
                "directAnswer": "",
                "responseLanguage": detect_language(contract["question"]) or "en",
                "languageSource": "current_question",
                "languageConfidence": 0.99,
                "sensitiveDataRequested": False,
                "goals": [contract["question"]],
                "toolCalls": [
                    {
                        "tool": "hybrid_search",
                        "arguments": {
                            "query": contract["question"],
                            "limit": 8,
                        },
                    }
                ],
            }
        self.calls.append("synthesis")
        self.synthesis_calls += 1
        contract = json.loads(user_prompt)
        self.synthesis_prompts.append(contract)
        evidence = contract["evidence"]
        if self.speaker_roster:
            speakers = {
                speaker
                for item in evidence
                for speaker in item.get("speakers", [])
            }
            supporting_evidence = [
                {"quoteId": quote["quoteId"]}
                for item in evidence
                for quote in item.get("quotes", [])
            ][:6]
            return {
                "sentences": [
                    {
                        "text": f"Có {len(speakers)} người tham gia.",
                        "evidence": supporting_evidence,
                    }
                ],
            }
        selected = next(
            (
                item
                for item in evidence
                if any(
                    name in item["text"].casefold()
                    for name in ("lan", "alice")
                )
            ),
            evidence[0],
        )
        non_empty_lines = [
            line.strip()
            for line in selected["text"].splitlines()
            if line.strip()
        ]
        statement = next(
            (
                line
                for line in non_empty_lines
                if any(name in line.casefold() for name in ("lan", "alice"))
            ),
            non_empty_lines[0],
        )
        quote_id = next(
            quote["quoteId"]
            for quote in selected["quotes"]
            if quote["text"] == statement
        )
        return {
            "sentences": [
                {
                    "text": (
                        "The meeting states this fact."
                        if self.require_rewrite
                        and self.synthesis_calls == 1
                        else statement
                    ),
                    "evidence": [
                        {"quoteId": quote_id}
                    ],
                }
            ],
        }


class EndpointUnavailableLLM:
    provider_name = "openai-chat-completions"
    model_name = "unavailable-endpoint-model"

    def generate_json(self, **_kwargs) -> dict:
        raise LLMProviderError(
            "endpoint unavailable",
            retryable=True,
            code="llm_transport_error",
        )
