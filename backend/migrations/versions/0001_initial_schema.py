"""Create the transcript-only Omnicall schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-06-26
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    meeting_status = postgresql.ENUM(
        "DRAFT",
        "UPLOADED",
        "QUEUED",
        "PROCESSING",
        "READY",
        "FAILED",
        name="meeting_status",
    )
    meeting_asset_kind = postgresql.ENUM(
        "UPLOAD",
        "RECORDING",
        "TRANSCRIPT",
        "EXPORT",
        name="meeting_asset_kind",
    )
    meeting_status.create(op.get_bind(), checkfirst=True)
    meeting_asset_kind.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("password_hash", sa.String(length=500), nullable=True),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email", name="users_email_key"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=False)
    op.create_index("ix_users_role", "users", ["role"], unique=False)

    op.create_table(
        "account_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="account_sessions_token_hash_key"),
    )
    op.create_index(
        "ix_account_sessions_token_hash",
        "account_sessions",
        ["token_hash"],
        unique=False,
    )
    op.create_index(
        "ix_account_sessions_user_id",
        "account_sessions",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("event_type", sa.String(length=120), nullable=False),
        sa.Column("resource_type", sa.String(length=120), nullable=True),
        sa.Column("resource_id", sa.String(length=160), nullable=True),
        sa.Column("outcome", sa.String(length=40), nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_events_event_type",
        "audit_events",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        "ix_audit_events_resource_id",
        "audit_events",
        ["resource_id"],
        unique=False,
    )
    op.create_index(
        "ix_audit_events_user_id",
        "audit_events",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "meetings",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(
                "DRAFT",
                "UPLOADED",
                "QUEUED",
                "PROCESSING",
                "READY",
                "FAILED",
                name="meeting_status",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("pending_chat_status", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_meetings_owner_user_id",
        "meetings",
        ["owner_user_id"],
        unique=False,
    )
    op.create_index("ix_meetings_status", "meetings", ["status"], unique=False)

    op.create_table(
        "meeting_assets",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column(
            "kind",
            postgresql.ENUM(
                "UPLOAD",
                "RECORDING",
                "TRANSCRIPT",
                "EXPORT",
                name="meeting_asset_kind",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("object_key", sa.String(length=700), nullable=False),
        sa.Column("file_name", sa.String(length=260), nullable=False),
        sa.Column("content_type", sa.String(length=160), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "meeting_id",
            "idempotency_key",
            name="uq_meeting_assets_meeting_idempotency",
        ),
        sa.UniqueConstraint(
            "object_key",
            name="uq_meeting_assets_object_key",
        ),
    )
    op.create_index(
        "ix_meeting_assets_meeting_id",
        "meeting_assets",
        ["meeting_id"],
        unique=False,
    )
    op.create_index(
        "ix_meeting_assets_owner_user_id",
        "meeting_assets",
        ["owner_user_id"],
        unique=False,
    )

    op.create_table(
        "chat_messages",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "retrieved_chunk_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "citations",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_chat_messages_meeting_created_id",
        "chat_messages",
        ["meeting_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_chat_messages_meeting_id",
        "chat_messages",
        ["meeting_id"],
        unique=False,
    )
    op.create_index(
        "ix_chat_messages_role",
        "chat_messages",
        ["role"],
        unique=False,
    )

    op.create_table(
        "chat_turns",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column(
            "user_message_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column(
            "assistant_message_id",
            postgresql.UUID(as_uuid=False),
            nullable=True,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=160), nullable=True),
        sa.Column("lease_token", sa.String(length=64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "assistant_message_id IS NULL OR assistant_message_id <> user_message_id",
            name="ck_chat_turns_distinct_messages",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name="ck_chat_turns_attempt_nonnegative",
        ),
        sa.CheckConstraint(
            "sequence_no > 0",
            name="ck_chat_turns_sequence_positive",
        ),
        sa.CheckConstraint(
            "status IN ('queued','started','completed','clarification_needed','blocked','error')",
            name="ck_chat_turns_status",
        ),
        sa.ForeignKeyConstraint(
            ["assistant_message_id"],
            ["chat_messages.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_message_id"],
            ["chat_messages.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assistant_message_id",
            name="uq_chat_turns_assistant_message",
        ),
        sa.UniqueConstraint(
            "meeting_id",
            "sequence_no",
            name="uq_chat_turns_meeting_sequence",
        ),
        sa.UniqueConstraint(
            "user_message_id",
            name="uq_chat_turns_user_message",
        ),
    )
    op.create_index(
        "ix_chat_turns_meeting_id",
        "chat_turns",
        ["meeting_id"],
        unique=False,
    )
    op.create_index(
        "ix_chat_turns_meeting_status",
        "chat_turns",
        ["meeting_id", "status"],
        unique=False,
    )
    op.create_index(
        "uq_chat_turns_one_active_per_meeting",
        "chat_turns",
        ["meeting_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued','started')"),
    )

    op.create_table(
        "chat_message_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column(
            "chat_message_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("rating", sa.String(length=8), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "rating IN ('up','down','neutral')",
            name="ck_chat_message_feedback_rating",
        ),
        sa.CheckConstraint(
            "revision >= 1",
            name="ck_chat_message_feedback_revision",
        ),
        sa.ForeignKeyConstraint(
            ["chat_message_id"],
            ["chat_messages.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "chat_message_id",
            name="uq_chat_message_feedback_message",
        ),
    )
    op.create_index(
        "ix_chat_message_feedback_meeting_id",
        "chat_message_feedback",
        ["meeting_id"],
        unique=False,
    )

    op.create_table(
        "transcript_rag_indexes",
        sa.Column(
            "meeting_id",
            postgresql.UUID(as_uuid=False),
            nullable=False,
        ),
        sa.Column("generation", sa.String(length=96), nullable=False),
        sa.Column("transcript_version", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("vector_status", sa.String(length=24), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("segment_count", sa.Integer(), nullable=False),
        sa.Column("embedding_provider", sa.String(length=120), nullable=True),
        sa.Column("embedding_model", sa.String(length=180), nullable=True),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('building','ready','degraded','failed')",
            name="ck_transcript_rag_indexes_status",
        ),
        sa.CheckConstraint(
            "vector_status IN ('pending','ready','unavailable','failed')",
            name="ck_transcript_rag_indexes_vector_status",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("meeting_id"),
    )
    op.create_index(
        "ix_transcript_rag_indexes_status",
        "transcript_rag_indexes",
        ["status"],
        unique=False,
    )

    op.create_table(
        "transcript_rag_segments",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("segment_id", sa.String(length=160), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("speaker_name", sa.String(length=240), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=True),
        sa.Column("end_ms", sa.Integer(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("language", sa.String(length=32), nullable=True),
        sa.Column("transcript_version", sa.String(length=48), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "meeting_id",
            "segment_id",
            name="uq_transcript_rag_segments_meeting_segment",
        ),
        sa.UniqueConstraint(
            "meeting_id",
            "sequence_no",
            name="uq_transcript_rag_segments_meeting_sequence",
        ),
    )
    op.create_index(
        "ix_transcript_rag_segments_meeting_id",
        "transcript_rag_segments",
        ["meeting_id"],
        unique=False,
    )
    op.create_index(
        "ix_transcript_rag_segments_meeting_sequence",
        "transcript_rag_segments",
        ["meeting_id", "sequence_no"],
        unique=False,
    )

    op.create_table(
        "transcript_rag_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("chunk_id", sa.String(length=160), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("generation", sa.String(length=96), nullable=False),
        sa.Column("transcript_version", sa.String(length=48), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("retrieval_text", sa.Text(), nullable=False),
        sa.Column(
            "segment_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "speaker_names",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("start_ms", sa.Integer(), nullable=True),
        sa.Column("end_ms", sa.Integer(), nullable=True),
        sa.Column("previous_chunk_id", sa.String(length=160), nullable=True),
        sa.Column("next_chunk_id", sa.String(length=160), nullable=True),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column(
            "embedding",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("visibility", sa.String(length=40), nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "meeting_id",
            "chunk_id",
            name="uq_transcript_rag_chunks_meeting_chunk",
        ),
        sa.UniqueConstraint(
            "meeting_id",
            "sequence_no",
            name="uq_transcript_rag_chunks_meeting_sequence",
        ),
    )
    op.create_index(
        "ix_transcript_rag_chunks_generation",
        "transcript_rag_chunks",
        ["generation"],
        unique=False,
    )
    op.create_index(
        "ix_transcript_rag_chunks_meeting_id",
        "transcript_rag_chunks",
        ["meeting_id"],
        unique=False,
    )
    op.create_index(
        "ix_transcript_rag_chunks_meeting_sequence",
        "transcript_rag_chunks",
        ["meeting_id", "sequence_no"],
        unique=False,
    )
    op.create_index(
        "ix_transcript_rag_chunks_retrieval_text_trgm",
        "transcript_rag_chunks",
        [sa.text("lower(retrieval_text)")],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"lower(retrieval_text)": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index(
        "ix_transcript_rag_chunks_retrieval_text_trgm",
        table_name="transcript_rag_chunks",
        postgresql_using="gin",
    )
    op.drop_table("transcript_rag_chunks")
    op.drop_table("transcript_rag_segments")
    op.drop_table("transcript_rag_indexes")
    op.drop_table("chat_message_feedback")
    op.drop_table("chat_turns")
    op.drop_table("chat_messages")
    op.drop_table("meeting_assets")
    op.drop_table("meetings")
    op.drop_table("audit_events")
    op.drop_table("account_sessions")
    op.drop_table("users")

    postgresql.ENUM(name="meeting_asset_kind").drop(
        op.get_bind(),
        checkfirst=True,
    )
    postgresql.ENUM(name="meeting_status").drop(
        op.get_bind(),
        checkfirst=True,
    )
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
