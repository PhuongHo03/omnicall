import { AlertCircle, Bot, CheckCircle2, FileAudio, TriangleAlert, Workflow } from "lucide-react";
import { Badge, type BadgeTone } from "../../../shared/components/Badge";
import { EmptyState } from "../../../shared/components/EmptyState";

import type { AdminOperationalLog } from "../types/adminTypes";
import { adminLogProvenanceSummary } from "./adminLogProvenance";

type AdminLogStreamProps = {
  logs: AdminOperationalLog[];
  selectedEventId: string | null;
  onSelect: (eventId: string) => void;
  meetingNameOverride?: string;
};

export function AdminLogStream({ logs, selectedEventId, onSelect, meetingNameOverride }: AdminLogStreamProps) {
  if (!logs.length) {
    return <EmptyState message="No matching operational events." />;
  }

  return (
    <div className="admin-log-stream" role="list">
      {logs.map((event) => {
        const fileName = stringValue(event.file.name);
        const question = stringValue(event.chat.questionPreview) ?? stringValue(event.chat.question);
        const isSelected = selectedEventId === event.id;
        const FlowIcon = event.flow === "rag" ? Bot : Workflow;
        const LevelIcon = event.level === "error"
          ? AlertCircle
          : event.level === "warning"
            ? TriangleAlert
            : CheckCircle2;
        const displayName = meetingNameOverride || event.meetingName || event.meetingId || "System";
        return (
          <button
            className={isSelected ? "admin-log-event admin-log-event--selected" : "admin-log-event"}
            key={event.id}
            type="button"
            role="listitem"
            onClick={() => onSelect(event.id)}
          >
            <div className={`admin-log-event__rail admin-log-event__rail--${event.level}`}>
              <LevelIcon size={16} />
              <span />
            </div>
            <div className="admin-log-event__body">
              <div className="admin-log-event__topline">
                <Badge className="admin-log-level" size="sm" tone={logLevelTone(event.level)}>{event.level}</Badge>
                <strong>{formatStage(event.stage)}</strong>
                <span>{event.status}</span>
                <time>{formatTime(event.timestamp)}</time>
              </div>
              <p>{event.message}</p>
              <div className="admin-log-event__identity">
                <span>
                  <FlowIcon size={13} />
                  {displayName}
                </span>
                {fileName ? (
                  <span>
                    <FileAudio size={13} />
                    {fileName}
                  </span>
                ) : null}
              </div>
              {question ? <blockquote>{question}</blockquote> : null}
              <div className="admin-log-event__technical">
                {adminLogProvenanceSummary(event).map(([label, value]) => <span key={label}>{label}: {value}</span>)}
                {event.durationMs !== null ? <span>{formatDuration(event.durationMs)}</span> : null}
                {event.errorType ? <span>Error: {event.errorType}</span> : null}
              </div>
            </div>
          </button>
        );
      })}
    </div>
  );
}

function logLevelTone(level: string): BadgeTone {
  if (level === "error") return "danger";
  if (level === "warning") return "warning";
  return "success";
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

function formatStage(stage: string) {
  return stage
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function formatTime(value: string) {
  return new Date(value).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatDuration(value: number) {
  return value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${value} ms`;
}
