<div align="center">

# Omnicall

Transcript-first meeting search with an agent-controlled, evidence-verified chat.

![Python](https://img.shields.io/badge/Python-FastAPI-3776AB?style=for-the-badge&logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-Vite-61DAFB?style=for-the-badge&logo=react&logoColor=111111)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Source%20of%20Truth-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![RabbitMQ](https://img.shields.io/badge/RabbitMQ-Celery-FF6600?style=for-the-badge&logo=rabbitmq&logoColor=white)
![Milvus](https://img.shields.io/badge/Milvus-Derived%20Vectors-00A1EA?style=for-the-badge)
![Ollama](https://img.shields.io/badge/Ollama-Local%20Fallback-111111?style=for-the-badge)

[System](#system-overview) · [Flow](#system-flow) · [Quick Start](#quick-start) · [Pipelines](#application-pipelines) · [Deployment](#deployment-profiles) · [Repository](#repository-map) · [Docs](#documentation-index)

</div>

## System Overview

Omnicall turns meeting audio into an authoritative timestamped transcript. The
Agent Transcript RAG runtime decides whether to answer directly or retrieve
evidence through lexical, semantic, hybrid, overview, time-range, speaker, and
neighbor-expansion tools.

| Boundary | Responsibility |
|---|---|
| Frontend | Meeting workspace, recording/playback, transcript display, citations, and Agent trace |
| Gateway | Public routing and edge concerns |
| Backend | Authorization, APIs, validation, chat lifecycle, and durable state |
| Worker | Retryable audio processing, transcript indexing, and chat execution |
| PostgreSQL | Meetings, assets, transcript segments/chunks/index state, chat, and feedback |
| MinIO | Source audio and file bytes |
| Redis | Temporary locks, streams, and coordination |
| RabbitMQ | Durable asynchronous task delivery |
| Milvus | Rebuildable transcript chunk vectors |

## System Flow

```mermaid
flowchart LR
    UI[React UI] --> GW[NGINX]
    GW --> API[FastAPI]
    API --> PG[(PostgreSQL)]
    API --> MQ[(RabbitMQ)]
    API --> S3[(MinIO)]
    MQ --> W[Processing Worker]
    W --> Audio[Preprocess / VAD / ASR / Diarization]
    Audio --> Seg[Transcript segments]
    Seg --> Chunk[Chunk + metadata]
    Chunk --> PG
    Chunk --> Vec[(Milvus)]
    MQ --> CW[Chat Worker]
    CW --> Agent[Transcript Agent]
    Agent --> Tools[Lexical + vector + transcript tools]
    Tools --> RRF[RRF + reranker]
    RRF --> Verify[Answer + citation validation]
    Verify --> PG
```

The active chat contract is `transcript-agent.v1`. JSON is used only as a
bounded structured-output protocol between the Agent and an LLM; it is not a
meeting intelligence store or retrieval source.

## Quick Start

```bash
cp .env.example .env
docker compose up -d --build
docker compose exec -T backend alembic upgrade head
curl http://127.0.0.1:8080/api/health
```

Run verification:

```bash
docker compose run --rm --no-deps backend \
  python -m unittest discover -s backend/tests -p 'test_*.py'
npm --prefix frontend test -- --run
npm --prefix frontend run build
docker compose config -q
```

| Local service | URL |
|---|---|
| Gateway | `http://127.0.0.1:8080` |
| Adminer | `http://127.0.0.1:8081` |
| MinIO Console | `http://127.0.0.1:8082` |
| Milvus WebUI | `http://127.0.0.1:8083/webui` |
| RedisInsight | `http://127.0.0.1:8084` |
| RabbitMQ | `http://127.0.0.1:8085` |
| Prometheus | `http://127.0.0.1:8086` |
| Ollama | `http://127.0.0.1:11434` |

## Application Pipelines

| Pipeline | Current flow |
|---|---|
| Upload | Auth → meeting row → MinIO asset → RabbitMQ processing task |
| Processing | Audio → preprocessing/VAD → ASR/diarization → transcript segments → chunks/metadata → embeddings → PostgreSQL/Milvus → `READY` |
| Chat | Durable turn → input policy → Agent decision → direct response or bounded tools → synthesis/review → citation validation → output policy → persistence/SSE |
| Retrieval | PostgreSQL lexical + Milvus vector → RRF → local reranker → bounded evidence ledger |
| Playback | Source asset plus transcript entries from `GET /api/meetings/{meetingId}/transcript` |
| Feedback | Rating persistence; memory and answer cache remain disabled |

## Deployment Profiles

| Profile | Model strategy | Status |
|---|---|---|
| Endpoint-backed | OpenAI-compatible generative LLM endpoint plus local ASR, embedding, rerank, and guardrail models | Supported |

There is one processing pipeline and one chat pipeline. There is no runtime
switch or fallback to the retired structured meeting extraction flow.

## Repository Map

```text
.
├── backend/
│   ├── controllers/              <- HTTP boundaries
│   ├── repositories/             <- Durable data access
│   ├── services/                 <- Meeting/chat orchestration
│   ├── transcript_rag/           <- Agent, tools, retrieval, providers, verification
│   ├── tasks/                    <- Celery entry points
│   └── migrations/               <- Alembic schema history
├── frontend/src/
│   ├── routes/                   <- Framework-native routing
│   ├── features/                 <- Feature-layered UI
│   └── shared/                   <- Cross-feature UI/utilities
├── infras/                       <- NGINX, Prometheus, model bootstrap
├── docs/explanations/            <- Source-derived behavior
├── docs/plans/                   <- Roadmap and acceptance status
└── docker-compose.yml            <- Service wiring and runtime defaults
```

## Documentation Index

| Document | Purpose |
|---|---|
| `docs/plans/51 - transcript only hard cleanup.md` | Cleanup scope and verified acceptance |
| `docs/plans/0 - project overview.md` | Current architecture and runtime surface |
| `docs/explanations/backend-explanation.md` | Backend APIs, persistence, Agent runtime, and security |
| `docs/explanations/worker-explanation.md` | Processing/chat task ownership and retries |
| `docs/explanations/infrastructure-explanation.md` | Compose, settings, migration, and storage |
| `docs/explanations/frontend-explanation.md` | Feature layers, transcript playback, chat, and traces |

## Notes On Accuracy

- Revision `0001_initial_schema` is the single frozen transcript-only baseline;
  it creates only the current authoritative tables, constraints, and indexes.
- `meeting_transcript_chunks` is the only active Milvus application collection.
- Environments created before the baseline squash must be stamped to `0001`
  only after their schema has been verified against the current metadata.
- The Agent can perform multiple bounded retrieval rounds, but quality still
  depends on transcript accuracy, model behavior, and available evidence.
- Current verification is recorded in the Phase 51 plan.
