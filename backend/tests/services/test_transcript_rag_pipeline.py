from __future__ import annotations

import unittest
from uuid import uuid4

from sqlalchemy import delete

from backend.configs.database import SessionLocal
from backend.configs.settings import Settings
from backend.models.core_models import User
from backend.providers.transcript_types import TranscriptSegment
from backend.repositories.auth_repository import AuthRepository
from backend.repositories.meeting_repository import MeetingRepository
from backend.tests.fakes import TestEmbeddingProvider
from backend.tests.transcript_rag_fakes import (
    EndpointUnavailableLLM,
    InMemoryTranscriptVectorProvider,
    RecordingTranscriptReranker,
    VerbatimAnswerLLM,
)
from backend.transcript_rag.services.indexing import TranscriptRAGIndexService
from backend.transcript_rag.services.pipeline import TranscriptRAGPipeline
from backend.transcript_rag.dtos.agent_contracts import AgentToolCall


class TranscriptRAGPipelineTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.user_id = str(uuid4())
        self.settings = Settings(
            _env_file=None,
            CHAT_TURN_LEASE_SECONDS=600,
            TRANSCRIPT_RAG_CHUNK_TARGET_TOKENS=64,
            TRANSCRIPT_RAG_CHUNK_HARD_LIMIT_TOKENS=96,
            TRANSCRIPT_RAG_CHUNK_OVERLAP_SEGMENTS=0,
            TRANSCRIPT_RAG_CANDIDATE_LIMIT=20,
            TRANSCRIPT_RAG_RERANK_OUTPUT_K=4,
            TRANSCRIPT_RAG_CONTEXT_MAX_CHUNKS=8,
        )
        with SessionLocal() as session:
            AuthRepository(session).upsert_dev_user(
                user_id=self.user_id,
                email=f"{self.user_id}@transcript-rag.test",
                display_name="Transcript RAG User",
                role="User",
            )
            session.commit()

    def tearDown(self) -> None:
        with SessionLocal() as session:
            session.execute(delete(User).where(User.id == self.user_id))
            session.commit()

    def test_hybrid_rrf_rerank_answer_and_citation_validation(self) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        reranker = RecordingTranscriptReranker()
        llm = VerbatimAnswerLLM()
        progress: list[tuple[str, dict | None]] = []
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Payment incident",
            )
            segments = _segments()
            metadata = TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=segments,
                language="vi",
            )
            session.commit()

            pipeline = TranscriptRAGPipeline(
                session,
                llm_provider=llm,
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=reranker,
                settings=self.settings,
            )
            result = pipeline.run(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                question="Lan xử lý lỗi thanh toán khi nào?",
                language_hint="vi",
                stage_callback=lambda stage, details=None: progress.append(
                    (stage, details)
                ),
            )

        self.assertEqual(metadata["status"], "ready")
        self.assertGreaterEqual(metadata["chunkCount"], 2)
        self.assertEqual(vector.upsert_calls, 1)
        self.assertEqual(vector.search_calls, 1)
        self.assertEqual(reranker.calls, 1)
        self.assertEqual(result.evidence_state, "grounded")
        self.assertEqual(result.answer_origin_kind, "llm_synthesis")
        self.assertIn("Lan", result.answer)
        self.assertEqual(len(result.citations), 1)
        self.assertTrue(result.citations[0]["citation_id"].startswith("transcript:"))
        self.assertTrue(result.citations[0]["segment_ids"])
        stages = {
            stage["stage"]: stage
            for stage in result.pipeline_trace["stages"]
        }
        self.assertEqual(result.pipeline_trace["contract"], "transcript-agent.v1")
        self.assertEqual(result.pipeline_trace["route"], "agentic_rag")
        self.assertEqual(result.pipeline_trace["roundCount"], 1)
        self.assertEqual(
            llm.calls,
            ["decision", "synthesis", "review"],
        )
        self.assertEqual(stages["agent_planning"]["status"], "succeeded")
        self.assertEqual(stages["agent_planning"]["provider"], "test-answer-llm")
        self.assertEqual(stages["agent_planning"]["model"], "test-verbatim-model")
        self.assertEqual(stages["agent_tools"]["status"], "succeeded")
        tool_details = stages["agent_tools"]["details"]["executions"][0]["details"]
        self.assertEqual(tool_details["embedding"]["provider"], "test-model-embedding")
        self.assertEqual(tool_details["embedding"]["model"], "test-embedding-model")
        self.assertEqual(tool_details["vector"]["provider"], "test-transcript-vector")
        self.assertEqual(tool_details["rerank"]["provider"], "test-reranker")
        self.assertEqual(tool_details["rerank"]["model"], "test-cross-encoder")
        self.assertEqual(stages["agent_synthesis"]["status"], "succeeded")
        self.assertEqual(stages["agent_review"]["status"], "accept")
        self.assertEqual(stages["citation_validation"]["status"], "succeeded")
        progress_stages = [stage for stage, _details in progress]
        self.assertNotIn("retrieval", progress_stages)
        self.assertNotIn("synthesis", progress_stages)
        self.assertEqual(
            list(dict.fromkeys(progress_stages)),
            [
                "agent_planning",
                "agent_tools",
                "agent_synthesis",
                "agent_review",
                "citation_validation",
            ],
        )
        tool_updates = [
            details
            for stage, details in progress
            if stage == "agent_tools" and details
        ]
        self.assertIn("hybrid_search", tool_updates[-1]["tools"])

    def test_endpoint_failure_is_reported_as_model_unavailable(self) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Endpoint failure",
            )
            TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=_segments(),
                language="vi",
            )
            session.commit()

            result = TranscriptRAGPipeline(
                session,
                llm_provider=EndpointUnavailableLLM(),
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=RecordingTranscriptReranker(),
                settings=self.settings,
            ).run(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                question="Tóm tắt cuộc họp",
            )

        self.assertEqual(result.terminal_status, "error")
        self.assertEqual(result.evidence_state, "error")
        self.assertEqual(result.error_code, "model_unavailable")
        self.assertEqual(result.answer_origin_kind, "control")
        self.assertEqual(vector.search_calls, 0)
        stages = {
            stage["stage"]: stage
            for stage in result.pipeline_trace["stages"]
        }
        self.assertEqual(stages["agent_planning"]["status"], "failed")
        self.assertEqual(
            stages["agent_planning"]["details"]["attempts"][0]["errorCode"],
            "llm_transport_error",
        )
        self.assertEqual(stages["citation_validation"]["status"], "skipped")

    def test_agent_uses_speaker_roster_for_participant_count(self) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        llm = VerbatimAnswerLLM(speaker_roster=True)
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Participant count",
            )
            TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=_segments(),
                language="vi",
            )
            session.commit()

            result = TranscriptRAGPipeline(
                session,
                llm_provider=llm,
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=RecordingTranscriptReranker(),
                settings=self.settings,
            ).run(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                question="Cuộc họp có bao nhiêu người tham gia?",
            )

        self.assertEqual(result.answer, "Có 3 người tham gia.")
        self.assertEqual(result.evidence_state, "grounded")
        self.assertEqual(result.answer_quality, "accepted")
        tool_stage = next(
            stage
            for stage in result.pipeline_trace["stages"]
            if stage["stage"] == "agent_tools"
        )
        execution = tool_stage["details"]["executions"][0]
        self.assertEqual(execution["tool"], "speaker_roster")
        self.assertEqual(execution["details"]["speakerCount"], 3)

    def test_direct_social_response_skips_retrieval(self) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        reranker = RecordingTranscriptReranker()
        llm = VerbatimAnswerLLM(
            direct_answer="Xin chào! Tôi có thể giúp gì về cuộc họp?"
        )
        progress: list[tuple[str, dict | None]] = []
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Greeting route",
            )
            TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=_segments(),
                language="vi",
            )
            session.commit()
            vector_calls_before = vector.search_calls

            result = TranscriptRAGPipeline(
                session,
                llm_provider=llm,
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=reranker,
                settings=self.settings,
            ).run(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                question="Xin chào",
                language_hint="en-US",
                stage_callback=lambda stage, details=None: progress.append(
                    (stage, details)
                ),
            )

        self.assertEqual(result.evidence_state, "direct")
        self.assertEqual(result.pipeline_trace["route"], "direct")
        self.assertEqual(result.pipeline_trace["roundCount"], 0)
        self.assertEqual(result.pipeline_trace["responseLanguage"], "vi")
        self.assertTrue(
            result.pipeline_trace["stages"][0]["details"][
                "clientLanguageIgnored"
            ]
        )
        self.assertEqual(result.citations, ())
        self.assertEqual(llm.calls, ["decision"])
        self.assertEqual(vector.search_calls, vector_calls_before)
        self.assertEqual(reranker.calls, 0)
        self.assertNotIn(
            "citation_validation",
            [stage for stage, _details in progress],
        )

    def test_review_can_request_a_second_retrieval_round(self) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        reranker = RecordingTranscriptReranker()
        llm = VerbatimAnswerLLM(require_second_round=True)
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Corrective retrieval",
            )
            TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=_segments(),
                language="vi",
            )
            session.commit()

            result = TranscriptRAGPipeline(
                session,
                llm_provider=llm,
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=reranker,
                settings=self.settings,
            ).run(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                question="Tóm tắt vấn đề và bước xử lý tiếp theo.",
                language_hint="vi",
            )

        self.assertEqual(result.evidence_state, "grounded")
        self.assertEqual(result.pipeline_trace["roundCount"], 2)
        self.assertEqual(
            llm.calls,
            ["decision", "synthesis", "review", "synthesis", "review"],
        )
        tool_stages = [
            item
            for item in result.pipeline_trace["stages"]
            if item["stage"] == "agent_tools"
        ]
        self.assertEqual(len(tool_stages), 2)
        self.assertTrue(
            all(
                stage["details"]["executionScope"] == "round"
                for stage in tool_stages
            )
        )
        self.assertEqual(
            [
                item["tool"]
                for item in tool_stages[0]["details"]["executions"]
            ],
            ["hybrid_search"],
        )
        self.assertEqual(
            [
                item["tool"]
                for item in tool_stages[1]["details"]["executions"]
            ],
            ["transcript_overview"],
        )

    def test_review_can_rewrite_without_retrieving_again(self) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        reranker = RecordingTranscriptReranker()
        llm = VerbatimAnswerLLM(require_rewrite=True)
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Language rewrite",
            )
            TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=_segments(),
                language="vi",
            )
            session.commit()

            result = TranscriptRAGPipeline(
                session,
                llm_provider=llm,
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=reranker,
                settings=self.settings,
            ).run(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                question="Lan sẽ làm gì?",
                language_hint="vi",
            )

        self.assertEqual(result.evidence_state, "grounded")
        self.assertEqual(result.pipeline_trace["roundCount"], 2)
        self.assertIn("Lan", result.answer)
        self.assertEqual(vector.search_calls, 1)
        self.assertEqual(reranker.calls, 1)
        self.assertEqual(
            llm.synthesis_prompts[0]["revisionInstructions"],
            [],
        )
        self.assertTrue(
            llm.synthesis_prompts[1]["revisionInstructions"],
        )

    def test_supported_claims_remain_grounded_when_coverage_is_incomplete(
        self,
    ) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        llm = VerbatimAnswerLLM(stop_insufficient=True)
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Incomplete coverage",
            )
            TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=_segments(),
                language="vi",
            )
            session.commit()

            result = TranscriptRAGPipeline(
                session,
                llm_provider=llm,
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=RecordingTranscriptReranker(),
                settings=self.settings,
            ).run(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                question="Lan hoàn thành chính xác ngày nào?",
            )

        self.assertEqual(result.evidence_state, "grounded")
        self.assertEqual(result.answer_quality, "incomplete")
        self.assertTrue(result.citations)

    def test_closed_tool_catalog_executes_all_transcript_tools(self) -> None:
        embedding = TestEmbeddingProvider(dimensions=8)
        vector = InMemoryTranscriptVectorProvider()
        with SessionLocal() as session:
            meeting = MeetingRepository(session).create(
                user_id=self.user_id,
                title="Closed tools",
            )
            TranscriptRAGIndexService(
                session,
                embedding_provider=embedding,
                vector_provider=vector,
                settings=self.settings,
            ).rebuild(
                meeting=meeting,
                segments=_segments(),
                language="vi",
            )
            session.commit()
            pipeline = TranscriptRAGPipeline(
                session,
                llm_provider=VerbatimAnswerLLM(),
                embedding_provider=embedding,
                vector_provider=vector,
                rerank_provider=RecordingTranscriptReranker(),
                settings=self.settings,
            )
            first_chunk = pipeline.repository.list_chunks(
                meeting_id=meeting.id,
                owner_user_id=self.user_id,
                limit=1,
            )[0]
            calls = (
                AgentToolCall(
                    "hybrid_search",
                    {"query": "Lan thanh toán", "limit": 8},
                ),
                AgentToolCall(
                    "lexical_search",
                    {"query": "Lan", "limit": 8},
                ),
                AgentToolCall(
                    "semantic_search",
                    {"query": "người xử lý sự cố", "limit": 8},
                ),
                AgentToolCall(
                    "transcript_overview",
                    {"limit": 8},
                ),
                AgentToolCall(
                    "speaker_roster",
                    {"limit": 8},
                ),
                AgentToolCall(
                    "time_range",
                    {"startMs": 0, "endMs": 12000, "limit": 8},
                ),
                AgentToolCall(
                    "expand_context",
                    {"chunkIds": [first_chunk.chunk_id], "limit": 8},
                ),
            )
            executions = [
                pipeline.agent.tools.execute(
                    call=call,
                    meeting_id=meeting.id,
                    owner_user_id=self.user_id,
                )
                for call in calls
            ]

        self.assertEqual(
            [execution.status for _records, execution in executions],
            ["succeeded"] * len(calls),
        )
        self.assertTrue(
            all(records for records, _execution in executions)
        )
        speaker_execution = next(
            execution
            for _records, execution in executions
            if execution.tool == "speaker_roster"
        )
        self.assertEqual(
            speaker_execution.details["speakerCount"],
            len(speaker_execution.details["speakerNames"]),
        )
        self.assertGreaterEqual(
            speaker_execution.details["speakerCount"],
            2,
        )


def _segments() -> list[TranscriptSegment]:
    filler = " Nhóm đang kiểm tra log và đối chiếu giao dịch để xác định nguyên nhân."
    return [
        TranscriptSegment(
            "seg-001",
            "Minh",
            0,
            5000,
            "Payment gateway đang trả lỗi cho một số giao dịch." + filler * 2,
            0.92,
        ),
        TranscriptSegment(
            "seg-002",
            "Lan",
            5000,
            10000,
            "Lan sẽ xử lý lỗi thanh toán và cập nhật kết quả trước thứ sáu."
            + filler * 2,
            0.95,
        ),
        TranscriptSegment(
            "seg-003",
            "Nam",
            10000,
            15000,
            "Sau khi có kết quả, nhóm sẽ quyết định lịch phát hành." + filler * 2,
            0.91,
        ),
    ]


if __name__ == "__main__":
    unittest.main()
