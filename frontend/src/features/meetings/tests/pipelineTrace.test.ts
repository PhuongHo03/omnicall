import { describe, expect, it } from "vitest";

import { parseMeetingChatHistory } from "../dtos/meetingDtos";
import {
  appendLivePipelineStage,
  replayLivePipelineStages,
} from "../states/chatState";

describe("Transcript Agent pipeline trace", () => {
  it("parses Transcript Agent stages and answer quality", () => {
    const history = parseMeetingChatHistory({
      meeting_id: "meeting-1",
      title: "Meeting",
      messages: [{
        id: "message-agent", role: "assistant", content: "Câu trả lời",
        retrieved_chunk_ids: [], citations: [], feedback_rating: null,
        feedback_revision: null, created_at: "2026-07-30T00:00:00Z",
        metadata: {
          evidenceState: "grounded",
          answerOriginKind: "llm_synthesis",
          answerQuality: "accepted",
          pipelineTrace: {
            version: 1,
            contract: "transcript-agent.v1",
            stages: [
              {
                stage: "agent_planning",
                status: "succeeded",
                durationMs: 10,
                provider: "endpoint",
                model: "qwen",
                details: { responseLanguage: "vi" },
              },
              {
                stage: "agent_review",
                status: "accept",
                durationMs: 5,
                provider: "endpoint",
                model: "qwen",
                details: { action: "accept" },
              },
            ],
          },
        },
      }],
    });

    expect(history.messages[0].metadata.answerQuality).toBe("accepted");
    expect(history.messages[0].metadata.pipelineTrace?.contract).toBe("transcript-agent.v1");
    expect(history.messages[0].metadata.pipelineTrace?.stages[1].stage).toBe("agent_review");
  });

  it("keeps the public error evidence state while ignoring internal error codes", () => {
    const history = parseMeetingChatHistory({
      meeting_id: "meeting-1",
      title: "Meeting",
      messages: [{
        id: "message-error",
        role: "assistant",
        content: "The language model service is currently unavailable.",
        retrieved_chunk_ids: [],
        citations: [],
        feedback_rating: null,
        feedback_revision: null,
        created_at: "2026-07-30T00:00:00Z",
        metadata: {
          evidenceState: "error",
          errorCode: "model_unavailable",
          answerOriginKind: "control",
          answerQuality: "insufficient",
        },
      }],
    });

    expect(history.messages[0].metadata.evidenceState).toBe("error");
    expect(history.messages[0].metadata).not.toHaveProperty("errorCode");
  });

  it("builds an in-progress trace from live SSE stages and ignores queued", () => {
    const requestGate = appendLivePipelineStage(undefined, "request_gate");
    const planning = appendLivePipelineStage(requestGate, "agent_planning");
    const retrieval = appendLivePipelineStage(planning, "agent_tools", {
      round: 1,
      tools: ["hybrid_search"],
    });
    const retrievalUpdate = appendLivePipelineStage(retrieval, "agent_tools", {
      round: 1,
      tools: ["hybrid_search"],
      executedCallCount: 1,
    });
    const ignored = appendLivePipelineStage(retrievalUpdate, "queued");

    expect(retrievalUpdate?.stages).toMatchObject([
      { stage: "request_gate", status: "succeeded" },
      { stage: "agent_planning", status: "succeeded" },
      {
        stage: "agent_tools",
        status: "in_progress",
        details: {
          round: 1,
          tools: ["hybrid_search"],
          executedCallCount: 1,
          live: true,
        },
      },
    ]);
    expect(ignored).toEqual(retrievalUpdate);
  });

  it("rebuilds the complete live timeline from a reconnect snapshot", () => {
    const trace = replayLivePipelineStages([
      { stage: "request_gate", message: "Kiểm tra" },
      { stage: "agent_planning", message: "Lập kế hoạch" },
      {
        stage: "agent_tools",
        message: "Tìm bằng chứng",
        details: { round: 1, tools: ["hybrid_search"] },
      },
    ]);

    expect(trace?.stages).toMatchObject([
      { stage: "request_gate", status: "succeeded" },
      { stage: "agent_planning", status: "succeeded" },
      {
        stage: "agent_tools",
        status: "in_progress",
        details: { round: 1, tools: ["hybrid_search"], live: true },
      },
    ]);
  });
});
