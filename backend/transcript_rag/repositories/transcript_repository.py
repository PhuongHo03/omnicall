from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import delete, func, or_, select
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
        threshold: float,
    ) -> list[tuple[TranscriptRAGChunk, float]]:
        normalized = query.casefold().strip()
        tokens = _meaningful_tokens(normalized)
        similarity = func.similarity(
            func.lower(TranscriptRAGChunk.retrieval_text), normalized
        )
        predicates = [similarity >= max(0.01, float(threshold))]
        predicates.extend(
            func.lower(TranscriptRAGChunk.retrieval_text).contains(token)
            for token in tokens[:12]
        )
        statement = (
            select(TranscriptRAGChunk, similarity.label("trigram_score"))
            .join(Meeting, Meeting.id == TranscriptRAGChunk.meeting_id)
            .where(
                TranscriptRAGChunk.meeting_id == meeting_id,
                Meeting.owner_user_id == owner_user_id,
                or_(*predicates),
            )
            .order_by(similarity.desc(), TranscriptRAGChunk.sequence_no.asc())
            .limit(max(limit * 3, limit))
        )
        rows = self.session.execute(statement).all()
        query_tokens = set(tokens)
        scored: list[tuple[TranscriptRAGChunk, float]] = []
        for record, trigram_score in rows:
            record_tokens = set(_meaningful_tokens(record.retrieval_text))
            overlap = len(query_tokens.intersection(record_tokens)) / max(
                1, len(query_tokens)
            )
            phrase = 1.0 if normalized and normalized in record.retrieval_text.casefold() else 0.0
            score = (0.55 * overlap) + (0.35 * float(trigram_score or 0)) + (0.10 * phrase)
            scored.append((record, round(score, 6)))
        scored.sort(key=lambda item: (-item[1], item[0].sequence_no))
        return scored[:limit]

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
