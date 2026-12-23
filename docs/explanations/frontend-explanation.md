# Frontend Explanation

> **Phase 51 data-flow authority:** the meeting UI reads transcript entries
> directly and supports only the `transcript-agent.v1` chat trace. Phase 52
> consolidates the visual design system without changing those workflows.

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
    ├── components/           <- Shared buttons, badges, dialogs, empty states, and toasts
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

## Visual Design System

`frontend/src/shared/styles/tokens.css` is the visual contract for both light
and dark themes. It declares typography, semantic font weights, spacing,
control heights, motion durations, radii, shadows, focus rings, overlays, and
semantic foreground/background color pairs. Feature CSS consumes declared
custom properties without color fallbacks or local color literals.

Shared presentational components own their base styles in
`frontend/src/shared/styles/components.css`. `IconButton` and
`IconOnlyButton` expose deliberate size variants; `Badge` exposes neutral,
info, primary, success, warning, and danger tones. Features retain ownership of
domain mapping, for example meeting statuses, chat evidence states, admin
metric states, and target health values map to shared badge tones inside their
respective feature components.

Dark mode is token-driven. Component-level dark selectors are used only when
the design materially differs, such as the authentication background gradient.
Dynamic progress/playback widths remain inline because they represent runtime
state rather than static presentation.

`npm run check:styles` scans all frontend CSS and rejects undefined custom
properties, custom-property fallbacks, color literals outside `tokens.css`,
`transition: all`, and numeric font weights outside the token contract. The
production build runs this check before TypeScript and Vite.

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

The chat request response accepts only `processing`. Terminal SSE events are
`done`, `blocked`, or `error`, and evidence badges accept `grounded`, `partial`,
`not_enough_evidence`, `direct`, `blocked`, or `error`. Retired ambiguous-input
status/event aliases are not part of the frontend DTO or orchestration layers.
Model availability and response-contract failures therefore render as the
normal `error` evidence badge; their internal error codes are not exposed by
the meeting-chat DTO.

Live SSE retains canonical stage identifiers, while the pending assistant
bubble uses seven stable messages for queued, request gate, planning, tools,
synthesis, review, and persistence. Citation validation and output policy keep
their distinct Steps entries but reuse the review message, avoiding rapid text
flicker. Skipped validation and policy work that did not run are not presented
as live progress. Unknown active stages fall back to `Đang xử lý...`.

Each assistant response exposes one `Steps` badge. Its expanded panel presents
a localized timeline with the stage name, status, duration, and a short summary
derived from allow-listed trace fields. The tools step also shows the original
public tool identifiers, such as `hybrid_search`, `speaker_roster`, and
`expand_context`, scoped to the retrieval round that executed them. Raw JSON,
provider/model identifiers, chunk IDs, execution payloads, prompts, and hidden
reasoning are not rendered. On SSE reconnect or page refresh, the bounded
progress snapshot rebuilds the canonical live timeline before new events
continue. Retired live-stage aliases are not accepted. New traces declare
round-scoped executions; the presentation layer still separates the cumulative
execution prefix used by older persisted multi-round Agent traces so historical
Steps remain correct.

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

Failed model turns add an `Answer Outcome` operational event. The stream shows
its stable model error code from `errorType`; the details panel shows the safe
`errorMessage` and retains the failed stage and bounded attempt diagnostics in
event metadata.

## Accessibility

The UI targets WCAG 2.2 AA:

- `shared/hooks/useDialogFocus.ts` moves focus into `Drawer` and
  `ConfirmDialog`, keeps Tab inside, closes on Escape, and returns focus to the
  control that opened them.
- `AppShell` starts with a "Skip to content" link that targets `#main-content`.
- On the collapsed sidebar, activating the logo expands it, because the expand
  button only shows on hover.
- The waveform is a mouse shortcut hidden from assistive technology. The Seek
  slider in the player is the keyboard control.
- Vietnamese messages set `lang="vi"`, because the page language is English.
- Animations stop when the system asks for reduced motion.

## Verification

Use:

```bash
npm --prefix frontend test -- --run
npm --prefix frontend run check:styles
npm --prefix frontend run build
npm --prefix frontend exec tsc -- --noEmit --noUnusedLocals --noUnusedParameters
```

*Document reflects project state at **Phase 52**.*
