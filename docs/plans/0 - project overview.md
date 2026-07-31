# Project Overview

## Product

Omnicall converts uploaded or recorded meeting audio into a timestamped,
speaker-aware transcript and provides an evidence-cited conversational Agent.
The active architecture is transcript-only; structured JSON is used only for
bounded LLM response schemas.

## Tech Stack

| Area | Technology |
|---|---|
| Frontend | React, TypeScript, Vite |
| Backend | Python, FastAPI, SQLAlchemy, Alembic |
| Workers | Celery |
| Durable data | PostgreSQL |
| Files | MinIO |
| Temporary coordination | Redis |
| Queue | RabbitMQ |
| Vectors | Milvus |
| Models | OpenAI-compatible Chat Completions/Responses endpoint; local ASR/embedding/rerank/guardrail |
| Gateway/metrics | NGINX, Prometheus |

## Current Flow

```text
Audio
→ preprocessing / VAD
→ ASR + diarization
→ transcript segments
→ chunks + speaker/time metadata
→ PostgreSQL lexical + Milvus vector index
→ READY

Question
→ input policy
→ Agent direct/retrieve decision
→ transcript tools
→ RRF + reranker
→ bounded synthesis/review
→ citation validation
→ output policy
→ durable answer
```

Admin operational logs preserve typed provenance for rules, model providers and
models, deterministic implementations, retrieval tools/resources, and actual
contract versions. Expected policy blocks are warnings rather than execution
errors.

Chat requests are accepted as `processing`; durable turns terminate as
`completed`, `blocked`, or `error`, exposed over SSE as `done`, `blocked`, or
`error`. Model failures use the public `error` evidence state and retain
`model_unavailable` or `model_response_invalid` as durable/Admin-visible error
codes.

The pending chat bubble exposes seven stable phases. Citation validation and
output policy remain distinct trace stages but share the review message;
skipped work is not emitted as live progress, and persistence is announced
before the lease-revalidated terminal commit.

## Durable Model

| Table family | Purpose |
|---|---|
| users/sessions/audit | Identity and audit |
| meetings/assets | Meeting lifecycle and MinIO references |
| transcript_rag_indexes | Per-meeting generation/readiness |
| transcript_rag_segments | Authoritative ordered transcript |
| transcript_rag_chunks | Search units and metadata |
| chat_messages/chat_turns/feedback | Durable Agent conversation |

Migration `0001_initial_schema` is the single frozen transcript-only baseline.
Existing environments are stamped to this revision only after schema
verification; new databases can upgrade directly from an empty state.

## Active Public Meeting APIs

| Method | Route |
|---|---|
| `GET/POST` | `/api/meetings` |
| `GET/PATCH/DELETE` | `/api/meetings/{meetingId}` |
| `POST` | `/api/meetings/{meetingId}/assets` |
| `POST` | `/api/meetings/{meetingId}/process` |
| `GET` | `/api/meetings/{meetingId}/transcript` |
| `GET/POST` | `/api/meetings/{meetingId}/chat` |
| `PUT` | `/api/meetings/{meetingId}/chat/messages/{messageId}/feedback` |

## Runtime

| Resource | Detail |
|---|---|
| Gateway | `http://127.0.0.1:8080` |
| Adminer | `http://127.0.0.1:8081` |
| MinIO Console | `http://127.0.0.1:8082` |
| Milvus WebUI | `http://127.0.0.1:8083/webui` |
| RedisInsight | `http://127.0.0.1:8084` |
| RabbitMQ | `http://127.0.0.1:8085` |
| Prometheus | `http://127.0.0.1:8086` |
| Ollama | `http://127.0.0.1:11434` |

The root `docker-compose.yml` is the sole Compose definition. `.env.example`
documents required inputs; the ignored `.env` contains environment-specific
values.

## Project Structure

```text
backend/
├── controllers/
├── dtos/
├── models/
├── providers/
├── repositories/
├── services/
├── tasks/
└── transcript_rag/
frontend/src/
├── routes/
├── features/
└── shared/
docs/
├── explanations/
└── plans/
```

## Explanation Files

- `docs/explanations/backend-explanation.md`
- `docs/explanations/frontend-explanation.md`
- `docs/explanations/worker-explanation.md`
- `docs/explanations/infrastructure-explanation.md`

## Phase Summary

| Phase | Name | Status |
|---|---|---|
| 1-47 | Historical platform and retrieval evolution | Done / superseded where applicable |
| 48 | Adaptive meeting schema experiment | Superseded |
| 49 | Capability-routed compatibility pipeline | Superseded |
| 50 | Role-aware execution profiles | Superseded |
| 51 | Transcript-only hard cleanup | Done |
| 52 | Frontend design system consolidation | Done |

Phase 51 remains the transcript/data-flow architecture authority. Phase 52 is
the frontend visual-system authority.
