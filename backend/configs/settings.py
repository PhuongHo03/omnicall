from functools import lru_cache
import os
from urllib.parse import quote_plus, urlsplit

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.configs.llm_endpoint import (
    DEFAULT_LLM_ENDPOINT_PATH,
    SUPPORTED_LLM_ENDPOINT_PATHS,
)


class Settings(BaseSettings):
    app_name: str = Field(default="Omnicall API", alias="APP_NAME")
    environment: str = Field(default="local", alias="APP_ENV")
    api_prefix: str = Field(default="/api", alias="API_PREFIX")
    cors_origins: list[str] = Field(default_factory=list, alias="CORS_ORIGINS")

    postgres_host: str = Field(default="postgres", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str = Field(default="omnicall", alias="POSTGRES_DB")
    postgres_user: str = Field(default="omnicall", alias="POSTGRES_USER")
    postgres_password: str = Field(default="change-me", alias="POSTGRES_PASSWORD")

    redis_host: str = Field(default="redis", alias="REDIS_HOST")
    redis_port: int = Field(default=6379, alias="REDIS_PORT")
    redis_password: str = Field(default="change-me", alias="REDIS_PASSWORD")
    redis_processing_lock_ttl_seconds: int = Field(
        default=900,
        ge=1,
        le=86400,
        alias="REDIS_PROCESSING_LOCK_TTL_SECONDS",
    )
    admin_metrics_cache_key: str = Field(default="admin:metrics:snapshot", alias="ADMIN_METRICS_CACHE_KEY")
    admin_metrics_cache_ttl_seconds: int = Field(default=10, alias="ADMIN_METRICS_CACHE_TTL_SECONDS")
    operational_log_stream_key: str = Field(default="admin:logs:operational", alias="OPERATIONAL_LOG_STREAM_KEY")
    operational_log_max_length: int = Field(default=1000, alias="OPERATIONAL_LOG_MAX_LENGTH")
    operational_log_ttl_seconds: int = Field(default=86400, alias="OPERATIONAL_LOG_TTL_SECONDS")
    operational_log_default_tail: int = Field(default=100, alias="OPERATIONAL_LOG_DEFAULT_TAIL")
    auth_session_ttl_hours: int = Field(default=168, alias="AUTH_SESSION_TTL_HOURS")

    rabbitmq_host: str = Field(default="rabbitmq", alias="RABBITMQ_HOST")
    rabbitmq_port: int = Field(default=5672, alias="RABBITMQ_PORT")
    rabbitmq_user: str = Field(default="omnicall", alias="RABBITMQ_USER")
    rabbitmq_password: str = Field(default="change-me", alias="RABBITMQ_PASSWORD")
    processing_reconciliation_interval_seconds: int = Field(
        default=60,
        alias="PROCESSING_RECONCILIATION_INTERVAL_SECONDS",
    )
    processing_reconciliation_stale_seconds: int = Field(
        default=120,
        alias="PROCESSING_RECONCILIATION_STALE_SECONDS",
    )
    processing_reconciliation_batch_size: int = Field(
        default=100,
        alias="PROCESSING_RECONCILIATION_BATCH_SIZE",
    )
    chat_turn_lease_seconds: int = Field(default=420, ge=30, le=1800, alias="CHAT_TURN_LEASE_SECONDS")

    minio_host: str = Field(default="minio", alias="MINIO_HOST")
    minio_port: int = Field(default=9000, alias="MINIO_PORT")
    minio_root_user: str = Field(default="omnicall", alias="MINIO_ROOT_USER")
    minio_root_password: str = Field(default="change-me", alias="MINIO_ROOT_PASSWORD")
    minio_bucket: str = Field(default="omnicall-meetings", alias="MINIO_BUCKET")
    minio_secure: bool = Field(default=False, alias="MINIO_SECURE")

    upload_max_bytes: int = Field(default=524288000, alias="UPLOAD_MAX_BYTES")
    upload_allowed_extensions: list[str] = Field(
        default_factory=lambda: [".aac", ".m4a", ".mp3", ".mp4", ".wav", ".webm"],
        alias="UPLOAD_ALLOWED_EXTENSIONS",
    )
    upload_allowed_content_types: list[str] = Field(
        default_factory=lambda: [
            "audio/aac",
            "audio/m4a",
            "audio/mpeg",
            "audio/mp4",
            "audio/wav",
            "audio/webm",
            "video/mp4",
            "video/webm",
        ],
        alias="UPLOAD_ALLOWED_CONTENT_TYPES",
    )

    vad_min_speech_ms: int = Field(default=300, alias="VAD_MIN_SPEECH_MS")
    vad_silence_gap_ms: int = Field(default=500, alias="VAD_SILENCE_GAP_MS")
    vad_energy_threshold: float = Field(default=0.012, alias="VAD_ENERGY_THRESHOLD")
    asr_timeout_seconds: float = Field(default=120.0, alias="ASR_TIMEOUT_SECONDS")
    asr_timeout_realtime_factor: float = Field(default=1.0, alias="ASR_TIMEOUT_REALTIME_FACTOR")
    asr_model: str = Field(default="whisper-large-v3-turbo", alias="ASR_MODEL")
    asr_compute_type: str = Field(default="int8", alias="ASR_COMPUTE_TYPE")
    asr_beam_size: int = Field(default=5, alias="ASR_BEAM_SIZE")
    asr_language: str = Field(default="auto", alias="ASR_LANGUAGE")
    asr_min_segment_confidence: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        alias="ASR_MIN_SEGMENT_CONFIDENCE",
    )
    asr_max_no_speech_probability: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        alias="ASR_MAX_NO_SPEECH_PROBABILITY",
    )
    embedding_model: str = Field(default="bge-m3", alias="EMBEDDING_MODEL")
    embedding_dimensions: int = Field(default=1024, alias="EMBEDDING_DIMENSIONS")
    embedding_timeout_seconds: float = Field(
        default=30.0,
        ge=0.1,
        le=300.0,
        alias="EMBEDDING_TIMEOUT_SECONDS",
    )
    embedding_batch_size: int = Field(default=16, alias="EMBEDDING_BATCH_SIZE")
    embedding_max_retries: int = Field(default=2, ge=0, le=10, alias="EMBEDDING_MAX_RETRIES")
    embedding_retry_backoff_seconds: float = Field(
        default=0.2,
        ge=0.0,
        le=60.0,
        alias="EMBEDDING_RETRY_BACKOFF_SECONDS",
    )
    embedding_contract_version: str = Field(default="v1", alias="EMBEDDING_CONTRACT_VERSION")
    transcript_rag_rerank_timeout_seconds: float = Field(
        default=30.0, alias="TRANSCRIPT_RAG_RERANK_TIMEOUT_SECONDS"
    )
    guardrail_model: str = Field(default="llama-guard3:1b", alias="GUARDRAIL_MODEL")
    guardrail_timeout_seconds: float = Field(default=60.0, alias="GUARDRAIL_TIMEOUT_SECONDS")
    guardrail_max_retries: int = Field(default=0, alias="GUARDRAIL_MAX_RETRIES")
    guardrail_input_enabled: bool = Field(default=True, alias="GUARDRAIL_INPUT_ENABLED")
    guardrail_output_enabled: bool = Field(default=True, alias="GUARDRAIL_OUTPUT_ENABLED")
    guardrail_strict_mode: bool = Field(default=False, alias="GUARDRAIL_STRICT_MODE")
    guardrail_pii_redaction_enabled: bool = Field(default=True, alias="GUARDRAIL_PII_REDACTION_ENABLED")
    transcript_rag_vector_provider: str = Field(
        default="milvus", alias="TRANSCRIPT_RAG_VECTOR_PROVIDER"
    )
    milvus_host: str = Field(default="milvus", alias="MILVUS_HOST")
    milvus_port: int = Field(default=19530, alias="MILVUS_PORT")

    llm_endpoint_base_url: str = Field(
        default="http://localhost:8001", min_length=1, alias="LLM_ENDPOINT_BASE_URL"
    )
    llm_endpoint_path: str = Field(
        default=DEFAULT_LLM_ENDPOINT_PATH,
        alias="LLM_ENDPOINT_PATH",
    )
    llm_endpoint_model: str = Field(
        default="default", min_length=1, alias="LLM_ENDPOINT_MODEL"
    )
    llm_endpoint_api_key: str = Field(default="", alias="LLM_ENDPOINT_API_KEY")
    llm_endpoint_context_capacity: int = Field(
        default=16384, gt=0, alias="LLM_ENDPOINT_CONTEXT_CAPACITY"
    )
    llm_endpoint_output_capacity: int = Field(
        default=4096, gt=0, alias="LLM_ENDPOINT_OUTPUT_CAPACITY"
    )
    llm_endpoint_timeout_seconds: float = Field(
        default=180.0, gt=0, alias="LLM_ENDPOINT_TIMEOUT_SECONDS"
    )
    llm_endpoint_max_retries: int = Field(
        default=1, ge=0, alias="LLM_ENDPOINT_MAX_RETRIES"
    )
    llm_endpoint_retry_backoff_seconds: float = Field(
        default=0.2, ge=0, alias="LLM_ENDPOINT_RETRY_BACKOFF_SECONDS"
    )
    llm_endpoint_concurrency: int = Field(
        default=4, gt=0, alias="LLM_ENDPOINT_CONCURRENCY"
    )
    ollama_base_url: str = Field(default="http://ollama:11434", alias="OLLAMA_BASE_URL")
    prometheus_url: str = Field(default="http://prometheus:9090", alias="PROMETHEUS_URL")

    # Rate limiting
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")
    rate_limit_auth_per_minute: int = Field(default=20, alias="RATE_LIMIT_AUTH_PER_MINUTE")
    rate_limit_meetings_per_minute: int = Field(default=300, alias="RATE_LIMIT_MEETINGS_PER_MINUTE")
    rate_limit_admin_per_minute: int = Field(default=180, alias="RATE_LIMIT_ADMIN_PER_MINUTE")
    rate_limit_public_per_minute: int = Field(default=10, alias="RATE_LIMIT_PUBLIC_PER_MINUTE")

    # Concurrency limiting
    concurrency_limit_per_account: int = Field(default=5, alias="CONCURRENCY_LIMIT_PER_ACCOUNT")
    concurrency_limit_meetings: int = Field(default=5, alias="CONCURRENCY_LIMIT_MEETINGS")
    concurrency_limit_admin: int = Field(default=3, alias="CONCURRENCY_LIMIT_ADMIN")
    concurrency_limit_auth: int = Field(default=3, alias="CONCURRENCY_LIMIT_AUTH")

    # Requests handled at once by one API process; keep at or below the database pool (5 + 10)
    max_in_flight_requests: int = Field(default=15, gt=0, alias="MAX_IN_FLIGHT_REQUESTS")

    # Task guard
    task_limit_per_meeting: int = Field(default=2, alias="TASK_LIMIT_PER_MEETING")
    task_limit_per_user: int = Field(default=5, alias="TASK_LIMIT_PER_USER")

    # Circuit breaker
    circuit_breaker_enabled: bool = Field(default=True, alias="CIRCUIT_BREAKER_ENABLED")
    circuit_breaker_failure_threshold: int = Field(default=5, alias="CIRCUIT_BREAKER_FAILURE_THRESHOLD")
    circuit_breaker_recovery_seconds: int = Field(default=30, alias="CIRCUIT_BREAKER_RECOVERY_SECONDS")

    # Agent Transcript RAG. Contract versions are source constants.
    chat_turn_timeout_seconds: float = Field(
        default=300.0, ge=10.0, le=900.0, alias="CHAT_TURN_TIMEOUT_SECONDS"
    )
    llm_prompt_data_policy: str = Field(default="trusted", alias="LLM_PROMPT_DATA_POLICY")
    transcript_rag_enabled: bool = Field(default=True, alias="TRANSCRIPT_RAG_ENABLED")
    transcript_rag_chat_enabled: bool = Field(default=True, alias="TRANSCRIPT_RAG_CHAT_ENABLED")
    transcript_rag_milvus_collection: str = Field(
        default="meeting_transcript_chunks",
        min_length=1,
        alias="TRANSCRIPT_RAG_MILVUS_COLLECTION",
    )
    transcript_rag_chunk_target_tokens: int = Field(
        default=420, ge=64, le=4000, alias="TRANSCRIPT_RAG_CHUNK_TARGET_TOKENS"
    )
    transcript_rag_chunk_hard_limit_tokens: int = Field(
        default=560, ge=96, le=6000, alias="TRANSCRIPT_RAG_CHUNK_HARD_LIMIT_TOKENS"
    )
    transcript_rag_chunk_overlap_segments: int = Field(
        default=1, ge=0, le=8, alias="TRANSCRIPT_RAG_CHUNK_OVERLAP_SEGMENTS"
    )
    transcript_rag_candidate_limit: int = Field(
        default=40, ge=4, le=200, alias="TRANSCRIPT_RAG_CANDIDATE_LIMIT"
    )
    transcript_rag_rerank_output_k: int = Field(
        default=8, ge=1, le=40, alias="TRANSCRIPT_RAG_RERANK_OUTPUT_K"
    )
    transcript_rag_context_max_chunks: int = Field(
        default=12, ge=1, le=40, alias="TRANSCRIPT_RAG_CONTEXT_MAX_CHUNKS"
    )
    transcript_rag_answer_context_max_chars: int = Field(
        default=8000,
        ge=1000,
        le=24000,
        alias="TRANSCRIPT_RAG_ANSWER_CONTEXT_MAX_CHARS",
    )
    transcript_rag_answer_max_output_tokens: int = Field(
        default=2048,
        ge=64,
        le=2048,
        alias="TRANSCRIPT_RAG_ANSWER_MAX_OUTPUT_TOKENS",
    )
    transcript_rag_answer_attempt_timeout_seconds: float = Field(
        default=180.0,
        ge=10.0,
        le=600.0,
        alias="TRANSCRIPT_RAG_ANSWER_ATTEMPT_TIMEOUT_SECONDS",
    )
    transcript_rag_answer_stage_deadline_seconds: float = Field(
        default=300.0,
        ge=30.0,
        le=900.0,
        alias="TRANSCRIPT_RAG_ANSWER_STAGE_DEADLINE_SECONDS",
    )
    transcript_rag_answer_repair_count: int = Field(
        default=2,
        ge=0,
        le=2,
        alias="TRANSCRIPT_RAG_ANSWER_REPAIR_COUNT",
    )
    transcript_rag_agent_max_rounds: int = Field(
        default=2,
        ge=1,
        le=3,
        alias="TRANSCRIPT_RAG_AGENT_MAX_ROUNDS",
    )
    transcript_rag_agent_max_tool_calls: int = Field(
        default=4,
        ge=1,
        le=8,
        alias="TRANSCRIPT_RAG_AGENT_MAX_TOOL_CALLS",
    )
    transcript_rag_agent_max_goals: int = Field(
        default=4,
        ge=1,
        le=6,
        alias="TRANSCRIPT_RAG_AGENT_MAX_GOALS",
    )
    transcript_rag_agent_max_evidence_chunks: int = Field(
        default=10,
        ge=2,
        le=20,
        alias="TRANSCRIPT_RAG_AGENT_MAX_EVIDENCE_CHUNKS",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        populate_by_name=True,
        extra="ignore",
    )

    @field_validator("llm_prompt_data_policy")
    @classmethod
    def validate_prompt_data_policy(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"trusted", "redact"}:
            raise ValueError("LLM_PROMPT_DATA_POLICY must be trusted or redact")
        return normalized

    @field_validator("llm_endpoint_base_url")
    @classmethod
    def validate_llm_endpoint_base_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        parsed = urlsplit(normalized)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "LLM_ENDPOINT_BASE_URL must be an HTTP(S) origin without a path, "
                "query, or fragment"
            )
        return normalized

    @field_validator("llm_endpoint_path", mode="before")
    @classmethod
    def validate_llm_endpoint_path(cls, value: object) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            return DEFAULT_LLM_ENDPOINT_PATH
        if normalized not in SUPPORTED_LLM_ENDPOINT_PATHS:
            supported = ", ".join(sorted(SUPPORTED_LLM_ENDPOINT_PATHS))
            raise ValueError(
                f"Unsupported LLM_ENDPOINT_PATH: {normalized}. "
                f"Supported values: {supported}"
            )
        return normalized

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_llm_environment(cls, values):
        legacy = {
            "LLM_PROVIDER", "LLM_API_BASE_URL", "LLM_API_KEY", "LLM_MODEL",
            "LLM_TIMEOUT_SECONDS", "LLM_MAX_RETRIES",
            "LLM_RETRY_BACKOFF_SECONDS", "LLM_FALLBACK_PROVIDER",
            "LLM_REASONING_MODE", "LLM_ENDPOINT_REASONING_MODE",
            "LLM_ENDPOINT_COMPATIBILITY",
            "LLM_ENDPOINT_SUPPORTS_REASONING_CONTROL",
        }
        supplied = {str(key).upper() for key in values} if isinstance(values, dict) else set()
        present = sorted((legacy & supplied) | {key for key in legacy if key in os.environ})
        if present:
            raise ValueError("legacy LLM environment variables are not supported: " + ",".join(present))
        return values

    @model_validator(mode="after")
    def validate_llm_registry(self) -> "Settings":
        if self.llm_endpoint_output_capacity > self.llm_endpoint_context_capacity:
            raise ValueError(
                "LLM_ENDPOINT_OUTPUT_CAPACITY cannot exceed LLM_ENDPOINT_CONTEXT_CAPACITY"
            )
        if (
            self.transcript_rag_chunk_hard_limit_tokens
            < self.transcript_rag_chunk_target_tokens
        ):
            raise ValueError(
                "TRANSCRIPT_RAG_CHUNK_HARD_LIMIT_TOKENS cannot be smaller than "
                "TRANSCRIPT_RAG_CHUNK_TARGET_TOKENS"
            )
        if (
            self.transcript_rag_rerank_output_k
            > self.transcript_rag_candidate_limit
        ):
            raise ValueError(
                "TRANSCRIPT_RAG_RERANK_OUTPUT_K cannot exceed "
                "TRANSCRIPT_RAG_CANDIDATE_LIMIT"
            )
        return self

    @property
    def llm_provider_priority(self) -> tuple[str]:
        return ("endpoint-primary",)

    @property
    def llm_provider_profiles(self) -> list[dict[str, object]]:
        """Build the internal registry from simple, independently configurable settings."""
        return [
            {
                "id": "endpoint-primary",
                "kind": "endpoint",
                "baseUrl": self.llm_endpoint_base_url,
                "endpointPath": self.llm_endpoint_path,
                "model": self.llm_endpoint_model,
                "apiKeyEnv": (
                    "LLM_ENDPOINT_API_KEY" if self.llm_endpoint_api_key else ""
                ),
                "contextCapacity": self.llm_endpoint_context_capacity,
                "outputCapacity": self.llm_endpoint_output_capacity,
                "requestTimeoutCapSeconds": self.llm_endpoint_timeout_seconds,
                "maxRetries": self.llm_endpoint_max_retries,
                "retryBackoffSeconds": self.llm_endpoint_retry_backoff_seconds,
                "concurrency": self.llm_endpoint_concurrency,
            },
        ]

    @model_validator(mode="after")
    def validate_chat_turn_lease(self) -> "Settings":
        embedding_attempts = self.embedding_max_retries + 1
        embedding_backoff = sum(
            self.embedding_retry_backoff_seconds * (2**attempt)
            for attempt in range(self.embedding_max_retries)
        )
        embedding_deadline = (
            self.embedding_timeout_seconds * embedding_attempts
            + embedding_backoff
        )
        guardrail_deadline = (
            max(0.1, self.guardrail_timeout_seconds)
            * (max(0, self.guardrail_max_retries) + 1)
        )
        required_lease = max(
            self.chat_turn_timeout_seconds + guardrail_deadline + 30,
            embedding_deadline + 60,
        )
        if self.chat_turn_lease_seconds < required_lease:
            raise ValueError(
                "CHAT_TURN_LEASE_SECONDS must cover the longest guarded RAG stage "
                "(chat turn, embedding retries, or guardrail) plus its safety margin"
            )
        return self

    @computed_field
    @property
    def database_url(self) -> str:
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password)
        return (
            f"postgresql+psycopg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @computed_field
    @property
    def rabbitmq_url(self) -> str:
        user = quote_plus(self.rabbitmq_user)
        password = quote_plus(self.rabbitmq_password)
        return f"amqp://{user}:{password}@{self.rabbitmq_host}:{self.rabbitmq_port}//"

    @computed_field
    @property
    def redis_url(self) -> str:
        password = quote_plus(self.redis_password)
        return f"redis://:{password}@{self.redis_host}:{self.redis_port}/0"

    @computed_field
    @property
    def minio_endpoint(self) -> str:
        return f"{self.minio_host}:{self.minio_port}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def transcript_agent_runtime_summary(settings: Settings) -> dict[str, object]:
    """Return only non-secret effective settings for startup diagnostics."""
    from backend.providers.llm.registry import parse_provider_profiles
    profiles, _priority = parse_provider_profiles(
        settings.llm_provider_profiles, settings.llm_provider_priority
    )
    return {
        "chatTurnTimeoutSeconds": settings.chat_turn_timeout_seconds,
        "embeddingTimeoutSeconds": settings.embedding_timeout_seconds,
        "embeddingMaxRetries": settings.embedding_max_retries,
        "promptDataPolicy": settings.llm_prompt_data_policy,
        "turnLeaseSeconds": settings.chat_turn_lease_seconds,
        "transcriptRag": {
            "enabled": settings.transcript_rag_enabled,
            "chatEnabled": settings.transcript_rag_chat_enabled,
            "collection": settings.transcript_rag_milvus_collection,
            "chunkTargetTokens": settings.transcript_rag_chunk_target_tokens,
            "chunkHardLimitTokens": settings.transcript_rag_chunk_hard_limit_tokens,
            "chunkOverlapSegments": settings.transcript_rag_chunk_overlap_segments,
            "candidateLimit": settings.transcript_rag_candidate_limit,
            "rerankOutputK": settings.transcript_rag_rerank_output_k,
            "contextMaxChunks": settings.transcript_rag_context_max_chunks,
            "answerContextMaxChars": settings.transcript_rag_answer_context_max_chars,
            "answerMaxOutputTokens": settings.transcript_rag_answer_max_output_tokens,
            "answerAttemptTimeoutSeconds": (
                settings.transcript_rag_answer_attempt_timeout_seconds
            ),
            "answerStageDeadlineSeconds": (
                settings.transcript_rag_answer_stage_deadline_seconds
            ),
            "answerRepairCount": settings.transcript_rag_answer_repair_count,
            "agentMaxRounds": settings.transcript_rag_agent_max_rounds,
            "agentMaxToolCalls": settings.transcript_rag_agent_max_tool_calls,
            "agentMaxGoals": settings.transcript_rag_agent_max_goals,
            "agentMaxEvidenceChunks": (
                settings.transcript_rag_agent_max_evidence_chunks
            ),
        },
        "pipelineContract": "transcript-agent.v1",
        "retrievalContract": "transcript-rag.v1",
        "providerProfiles": [
            {
                "id": item.profile_id,
                "kind": item.kind,
                "endpointPath": item.endpoint_path,
                "model": item.model,
                "contextCapacity": item.context_capacity,
                "outputCapacity": item.output_capacity,
                "profileDigest": item.profile_digest,
            }
            for item in profiles
        ],
    }
