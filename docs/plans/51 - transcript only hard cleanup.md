# Phase 51 - Transcript-only hard cleanup

## Status: Done

## Objectives

1. Make transcript indexing the sole processing success condition.
2. Make Agent Transcript RAG the sole chat pipeline.
3. Remove the retired extraction/retrieval runtime from backend, frontend,
   configuration, database, Milvus, tests, and current documentation.
4. Preserve safe upgrade history and verify the rebuilt stack.

## Tasks

### Backend and worker

- [x] Remove extraction providers, stages, reducers, catalogs, qualification,
  compatibility retrieval, and repair tasks.
- [x] Make `ProcessingPipelineService` run transcription and transcript indexing
  only.
- [x] Remove chat fallback and derive availability only from transcript index
  readiness.
- [x] Add owner-scoped transcript API for playback.
- [x] Keep output policy outside any RAG compatibility package.
- [x] Type Agent operational provenance so providers, models, rules,
  implementations, resources, and versions retain distinct meanings.

### Persistence and infrastructure

- [x] Squash migration history into the frozen transcript-only
  `0001_initial_schema` baseline.
- [x] Remove six retired PostgreSQL tables.
- [x] Promote searchable transcript meetings to `READY`.
- [x] Remove the retired Milvus collection.
- [x] Remove obsolete environment and Compose settings.
- [x] Remove the no-op production Compose overlay, obsolete port/queue keys,
  and environment-specific endpoint values from `.env.example`.
- [x] Align chat lease and guardrail defaults across Settings, Compose, and the
  environment template; require the external LLM endpoint and model in Compose.
- [x] Restrict the local secret-bearing `.env` file to owner-only access.
- [x] Remove the local generative LLM, its provider adapter, model-routing
  fallback, configuration, provenance fields, tests, and managed model.
- [x] Remove the unused custom JSON provider contract and compatibility switch;
  accept an origin-only LLM base URL and select the implemented
  `/v1/chat/completions` or `/v1/responses` contract through
  `LLM_ENDPOINT_PATH`.
- [x] Keep Ollama only for `nomic-embed-text` and `llama-guard3:1b`.
- [x] Persist endpoint failures as `model_unavailable` and invalid endpoint
  responses as `model_response_invalid`, never as missing evidence.
- [x] Classify received-but-unusable endpoint content as `contract_error` so
  invalid JSON/content is not mislabeled as endpoint unavailability.
- [x] Align both endpoint adapters on native JSON Schema semantics: use
  `response_format` for Chat Completions and `text.format` for Responses, with
  bounded JSON-object compatibility handling instead of a synthetic tool call.
- [x] Route provider-level JSON/content contract failures through the bounded
  repair loop and align the NIM Responses output, timeout, and repair budgets
  across Settings, Compose, and environment files.
- [x] Remove all provider/model-specific reasoning-control configuration and
  always let the configured model/server use its own default reasoning mode.
- [x] Move those model failure codes out of evidence semantics: persist
  `evidenceState=error`, store the typed code in `chat_turns.last_error` and
  internal message metadata, and emit a terminal Admin `answer_outcome` event.
- [x] Remove the obsolete ambiguous-input terminal status from the frozen
  schema, durable chat lifecycle, guardrail compatibility metadata, and
  repository filtering.
- [x] Align live chat progress with executed work: group review/citation/policy
  under one bubble message, suppress skipped validation and fabricated policy
  events, and publish persistence before a lease-revalidated terminal write.
- [x] Remove local model-qualification reports, cutover/database backups,
  generated caches, build output, and empty legacy package directories from the
  source tree.
- [x] Ignore root-level `/artifacts/` and `/backups/` so environment-specific
  diagnostics and rollback data cannot be recommitted accidentally.

### Frontend

- [x] Remove processed-result API, state, parser, drawer, components, and types.
- [x] Load playback transcript from the transcript API.
- [x] Support only `transcript-agent.v1` traces.
- [x] Render typed admin-log provenance, retrieval tool components, and a
  separate warning level for expected policy blocks.
- [x] Render terminal model failure codes and safe messages through the existing
  Admin Log `errorType`/`errorMessage` contract while retaining attempt details.
- [x] Remove orphan hooks, synchronous-chat DTOs, unused helpers, retired
  live-stage aliases, and raw JSON/result trace CSS.
- [x] Move meeting-only and admin-only components/utilities out of `shared/`,
  and move global Vitest setup into `shared/tests`.
- [x] Remove the unused `@testing-library/user-event` package and classify
  Vite/TypeScript build tooling as development dependencies.
- [x] Remove the obsolete ambiguous-input response, evidence metadata, SSE
  aliases, watcher branches, and badge mapping.

### Verification

- [x] Backend discovery: 120 tests passed after backend dead-code cleanup.
- [x] Chat Completions provider cleanup: 127 backend tests passed against the
  current workspace source.
- [x] Chat Completions/Responses endpoint selection: 132 backend tests and 56
  frontend tests passed.
- [x] Endpoint error-classification regression: 135 backend tests passed;
  unusable response content maps to `model_response_invalid`, while transport
  failures remain `model_unavailable`.
- [x] Unified structured-output handling: 138 backend tests passed; live NIM
  Agent Planning succeeded through both `/v1/chat/completions` and
  `/v1/responses`. NIM ignored Responses `text.format`, and the bounded
  validated text-recovery path recovered its final JSON object.
- [x] Full Responses replay for meeting
  `0e6c3538-3efa-4c4e-b08f-cd4d40300cab` completed as grounded with Planning,
  Synthesis, Review, and citation validation successful; the replay transaction
  was rolled back without creating a chat turn.
- [x] Repeated live verification showed that success is not stable on the
  current NIM Responses implementation: a real turn and a subsequent hardened
  replay exhausted all three Synthesis contract attempts with
  `sentences_required` and `llm_content_invalid_json`. Treat this server's
  `/v1/responses` structured-output capability as unqualified.
- [x] Post-repair backend discovery: 138 tests passed with runtime
  `LLM_ENDPOINT_PATH=/v1/responses`.
- [x] Reasoning-control cleanup: legacy reasoning variables are rejected and
  neither endpoint receives provider-specific thinking parameters.
- [x] Environment parity, unused-key scan, Settings defaults, and the sole
  Compose definition validated after configuration cleanup.
- [x] Frontend: 52 tests passed.
- [x] Frontend production build passed.
- [x] Frontend TypeScript unused-local/parameter check passed.
- [x] Frontend import-graph audit reported zero unreachable production files.
- [x] Backend/worker/chat-worker/frontend images built.
- [x] Migration head verified as `0001_initial_schema`.
- [x] Backend (`125` tests) and frontend (`56` tests, strict TypeScript check,
  production build) chat contracts verified after obsolete terminal-status
  removal.
- [x] Model error classification verified across pipeline adapters, durable
  lifecycle, Admin Logs, meeting history parsing, and frontend rendering.
- [x] Live progress ordering verified for grouped validation, direct citation
  skipping, control responses, persistence-before-write, and terminal-after-
  commit behavior.
- [x] Empty-database upgrade, metadata comparison, and downgrade verified.
- [x] Retired PostgreSQL tables verified absent.
- [x] Active Milvus collections verified as only `meeting_transcript_chunks`.
- [x] Ollama inventory verified as only `nomic-embed-text` and
  `llama-guard3:1b`.
- [x] Recreated application containers verified healthy.
- [x] Post-cleanup audit verified no artifact/backup directories, Python
  bytecode caches, pytest cache, frontend build output, or empty legacy
  packages remain.

## Verification Plan

### Automated Tests

- [x] `python -m unittest discover -s backend/tests -p 'test_*.py'`
- [x] `npm --prefix frontend test -- --run`
- [x] `npm --prefix frontend run build`

### Acceptance Criteria

- [x] No runtime import can construct the retired pipeline.
- [x] A meeting becomes ready after a searchable transcript index is committed.
- [x] Chat cannot fall back outside Agent Transcript RAG.
- [x] Current source, UI, configuration, and active storage contain no retired
  pipeline implementation.

---

## Completion Report

> **Completed at:** 2026-07-30
> **Verified by:** unit/UI tests, image builds, Alembic migration, database and
> Milvus inspection, and container health checks

### What was implemented

The codebase now has one transcript processing path and one Agent chat path.
Structured JSON remains only as a validated LLM transport format. The obsolete
migration chain was replaced by one explicit, frozen transcript-only baseline.
The existing database was backed up, schema-checked, and stamped to the baseline
without executing a downgrade.

The Agent now has one generative provider profile: `endpoint-primary`. Ollama
remains a local runtime only for embedding and guardrail models. Provider
outages terminate with an explicit model error instead of triggering retrieval
or being mislabeled as insufficient transcript evidence.

The endpoint profile now accepts an origin-only `LLM_ENDPOINT_BASE_URL` and
uses `LLM_ENDPOINT_PATH` to select `/v1/chat/completions` or `/v1/responses`.
Blank values default to Chat Completions and unsupported paths fail startup
validation. The unused custom `/generate-json` adapter and
`LLM_ENDPOINT_COMPATIBILITY` configuration remain removed. Runtime provenance
uses `openai-chat-completions` or `openai-responses` according to the selected
request/response contract.

Environment-specific qualification reports and rollback snapshots were removed
from the working tree. Generated artifacts and backups are now ignored as whole
root-level directories; operational backups must be stored outside source
control.

The frontend now has no unreachable production modules. Feature-only drawers,
headers, ID/download utilities, and global test setup live under their owning
feature or shared test layer. Legacy raw-trace CSS and dead synchronous-chat
contracts were removed while historical multi-round tool display compatibility
was retained.

The durable chat lifecycle now has one active path (`queued` → `started`) and
three terminal outcomes (`completed`, `blocked`, or `error`). The request and
SSE frontend contracts mirror those outcomes without retaining the retired
ambiguous-input branch.

Model endpoint and response-contract failures now share the public
`evidenceState=error` contract. Their stable typed error code remains durable
and is visible in Admin Logs, while provider-attempt diagnostics remain nested
operational detail rather than evidence state.

### Related docs updated

- [x] `README.md`
- [x] `docs/explanations/backend-explanation.md`
- [x] `docs/explanations/frontend-explanation.md`
- [x] `docs/explanations/worker-explanation.md`
- [x] `docs/explanations/infrastructure-explanation.md`
- [x] `docs/plans/0 - project overview.md`
