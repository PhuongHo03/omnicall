# Backend Explanation

> **Phase 51 authority:** Omnicall has one meeting-processing path and one chat
> path. Both are transcript-first. The retired structured meeting extraction
> runtime is absent from backend imports, routes, repositories, services, and
> models.

## Boundaries

```text
backend/
├── controllers/meeting_controller.py
├── dtos/
├── models/
├── providers/
│   ├── llm/
│   ├── voice/
│   ├── embedding_provider.py
│   ├── guardrail_provider.py
│   └── queue_provider.py
├── repositories/
│   ├── meeting_repository.py
│   └── chat_repository.py
├── services/
│   ├── processing_pipeline_service.py
│   ├── chat_service.py
│   ├── chat_availability_service.py
│   └── chat_output_policy.py
└── transcript_rag/
    ├── agent/
    ├── controllers/
    ├── dtos/
    ├── models/
    ├── providers/
    ├── repositories/
    ├── services/
    └── tools/
```

Controllers own HTTP translation. Services own authorization-aware use cases
and state transitions. Repositories own SQLAlchemy access. Providers own
external model, vector, storage, queue, and guardrail calls. `transcript_rag`
contains the full Agent and retrieval implementation without importing another
RAG runtime.

## Meeting Processing

```text
uploaded asset
→ PROCESSING
→ audio preprocessing / VAD
→ ASR and diarization
→ durable transcript segments
→ transcript chunks with speakers, time ranges, neighbors, and metadata
→ embeddings and Milvus upsert
→ READY
```

`ProcessingPipelineService` treats a searchable transcript index with at least
one chunk as the success condition. `ready` and PostgreSQL-only `degraded`
indexes are chat-capable. A transcription or indexing failure marks the meeting
`FAILED` with a safe public reason. There is no optional post-index extraction
stage.

## Agent Transcript RAG

`MeetingChatService` persists one durable user message and `chat_turn`, queues
only the turn ID, applies input/output guardrails, and delegates every accepted
turn to `TranscriptRAGPipelineAdapter`. It does not construct or fall back to
another pipeline.

The Agent selects either:

- `respond` for greetings and other questions that need no meeting evidence; or
- bounded retrieval using `hybrid_search`, `lexical_search`,
  `semantic_search`, `transcript_overview`, `speaker_roster`, `time_range`, or
  `expand_context`.

Retrieved candidates are fused with RRF, reranked, bounded in an evidence
ledger, synthesized, reviewed, and citation-validated. The Agent may revise its
tool plan and run another retrieval round within configured round/tool/evidence
limits. Planning, synthesis, and review use the single configured
OpenAI-compatible endpoint; there is no local generative-LLM fallback.

Endpoint transport failures stop before additional retrieval work and persist
an error turn with `model_unavailable`. Endpoint responses that remain invalid
after the bounded contract-repair attempt persist `model_response_invalid`.
Neither condition is reported as missing transcript evidence. Attempt outcomes,
error codes, and deterministic validation errors remain in the Agent trace.

The active persisted trace contract is `transcript-agent.v1`. LLM requests use
JSON Schema only as a structured communication protocol for decisions, drafts,
and reviews. Meeting facts remain authoritative only when tied to stored
transcript chunks and validated citations.

Live SSE progress uses the same canonical Agent stage names as the persisted
trace: planning, tools, synthesis, review, citation validation, output policy,
and persistence. Tool-stage events carry only UI-safe progress details such as
the round, public tool names, call count, and evidence count; raw tool
arguments, retrieved text, and hidden reasoning are not included. A bounded
cumulative progress snapshot is stored with the active turn so SSE reconnects
can replay the steps already completed instead of returning only the latest
stage. Each persisted tools stage contains only the executions performed in
that round; the Agent's internal evidence ledger remains cumulative across
rounds.

## Operational Log Provenance

Admin operational events use typed executor provenance rather than treating
every technical value as a generic provider or version. Agent planning,
synthesis, and review are `llm` executions with separate provider/model fields;
input/output policy is either a model-backed `guardrail` or a `rule` with a
named rule resource; retrieval rounds are `tool` aggregates whose nested
metadata identifies embedding, vector, and reranker implementations. Pipeline
versions are reserved for actual contract or algorithm versions. Policy blocks
are `warning` events, while execution failures remain `error`.
The retired model-fallback provenance field is not part of new operational
events or the Admin Logs DTO/UI.

The read path repairs retained Redis events written by the earlier contract:
model names previously stored as pipeline versions are restored to `model`,
rule identifiers are restored to `resource`, and policy blocks are normalized
from error to warning. New allowed input-policy events also retain their
provider, model/rule, decision category, confidence, latency, and prompt
version.

## Public Meeting APIs

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/api/meetings` | Owner-scoped meeting list |
| `POST` | `/api/meetings` | Create meeting |
| `GET` | `/api/meetings/{id}` | Meeting and transcript-chat readiness |
| `PATCH` | `/api/meetings/{id}` | Rename meeting |
| `DELETE` | `/api/meetings/{id}` | Delete meeting, asset, transcript vectors, and durable rows |
| `POST` | `/api/meetings/{id}/assets` | Upload source media |
| `POST` | `/api/meetings/{id}/process` | Queue transcript processing |
| `GET` | `/api/meetings/{id}/transcript` | Ordered owner-scoped transcript entries |
| `POST` | `/api/meetings/{id}/chat` | Queue an Agent turn |
| `GET` | `/api/meetings/{id}/chat` | Read durable chat history |

Chat availability is derived only from `transcript_rag_indexes`: status must be
`ready` or `degraded`, and `chunk_count` must be positive.

## Persistence

PostgreSQL owns meetings, assets, transcript indexes, transcript segments,
transcript chunks, chat messages, chat turns, feedback, users, sessions, and
audit events. MinIO owns file bytes. Milvus owns rebuildable embeddings only.
Redis and RabbitMQ do not own business truth.

Migration `0001_initial_schema` is the frozen transcript-only baseline. It
explicitly creates the current identity, meeting, chat, feedback, and
`transcript_rag_*` tables together with their constraints and indexes. It does
not import ORM metadata at migration runtime and contains no retired extraction,
qualification, staging, or JSON-RAG tables.

## Safety And Privacy

- Every meeting/transcript query is owner-scoped.
- User input is secret-redacted before durable storage.
- Transcript evidence is privacy-filtered before LLM synthesis.
- A final answer cannot cite a chunk outside the authorized meeting.
- Provider prompts and hidden reasoning are not returned in public metadata.
- Meeting deletion removes the active transcript vectors before durable rows.

*Document reflects project state at **Phase 51**.*
