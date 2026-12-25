# Backend Explanation

> **Phase 51 authority:** Omnicall has one meeting-processing path and one chat
> path. Both are transcript-first. The retired structured meeting extraction
> runtime is absent from backend imports, routes, repositories, services, and
> models.

## Boundaries

```text
backend/
├── configs/llm_endpoint.py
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

## Requests In Flight

`InFlightLimitMiddleware` is the outermost middleware. One API process handles at
most `MAX_IN_FLIGHT_REQUESTS` requests at once (15 by default) and the rest wait
in memory. Each request holds one database connection while it waits for a worker
thread, so the value must stay at or below the SQLAlchemy pool (5 plus 10
overflow). Above that, waiting threads and waiting connections block each other
and the API stops answering.

The chat event stream closes its database session before it starts sending, and
gives its place back when the response starts, so open chat panels do not use up
either limit. Each open stream still occupies one of the 40 worker threads.

The meeting list loads the newest asset and the transcript index of a whole page
with one query each.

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

Accepted chat requests always return `processing`. Durable turns use `queued`
and `started` while active, then terminate as `completed`, `blocked`, or
`error`. SSE exposes those terminal outcomes as `done`, `blocked`, or `error`;
there is no separate ambiguous-input terminal state.

The Agent selects either:

- `respond` for greetings and other questions that need no meeting evidence; or
- bounded retrieval using `hybrid_search`, `lexical_search`,
  `semantic_search`, `transcript_overview`, `speaker_roster`, `time_range`, or
  `expand_context`.

Retrieved candidates are fused with RRF (vector results weigh three times the
keyword results), and the best 20 are reranked by a model runner that stays
loaded between questions. When the reranker times out, the fused order is kept.
The result is bounded in an evidence ledger, synthesized, reviewed, and citation-validated. The Agent may revise its
tool plan and run another retrieval round within configured round/tool/evidence
limits. Planning, synthesis, and review use the single configured
OpenAI-compatible endpoint. `LLM_ENDPOINT_BASE_URL` supplies only the endpoint
origin, and `LLM_ENDPOINT_PATH` selects one of two implemented contracts:

- `/v1/chat/completions` sends `messages` plus `response_format`, parses
  `choices[0].message.content`, and reports `openai-chat-completions`.
- `/v1/responses` sends `instructions` plus `input`, requests the same JSON
  Schema semantics through `text.format`, parses `output_text`, and reports
  `openai-responses`.

Both adapters prefer native JSON Schema and fall back to JSON object mode only
when the endpoint explicitly rejects the schema request. Some NIM/vLLM
Responses implementations accept `text.format` but silently execute text mode.
For that compatibility case only, the Responses adapter can recover the last
complete JSON object from surrounding reasoning text; the Transcript executor
still validates the recovered object against the requested schema. This is a
response parser, not a custom request endpoint or a cross-endpoint fallback.
Recovery is best-effort: a Responses server that silently ignores
`text.format` cannot be considered reliable for Omnicall when it emits no
complete final object or an object with the wrong contract.

Omnicall does not configure reasoning for either endpoint. It always uses the
model/server default and sends no provider-specific thinking-control parameter.

An unset or blank path defaults to Chat Completions. Unsupported paths fail
Settings validation at startup. There is no custom JSON adapter, automatic
cross-endpoint fallback, local generative-LLM fallback, or reasoning-control
configuration.

Endpoint transport failures stop before additional retrieval work. Endpoint
responses that remain invalid after the bounded contract-repair attempt also
terminate immediately. Both conditions persist `evidenceState=error` and an
error turn; their typed durable `errorCode` is respectively
`model_unavailable` or `model_response_invalid`. Neither condition is reported
as missing transcript evidence. HTTP, timeout, connection, and endpoint-status
failures produce a `provider_error` attempt. A response that was received but
cannot satisfy the model contract—invalid response JSON, invalid content JSON,
non-object content, empty content, or exhausted output—produces a
`contract_error` attempt and consumes the next bounded repair attempt when one
remains. Parse failures and parsed-but-schema-invalid responses therefore use
the same repair budget. Attempt outcomes, lower-level error codes, and
deterministic validation errors remain in the Agent trace and Admin logs.

The active persisted trace contract is `transcript-agent.v1`. LLM requests use
JSON Schema only as a structured communication protocol for decisions, drafts,
and reviews. Meeting facts remain authoritative only when tied to stored
transcript chunks and validated citations.

Live SSE progress uses canonical Agent stage names from the persisted trace.
The chat bubble presents seven user-facing phases: queued, request gate,
planning, tools, synthesis, review, and persistence. Review, citation
validation, and output policy share one review message; skipped citation
validation and non-executed output policy do not emit fabricated live events.
Persistence progress is published before the terminal write, then lease
ownership is revalidated before the assistant message and turn are committed.
The final trace includes its succeeded persistence stage before the assistant
message is inserted, so history reads retain the stage after commit.
The terminal SSE event is emitted only after that commit succeeds.

Tool-stage events carry only UI-safe progress details such as the round, public
tool names, call count, and evidence count; raw tool arguments, retrieved text,
and hidden reasoning are not included. A bounded cumulative progress snapshot
is stored with the active turn so SSE reconnects can replay the steps already
completed instead of returning only the latest stage. The worker also publishes
that committed cumulative snapshot with every live status event, so a later
stage can restore earlier phases when an individual Redis Pub/Sub event was
missed. Each persisted tools stage contains only the executions performed in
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

Typed model failures also emit one terminal `answer_outcome` event after the
chat turn is committed. Its top-level `errorType` is the stable chat error code,
its `errorMessage` is the safe control response, and its details identify the
failed Agent stage plus bounded provider-attempt diagnostics. Stage logs retain
the lower-level transport or contract error codes.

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

For failed model turns, `chat_turns.last_error` stores the typed chat error code.
The assistant message retains the same internal `errorCode`, while the public
meeting-chat metadata exposes only `evidenceState=error` and the safe answer.

Migration `0001_initial_schema` is the frozen transcript-only baseline. It
explicitly creates the current identity, meeting, chat, feedback, and
`transcript_rag_*` tables together with their constraints and indexes. It does
not import ORM metadata at migration runtime and contains no retired extraction,
qualification, staging, JSON-RAG tables, or obsolete chat-turn statuses.

## Safety And Privacy

- Every meeting/transcript query is owner-scoped.
- User input is secret-redacted before durable storage.
- Transcript evidence is privacy-filtered before LLM synthesis.
- A final answer cannot cite a chunk outside the authorized meeting.
- Provider prompts and hidden reasoning are not returned in public metadata.
- Meeting deletion removes the active transcript vectors before durable rows.

*Document reflects project state at **Phase 51**.*
