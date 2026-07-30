import { parseMeetingChatMessage } from "./meetingDtos";
import type { ChatStreamEvent } from "../types/meetingTypes";

export function parseChatStreamEvent(value: unknown): ChatStreamEvent | null {
  if (!isRecord(value) || typeof value.type !== "string") return null;
  if (value.type === "status") {
    if (typeof value.turnId !== "string" || typeof value.stage !== "string" || typeof value.message !== "string") return null;
    if (value.details !== undefined && !isJsonValue(value.details)) return null;
    const progress = parseProgress(value.progress);
    if (progress === null) return null;
    return {
      type: "status",
      turnId: value.turnId,
      stage: value.stage,
      message: value.message,
      ...(value.details !== undefined ? { details: value.details } : {}),
      ...(progress.length > 0 ? { progress } : {}),
    };
  }
  if (value.type === "token") return typeof value.token === "string" ? { type: "token", token: value.token } : null;
  if (value.type === "done") {
    return typeof value.turnId === "string" && typeof value.answer === "string"
      ? withAssistantMessage({ type: "done", turnId: value.turnId, answer: value.answer }, value.assistantMessage)
      : null;
  }
  if (value.type === "clarification" || value.type === "clarification_needed" || value.type === "blocked") {
    return typeof value.turnId === "string" && typeof value.message === "string"
      ? withAssistantMessage({ type: value.type, turnId: value.turnId, message: value.message }, value.assistantMessage)
      : null;
  }
  if (value.type === "error") return typeof value.turnId === "string" && typeof value.message === "string" ? { type: "error", turnId: value.turnId, message: value.message } : null;
  if (value.type === "connected") return typeof value.status === "string" ? { type: "connected", status: value.status } : null;
  return null;
}

function withAssistantMessage<T extends ChatStreamEvent>(event: T, value: unknown): T {
  if (value === undefined) return event;
  try {
    return { ...event, assistantMessage: parseMeetingChatMessage(value) } as T;
  } catch {
    return event;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isJsonValue(value: unknown): value is import("../types/meetingTypes").JsonValue {
  if (value === null || typeof value === "string" || typeof value === "boolean") return true;
  if (typeof value === "number") return Number.isFinite(value);
  if (Array.isArray(value)) return value.every(isJsonValue);
  return isRecord(value) && Object.values(value).every(isJsonValue);
}

function parseProgress(
  value: unknown,
): import("../types/meetingTypes").ChatProgressStep[] | null {
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.length > 16) return null;
  const progress: import("../types/meetingTypes").ChatProgressStep[] = [];
  for (const item of value) {
    if (
      !isRecord(item)
      || typeof item.stage !== "string"
      || typeof item.message !== "string"
      || (item.details !== undefined && !isJsonValue(item.details))
    ) {
      return null;
    }
    progress.push({
      stage: item.stage,
      message: item.message,
      ...(item.details !== undefined ? { details: item.details } : {}),
    });
  }
  return progress;
}
