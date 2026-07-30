from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.configs.database import Base
from backend.models.core_models import utcnow


class TranscriptRAGIndex(Base):
    __tablename__ = "transcript_rag_indexes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('building','ready','degraded','failed')",
            name="ck_transcript_rag_indexes_status",
        ),
        CheckConstraint(
            "vector_status IN ('pending','ready','unavailable','failed')",
            name="ck_transcript_rag_indexes_vector_status",
        ),
        Index("ix_transcript_rag_indexes_status", "status"),
    )

    meeting_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        primary_key=True,
    )
    generation: Mapped[str] = mapped_column(String(96), nullable=False)
    transcript_version: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="building")
    vector_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending"
    )
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding_provider: Mapped[str | None] = mapped_column(String(120), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(180), nullable=True)
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    indexed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class TranscriptRAGSegment(Base):
    __tablename__ = "transcript_rag_segments"
    __table_args__ = (
        UniqueConstraint(
            "meeting_id",
            "segment_id",
            name="uq_transcript_rag_segments_meeting_segment",
        ),
        UniqueConstraint(
            "meeting_id",
            "sequence_no",
            name="uq_transcript_rag_segments_meeting_sequence",
        ),
        Index(
            "ix_transcript_rag_segments_meeting_sequence",
            "meeting_id",
            "sequence_no",
        ),
    )

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), primary_key=True, default=lambda: str(uuid4())
    )
    meeting_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    segment_id: Mapped[str] = mapped_column(String(160), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_name: Mapped[str] = mapped_column(
        String(240), nullable=False, default="Unknown"
    )
    start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    transcript_version: Mapped[str] = mapped_column(String(48), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class TranscriptRAGChunk(Base):
    __tablename__ = "transcript_rag_chunks"
    __table_args__ = (
        UniqueConstraint(
            "meeting_id",
            "chunk_id",
            name="uq_transcript_rag_chunks_meeting_chunk",
        ),
        UniqueConstraint(
            "meeting_id",
            "sequence_no",
            name="uq_transcript_rag_chunks_meeting_sequence",
        ),
        Index(
            "ix_transcript_rag_chunks_meeting_sequence",
            "meeting_id",
            "sequence_no",
        ),
    )

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), primary_key=True, default=lambda: str(uuid4())
    )
    meeting_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_id: Mapped[str] = mapped_column(String(160), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    generation: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    transcript_version: Mapped[str] = mapped_column(String(48), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    retrieval_text: Mapped[str] = mapped_column(Text, nullable=False)
    segment_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    speaker_names: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous_chunk_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    next_chunk_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    visibility: Mapped[str] = mapped_column(
        String(40), nullable=False, default="workspace"
    )
    metadata_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

Index(
    "ix_transcript_rag_chunks_retrieval_text_trgm",
    func.lower(TranscriptRAGChunk.retrieval_text).label("retrieval_text_lower"),
    postgresql_using="gin",
    postgresql_ops={"retrieval_text_lower": "gin_trgm_ops"},
)
