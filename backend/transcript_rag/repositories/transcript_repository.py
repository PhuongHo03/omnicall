from __future__ import annotations

import math
import re
from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.models.meeting_models import Meeting
from backend.transcript_rag.dtos.contracts import TranscriptChunkDraft
from backend.transcript_rag.models.entities import (
    TranscriptRAGChunk,
    TranscriptRAGIndex,
    TranscriptRAGSegment,
)


class TranscriptRAGRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def begin_rebuild(
        self,
        *,
        meeting_id: str,
        generation: str,
        transcript_version: str,
    ) -> TranscriptRAGIndex:
        index = self.session.get(TranscriptRAGIndex, meeting_id)
        if index is None:
            index = TranscriptRAGIndex(
                meeting_id=meeting_id,
                generation=generation,
                transcript_version=transcript_version,
                status="building",
                vector_status="pending",
            )
            self.session.add(index)
        else:
            index.generation = generation
            index.transcript_version = transcript_version
            index.status = "building"
            index.vector_status = "pending"
            index.last_error = None
        self.session.flush()
        return index

    def replace_segments(
        self,
        *,
        meeting_id: str,
        transcript_version: str,
        language: str | None,
        segments: list,
    ) -> list[TranscriptRAGSegment]:
        self.session.execute(
            delete(TranscriptRAGSegment).where(
                TranscriptRAGSegment.meeting_id == meeting_id
            )
        )
        records: list[TranscriptRAGSegment] = []
        for sequence_no, segment in enumerate(segments, start=1):
            text = str(getattr(segment, "text", "") or "").strip()
            if not text:
                continue
            record = TranscriptRAGSegment(
                meeting_id=meeting_id,
                segment_id=str(getattr(segment, "id", "") or f"segment-{sequence_no:05d}"),
                sequence_no=sequence_no,
                speaker_name=str(getattr(segment, "speaker", "") or "Unknown"),
                start_ms=_optional_int(getattr(segment, "start_ms", None)),
                end_ms=_optional_int(getattr(segment, "end_ms", None)),
                text=text,
                confidence=_optional_float(getattr(segment, "confidence", None)),
                language=language,
                transcript_version=transcript_version,
            )
            self.session.add(record)
            records.append(record)
        self.session.flush()
        return records

    def replace_chunks(
        self,
        *,
        meeting_id: str,
        generation: str,
        transcript_version: str,
        chunks: list[TranscriptChunkDraft],
        metadata: dict,
    ) -> list[TranscriptRAGChunk]:
        self.session.execute(
            delete(TranscriptRAGChunk).where(
                TranscriptRAGChunk.meeting_id == meeting_id
            )
        )
        records: list[TranscriptRAGChunk] = []
        for chunk in chunks:
            record = TranscriptRAGChunk(
                meeting_id=meeting_id,
                chunk_id=chunk.chunk_id,
                sequence_no=chunk.sequence_no,
                generation=generation,
                transcript_version=transcript_version,
                text=chunk.text,
                retrieval_text=chunk.retrieval_text,
                segment_ids=list(chunk.segment_ids),
                speaker_names=list(chunk.speaker_names),
                start_ms=chunk.start_ms,
                end_ms=chunk.end_ms,
                previous_chunk_id=chunk.previous_chunk_id,
                next_chunk_id=chunk.next_chunk_id,
                token_count=chunk.token_count,
                embedding=list(chunk.embedding) if chunk.embedding is not None else None,
                metadata_json=dict(metadata),
            )
            self.session.add(record)
            records.append(record)
        self.session.flush()
        return records

    def finish_rebuild(
        self,
        index: TranscriptRAGIndex,
        *,
        status: str,
        vector_status: str,
        chunk_count: int,
        segment_count: int,
        embedding_provider: str | None,
        embedding_model: str | None,
        embedding_dimensions: int | None,
        error: str | None,
    ) -> None:
        index.status = status
        index.vector_status = vector_status
        index.chunk_count = max(0, int(chunk_count))
        index.segment_count = max(0, int(segment_count))
        index.embedding_provider = embedding_provider
        index.embedding_model = embedding_model
        index.embedding_dimensions = embedding_dimensions
        index.last_error = error[:2000] if error else None
        index.indexed_at = datetime.now(UTC)
        self.session.flush()

    def get_indexes(self, meeting_ids: list[str]) -> dict[str, TranscriptRAGIndex]:
        if not meeting_ids:
            return {}
        statement = select(TranscriptRAGIndex).where(TranscriptRAGIndex.meeting_id.in_(meeting_ids))
        return {index.meeting_id: index for index in self.session.scalars(statement)}

    def get_index(self, meeting_id: str) -> TranscriptRAGIndex | None:
        return self.session.get(TranscriptRAGIndex, meeting_id)

    def is_available(
        self, *, meeting_id: str, owner_user_id: str | None = None
    ) -> bool:
        statement = (
            select(TranscriptRAGIndex.meeting_id)
            .join(Meeting, Meeting.id == TranscriptRAGIndex.meeting_id)
            .where(
                TranscriptRAGIndex.meeting_id == meeting_id,
                TranscriptRAGIndex.status.in_(("ready", "degraded")),
                TranscriptRAGIndex.chunk_count > 0,
            )
        )
        if owner_user_id is not None:
            statement = statement.where(Meeting.owner_user_id == owner_user_id)
        return self.session.scalar(statement) is not None

    def lexical_search(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        query: str,
        limit: int,
    ) -> list[tuple[TranscriptRAGChunk, float]]:
        """Rank the chunks of one meeting by BM25.

        A meeting has tens of chunks, so reading them all costs less than keeping a separate text index, and words that
        are rare in this meeting can count for more than words said in every chunk.
        """
        query_tokens = set(_meaningful_tokens(query))
        if not query_tokens:
            return []
        statement = (
            select(TranscriptRAGChunk)
            .join(Meeting, Meeting.id == TranscriptRAGChunk.meeting_id)
            .where(
                TranscriptRAGChunk.meeting_id == meeting_id,
                Meeting.owner_user_id == owner_user_id,
            )
            .order_by(TranscriptRAGChunk.sequence_no.asc())
        )
        records = list(self.session.scalars(statement))
        scores = _bm25_scores(
            [_meaningful_tokens(record.retrieval_text) for record in records], query_tokens
        )
        ranked = [
            (record, round(score, 6))
            for record, score in zip(records, scores, strict=True)
            if score > 0
        ]
        ranked.sort(key=lambda item: (-item[1], item[0].sequence_no))
        return ranked[:limit]

    def list_by_chunk_ids(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        chunk_ids: list[str],
    ) -> list[TranscriptRAGChunk]:
        if not chunk_ids:
            return []
        records = list(
            self.session.scalars(
                select(TranscriptRAGChunk)
                .join(Meeting, Meeting.id == TranscriptRAGChunk.meeting_id)
                .where(
                    TranscriptRAGChunk.meeting_id == meeting_id,
                    Meeting.owner_user_id == owner_user_id,
                    TranscriptRAGChunk.chunk_id.in_(chunk_ids),
                )
            ).all()
        )
        by_id = {record.chunk_id: record for record in records}
        return [by_id[chunk_id] for chunk_id in chunk_ids if chunk_id in by_id]

    def list_chunks(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        limit: int,
    ) -> list[TranscriptRAGChunk]:
        return list(
            self.session.scalars(
                select(TranscriptRAGChunk)
                .join(Meeting, Meeting.id == TranscriptRAGChunk.meeting_id)
                .where(
                    TranscriptRAGChunk.meeting_id == meeting_id,
                    Meeting.owner_user_id == owner_user_id,
                )
                .order_by(TranscriptRAGChunk.sequence_no)
                .limit(max(1, limit))
            ).all()
        )

    def list_time_range(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        start_ms: int,
        end_ms: int,
        limit: int,
    ) -> list[TranscriptRAGChunk]:
        return list(
            self.session.scalars(
                select(TranscriptRAGChunk)
                .join(Meeting, Meeting.id == TranscriptRAGChunk.meeting_id)
                .where(
                    TranscriptRAGChunk.meeting_id == meeting_id,
                    Meeting.owner_user_id == owner_user_id,
                    TranscriptRAGChunk.end_ms >= max(0, start_ms),
                    TranscriptRAGChunk.start_ms <= max(start_ms, end_ms),
                )
                .order_by(TranscriptRAGChunk.sequence_no)
                .limit(max(1, limit))
            ).all()
        )

    def list_segments_by_ids(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        segment_ids: list[str],
    ) -> list[TranscriptRAGSegment]:
        if not segment_ids:
            return []
        records = list(
            self.session.scalars(
                select(TranscriptRAGSegment)
                .join(Meeting, Meeting.id == TranscriptRAGSegment.meeting_id)
                .where(
                    TranscriptRAGSegment.meeting_id == meeting_id,
                    Meeting.owner_user_id == owner_user_id,
                    TranscriptRAGSegment.segment_id.in_(segment_ids),
                )
            ).all()
        )
        by_id = {record.segment_id: record for record in records}
        return [
            by_id[segment_id]
            for segment_id in segment_ids
            if segment_id in by_id
        ]

    def list_segments(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
    ) -> list[TranscriptRAGSegment]:
        return list(
            self.session.scalars(
                select(TranscriptRAGSegment)
                .join(Meeting, Meeting.id == TranscriptRAGSegment.meeting_id)
                .where(
                    TranscriptRAGSegment.meeting_id == meeting_id,
                    Meeting.owner_user_id == owner_user_id,
                )
                .order_by(TranscriptRAGSegment.sequence_no)
            ).all()
        )

    def expand_neighbors(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        chunks: list[TranscriptRAGChunk],
        max_chunks: int,
    ) -> list[TranscriptRAGChunk]:
        if not chunks:
            return []
        sequence_numbers = {
            sequence
            for chunk in chunks
            for sequence in (
                chunk.sequence_no - 1,
                chunk.sequence_no,
                chunk.sequence_no + 1,
            )
            if sequence > 0
        }
        records = list(
            self.session.scalars(
                select(TranscriptRAGChunk)
                .join(Meeting, Meeting.id == TranscriptRAGChunk.meeting_id)
                .where(
                    TranscriptRAGChunk.meeting_id == meeting_id,
                    Meeting.owner_user_id == owner_user_id,
                    TranscriptRAGChunk.sequence_no.in_(sequence_numbers),
                )
                .order_by(TranscriptRAGChunk.sequence_no)
            ).all()
        )
        by_sequence = {record.sequence_no: record for record in records}
        output: list[TranscriptRAGChunk] = []
        seen: set[str] = set()
        # Preserve reranker priority between groups while keeping each selected
        # chunk's local conversation in chronological order.
        for selected in chunks:
            for sequence_no in (
                selected.sequence_no - 1,
                selected.sequence_no,
                selected.sequence_no + 1,
            ):
                record = by_sequence.get(sequence_no)
                if record is None or record.chunk_id in seen:
                    continue
                output.append(record)
                seen.add(record.chunk_id)
                if len(output) >= max_chunks:
                    return output
        return output


def _meaningful_tokens(value: str) -> list[str]:
    return [
        token
        for token in re.findall(r"[\wÀ-ỹ]+", value.casefold(), flags=re.UNICODE)
        if len(token) >= 2 and token not in _STOPWORDS
    ]


def _bm25_scores(
    documents: list[list[str]], query_tokens: set[str], *, k1: float = 1.2, b: float = 0.75
) -> list[float]:
    if not documents:
        return []
    counts = [Counter(tokens) for tokens in documents]
    average_length = sum(map(len, documents)) / len(documents) or 1.0
    weights = {}
    for token in query_tokens:
        containing = sum(token in count for count in counts)
        weights[token] = math.log(1 + (len(documents) - containing + 0.5) / (containing + 0.5))
    return [
        sum(
            weights[token] * count[token] * (k1 + 1)
            / (count[token] + k1 * (1 - b + b * len(tokens) / average_length))
            for token in query_tokens
            if count[token]
        )
        for count, tokens in zip(counts, documents, strict=True)
    ]


def _optional_int(value) -> int | None:
    return int(value) if isinstance(value, int | float) else None


def _optional_float(value) -> float | None:
    return float(value) if isinstance(value, int | float) else None


_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "is", "it", "of", "on", "or", "the", "this", "to", "was", "what", "when",
    "where", "who", "why", "with", "about", "có", "của", "đã", "được", "gì",
    "khi", "là", "nào", "những", "trong", "và", "về",
}
