import { describe, expect, it } from "vitest";

import { buildChatPayload, parseMeeting } from "../dtos/meetingDtos";


describe("meeting chat capability DTO", () => {
  it("uses backend auto-language instead of browser locale", () => {
    expect(buildChatPayload(" Xin chào ")).toEqual({
      question: "Xin chào",
    });
  });

  it("maps transcript chat readiness independently from failed JSON status", () => {
    const meeting = parseMeeting({
      id: "meeting-1",
      title: "Transcript-only meeting",
      status: "FAILED",
      failure_reason: "Meeting processing failed. Please retry later.",
      failure_code: "PROCESSING_FAILED",
      chat_available: true,
      chat_source: "transcript_rag",
      transcript_rag_status: "ready",
      pending_chat_status: null,
      created_at: "2026-07-29T08:20:13Z",
      updated_at: "2026-07-29T08:36:07Z",
      latest_asset: null,
      retry_allowed: true,
    });

    expect(meeting).toMatchObject({
      status: "FAILED",
      chatAvailable: true,
      chatSource: "transcript_rag",
      transcriptRagStatus: "ready",
    });
  });

  it("defaults missing capability fields to unavailable", () => {
    const meeting = parseMeeting({
      id: "meeting-2",
      title: "Legacy payload",
      status: "DRAFT",
      failure_reason: null,
      failure_code: null,
      pending_chat_status: null,
      created_at: "2026-07-29T08:20:13Z",
      updated_at: "2026-07-29T08:20:13Z",
      latest_asset: null,
      retry_allowed: false,
    });

    expect(meeting.chatAvailable).toBe(false);
    expect(meeting.chatSource).toBeNull();
    expect(meeting.transcriptRagStatus).toBeNull();
  });
});
