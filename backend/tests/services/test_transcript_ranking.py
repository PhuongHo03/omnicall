import unittest
from types import SimpleNamespace

from backend.transcript_rag.dtos.contracts import RetrievedTranscriptChunk
from backend.transcript_rag.repositories.transcript_repository import (
    _bm25_scores,
    _meaningful_tokens,
)
from backend.transcript_rag.services.retrieval import _rrf


def _chunk(name: str, sequence_no: int) -> RetrievedTranscriptChunk:
    return RetrievedTranscriptChunk(
        record=SimpleNamespace(chunk_id=name, sequence_no=sequence_no), score=0.0
    )


class TranscriptRankingTests(unittest.TestCase):
    def test_words_rare_in_the_meeting_count_for_more(self) -> None:
        chunks = [
            "the budget the budget the budget",
            "the budget for the camera supplier",
            "the budget and the schedule",
        ]

        scores = _bm25_scores(
            [_meaningful_tokens(chunk) for chunk in chunks],
            set(_meaningful_tokens("budget of the supplier")),
        )

        self.assertEqual(scores.index(max(scores)), 1)
        self.assertGreater(min(scores), 0)

    def test_chunks_without_any_query_word_score_zero(self) -> None:
        self.assertEqual(_bm25_scores([["ngân", "sách"], ["lịch", "họp"]], {"camera"}), [0, 0])
        self.assertEqual(_bm25_scores([], {"camera"}), [])

    def test_vector_weight_decides_between_the_two_rankings(self) -> None:
        lexical = [_chunk("lexical-first", 1), _chunk("vector-first", 2)]
        vector = [_chunk("vector-first", 2), _chunk("lexical-first", 1)]

        ranked = _rrf(lexical, vector, limit=2, rrf_k=10, vector_weight=3.0)

        self.assertEqual([item.record.chunk_id for item in ranked], ["vector-first", "lexical-first"])
        self.assertEqual((ranked[0].lexical_rank, ranked[0].vector_rank), (2, 1))
