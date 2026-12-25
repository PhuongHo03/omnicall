# Infrastructure Explanation

> **Phase 51 authority:** Compose exposes one transcript processing runtime and
> one Agent Transcript RAG runtime.

## Services

| Service | Responsibility |
|---|---|
| `nginx` | Public gateway |
| `frontend` | React/Vite UI |
| `backend` | FastAPI |
| `worker` | Meeting processing and reconciliation |
| `chat-worker` | Agent chat turns |
| `beat` | Reconciliation schedule |
| `postgres` | Durable source of truth |
| `minio` | Source file bytes |
| `redis` | Locks, streams, temporary coordination |
| `rabbitmq` | Task delivery |
| `milvus` | Transcript vector embeddings |
| `ollama` | Local embedding/guardrail runtime |
| `prometheus` | Internal metrics |

## Active Configuration

The root `.env` and `.env.example` contain the same keys. Important Transcript
RAG settings include:

| Variable | Purpose |
|---|---|
| `MAX_IN_FLIGHT_REQUESTS` | Requests one API process handles at once; keep at or below the database pool of 15 |
| `CHAT_TURN_TIMEOUT_SECONDS` | Overall post-input-policy chat budget |
| `TRANSCRIPT_RAG_VECTOR_PROVIDER` | `milvus` or lexical-only fallback |
| `TRANSCRIPT_RAG_MILVUS_COLLECTION` | Active transcript collection |
| `TRANSCRIPT_RAG_CHUNK_*` | Chunk target, hard limit, and overlap |
| `TRANSCRIPT_RAG_CANDIDATE_LIMIT` | Retrieval candidate bound |
| `TRANSCRIPT_RAG_RERANK_OUTPUT_K` | Reranked context bound |
| `TRANSCRIPT_RAG_RERANK_TIMEOUT_SECONDS` | Local reranker timeout |
| `TRANSCRIPT_RAG_AGENT_*` | Agent rounds, tools, goals, and evidence bounds |
| `TRANSCRIPT_RAG_ANSWER_MAX_OUTPUT_TOKENS` | Per-attempt structured answer budget; defaults to 2048 |
| `TRANSCRIPT_RAG_ANSWER_REPAIR_COUNT` | Bounded contract repairs; defaults to 2 |
| `LLM_ENDPOINT_BASE_URL`, `LLM_ENDPOINT_PATH`, `LLM_ENDPOINT_MODEL`, `LLM_ENDPOINT_API_KEY` | Sole generative LLM endpoint and API contract |
| `LLM_ENDPOINT_TIMEOUT_SECONDS` | Endpoint attempt cap; defaults to 180 seconds |
| `OLLAMA_BASE_URL` | Local embedding/guardrail runtime URL |
| `OLLAMA_MAX_LOADED_MODELS` | Bound for the two local specialized models |

`docker-compose.yml` is the only Compose definition. The removed production
overlay contained no overrides and rendered an identical configuration.
`LLM_ENDPOINT_BASE_URL` and `LLM_ENDPOINT_MODEL` are required Compose inputs.
The base URL contains only the endpoint origin, for example
`http://192.168.2.178:8000`. `LLM_ENDPOINT_PATH` selects either
`/v1/chat/completions` or `/v1/responses`; an unset or blank value defaults to
Chat Completions, while any other path fails Settings validation at startup.
The retired `LLM_ENDPOINT_COMPATIBILITY` setting, custom `/generate-json`
transport, and all reasoning-control settings are not supported. The example
file uses neutral placeholders rather than environment-specific hosts or model
names.

Startup validates LLM capacities, chunk limits, retrieval bounds, and the chat
lease safety margin. Backend startup logs a non-secret
`transcript_agent.runtime_config` summary.

Compose passes the answer output, attempt-timeout, stage-deadline, and repair
bounds explicitly to backend and worker services. The 2048-token output and
180-second endpoint caps accommodate NIM Responses implementations that emit
reasoning in text mode, while the existing 300-second stage and turn deadlines
remain the hard upper bounds. These bounds do not turn a server that ignores
Responses structured output into a contract-compliant endpoint.

`ollama-init` pulls only `bge-m3` and `llama-guard3:1b`, then
prewarms the guardrail model. No generative LLM is downloaded into the managed
Ollama volume. Agent planning, synthesis, and review depend on the configured
OpenAI-compatible Chat Completions or Responses endpoint.

The Milvus transcript collection has a fixed vector size. When
`EMBEDDING_DIMENSIONS` changes, for example from `nomic-embed-text` (768) to
`bge-m3` (1024), the backend drops the collection and creates it again, so
meetings processed earlier have no vectors until they are processed again.
Keep `EMBEDDING_MODEL=nomic-embed-text` and `EMBEDDING_DIMENSIONS=768` in
`.env` to stay on the old index.

## Data Migration

Revision `0001_initial_schema` is the single active head. It:

1. explicitly creates the transcript-only PostgreSQL schema;
2. contains no retired extraction, qualification, staging, or JSON-RAG tables;
   and
3. supports clean upgrade and downgrade verification on an empty database.

The previous `0002` through `0005` chain was squashed after the deployed schema
was verified to match the new baseline. An existing environment must be backed
up and stamped to `0001_initial_schema` before deploying source that no longer
contains those revisions. A new environment runs `alembic upgrade head`
directly. Store operational dumps outside the source tree and manage them with
the deployment's retention and access-control policy.

The active Milvus application collection is `meeting_transcript_chunks`. The
retired collection is not configured or accessed by source.

## Repository Hygiene

Generated qualification reports, database dumps, chat exports, environment
snapshots, Python caches, test caches, and frontend build output are not source
artifacts. Root-level `/artifacts/` and `/backups/` are ignored to prevent local
diagnostic or rollback data from being committed. In particular, environment
snapshots and meeting exports must not be retained inside the repository.
The ignored `.env` contains deployment secrets and should be readable only by
its owner (`0600`); `.env.example` remains the non-secret template.

## Continuous Integration

`.github/workflows/docker-build.yml` builds the backend, frontend, and
model-init images on every pull request and on manual runs. It publishes
nothing. The job summary shows the build time and image size.

## Deployment

```bash
docker compose build backend worker chat-worker beat frontend
docker compose stop backend worker chat-worker beat
docker compose run --rm --no-deps backend alembic upgrade head
docker compose up -d --force-recreate backend worker chat-worker beat frontend
docker compose ps
```

The baseline upgrade is intended for an empty database. Revision stamping is a
one-time deployment coordination step for an already migrated database; it does
not execute schema downgrade operations.

*Document reflects project state at **Phase 51**.*
