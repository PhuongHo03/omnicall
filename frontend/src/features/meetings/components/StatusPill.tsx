import type { MeetingStatus } from "../types/meetingTypes";
import { Badge, type BadgeTone } from "../../../shared/components/Badge";

type StatusPillProps = {
  status: MeetingStatus;
};

const statusTone: Record<MeetingStatus, BadgeTone> = {
  DRAFT: "neutral",
  QUEUED: "warning",
  PROCESSING: "warning",
  READY: "success",
  UPLOADED: "info",
  FAILED: "danger"
};

export function StatusPill({ status }: StatusPillProps) {
  return <Badge className="status-pill" tone={statusTone[status]}>{status}</Badge>;
}
