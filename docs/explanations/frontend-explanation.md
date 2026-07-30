# Frontend Explanation

> **Phase 51 authority:** the meeting UI reads transcript entries directly and
> supports only the `transcript-agent.v1` chat trace.

## Structure

```text
frontend/src/
├── routes/
├── features/
│   ├── auth/
│   ├── admin/
│   │   └── components/       <- Includes the admin-only page header
│   └── meetings/
│       ├── api/
│       ├── components/       <- Includes the playback drawer
│       ├── dtos/
│       ├── hooks/
│       ├── screens/
│       ├── states/
│       ├── tests/
│       ├── types/
│       └── utils/            <- Meeting-only IDs, downloads, and formatters
└── shared/
    ├── components/
    ├── hooks/
    ├── layouts/
    ├── styles/
    ├── tests/                <- Global Vitest setup
    ├── types/
    └── utils/
```

The frontend follows feature-based layering. Screens compose feature
components; hooks orchestrate workflows; API modules perform HTTP calls; DTOs
validate and map runtime payloads; types describe UI-safe state. A component or
utility used by only one feature stays in that feature; `shared/` contains only
cross-feature code.

## Meeting Workspace

The workspace supports meeting creation, recording/upload, processing, playback,
chat, citations, feedback, rename, retry, and deletion. It trusts the backend's
`chat_available` field rather than inferring readiness from meeting status.

When a meeting is ready, the status hook loads these owner-scoped resources in
parallel:

- `/api/meetings/{id}/transcript`
- `/api/meetings/{id}/chat`

Playback renders the ordered transcript entries and can seek to citation time
ranges. The former processed-result drawer, parser, state, API call, and display
components are absent.

## Chat

User messages are persisted through the chat API and updated through durable
history plus SSE status. The UI accepts one trace contract:

```text
version: 1
contract: transcript-agent.v1
```

Live SSE and completed history use the same canonical stages: request gating,
Agent planning/tools/synthesis/review, citation validation, output policy, and
persistence. Each assistant response exposes one `Steps` badge. Its expanded
panel presents a localized timeline with the stage name, status, duration, and
a short summary derived from allow-listed trace fields. The tools step also
shows the original public tool identifiers, such as `hybrid_search`,
`speaker_roster`, and `expand_context`, scoped to the retrieval round that
executed them. Raw JSON, provider/model identifiers, chunk IDs, execution
payloads, prompts, and hidden reasoning are not rendered. On SSE reconnect or
page refresh, the bounded progress snapshot rebuilds the same canonical live
timeline before new events continue. Retired live-stage aliases are not
accepted. New traces declare round-scoped executions; the presentation layer
still separates the cumulative execution prefix used by older persisted
multi-round Agent traces so historical Steps remain correct.

Dead synchronous-chat DTOs, unused hooks/helpers, and styles for the retired raw
JSON trace/result UI are absent. Vite, TypeScript, and the React Vite plugin are
development dependencies rather than production runtime dependencies.

## Admin Operational Logs

`/admin/logs/:id` maps backend provenance by executor type. Rule events show a
rule engine and rule name; guardrail, LLM, embedding, ASR, diarization, and
reranker events show their provider and model; deterministic work shows an
implementation/component; vector and cache events show their resource.
Pipeline events no longer relabel model names as versions.

Agent tool events display the public tool names together with available
embedding model, vector store, and reranker model provenance. `Version` is
reserved for real pipeline, prompt-policy, algorithm, or implementation
versions. Expected policy blocks use the warning level and can be filtered
separately from informational events and execution errors.

## Verification

Use:

```bash
npm --prefix frontend test -- --run
npm --prefix frontend run build
npm --prefix frontend exec tsc -- --noEmit --noUnusedLocals --noUnusedParameters
```

*Document reflects project state at **Phase 51**.*
