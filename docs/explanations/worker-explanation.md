# Worker Explanation

> **Phase 51 authority:** processing workers build transcript indexes; chat
> workers run Agent Transcript RAG. No extraction-window or vector-repair task
> exists.

## Queues

| Queue | Consumer | Tasks |
|---|---|---|
| `meeting-processing` | `worker` | `omnicall.processing.process_meeting` |
| `processing-maintenance` | `worker` | `omnicall.processing.reconcile_pending_meetings` |
| `chat-processing` | `chat-worker` | `omnicall.chat.generate_answer` |

## Processing Task

The Celery task opens a database session, constructs the lock and transcription
providers, and delegates to `ProcessingPipelineService`. The service owns:

```text
Redis meeting lock + heartbeat
→ meeting/asset reload
→ ASR and diarization
→ TranscriptRAGIndexService.rebuild
→ PostgreSQL commit
→ READY
```

The task uses late acknowledgement and retries on unexpected exceptions or lost
lock ownership. Already-ready meetings are skipped. Missing meetings return
`missing`; missing assets and processing errors become a safe `FAILED` state.

## Chat Task

The HTTP path persists a durable queued turn before broker publication.
`generate_chat_answer` reloads the turn, meeting, and user message, claims a
lease, then runs the Agent. Terminal persistence is lease-fenced and idempotent,
so redelivery cannot create two assistant messages for one user message.

## Reconciliation

Celery Beat periodically queues reconciliation. A Redis global lock prevents
concurrent scans. The reconciler republishes:

- stale `QUEUED` meeting processing; and
- stale queued/started chat turns after returning them to a claimable state.

There is no repair-claim or staged-generation reconciliation path.

## Worker State Boundaries

| Resource | Role |
|---|---|
| PostgreSQL | Durable meeting, transcript, and chat state |
| RabbitMQ | At-least-once delivery |
| Redis | Token-owned locks, leases, and temporary events |
| Milvus | Rebuildable transcript vectors |

*Document reflects project state at **Phase 51**.*
