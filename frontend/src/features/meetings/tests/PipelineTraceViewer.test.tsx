import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PipelineTraceViewer } from "../components/PipelineTraceViewer";
import type { MeetingChatMessage } from "../types/meetingTypes";

function tracedMessage(): MeetingChatMessage {
  return {
    id: "assistant-1",
    role: "assistant",
    content: "Câu trả lời",
    retrievedChunkIds: ["chunk-1", "chunk-2"],
    citations: [],
    metadata: {
      pipelineTrace: {
        version: 1,
        contract: "transcript-agent.v1",
        stages: [
          {
            stage: "agent_planning",
            status: "succeeded",
            durationMs: 1250,
            provider: "endpoint",
            model: "internal-model",
            details: {
              action: "retrieve",
              goalCount: 2,
              toolCount: 1,
              execution: { profileId: "internal-profile" },
            },
          },
          {
            stage: "agent_tools",
            status: "succeeded",
            durationMs: 80,
            provider: null,
            model: null,
            details: {
              round: 1,
              executedCallCount: 1,
              evidenceChunkIds: ["chunk-1", "chunk-2"],
              executions: [{ tool: "hybrid_search", status: "succeeded" }],
            },
          },
          {
            stage: "agent_review",
            status: "accept",
            durationMs: 210,
            provider: "endpoint",
            model: "internal-model",
            details: { round: 1, action: "accept" },
          },
        ],
      },
    },
    feedbackRating: null,
    feedbackRevision: 0,
    createdAt: "2026-07-30T00:00:00Z",
  };
}

describe("PipelineTraceViewer", () => {
  it("keeps one Steps badge and presents trace details without raw JSON", () => {
    const onToggle = vi.fn();
    const { rerender } = render(
      <PipelineTraceViewer isOpen={false} message={tracedMessage()} onToggle={onToggle} />,
    );

    const badge = screen.getByRole("button", { name: /Steps \(3\)/ });
    expect(badge).toBeInTheDocument();
    fireEvent.click(badge);
    expect(onToggle).toHaveBeenCalledOnce();

    rerender(<PipelineTraceViewer isOpen message={tracedMessage()} onToggle={onToggle} />);

    expect(screen.getAllByRole("button", { name: /Steps/ })).toHaveLength(1);
    expect(screen.getByText("Lập kế hoạch")).toBeInTheDocument();
    expect(screen.getByText("Tìm bằng chứng · Vòng 1")).toBeInTheDocument();
    expect(screen.getByText("Đánh giá câu trả lời · Vòng 1")).toBeInTheDocument();
    expect(screen.getByText("Agent chọn tìm kiếm transcript cho 2 mục tiêu bằng 1 công cụ.")).toBeInTheDocument();
    expect(screen.getByText("Đã chạy 1 lượt tìm kiếm và thu thập 2 đoạn bằng chứng liên quan.")).toBeInTheDocument();
    expect(screen.getByText("hybrid_search")).toHaveClass("badge", "badge--sm", "badge--info");
    expect(screen.queryByText(/internal-model|internal-profile|evidenceChunkIds/)).not.toBeInTheDocument();
    expect(document.querySelector("pre")).not.toBeInTheDocument();
  });

  it("shows only the original tool names recorded for each retrieval round", () => {
    const message = tracedMessage();
    const trace = message.metadata.pipelineTrace;
    if (!trace) throw new Error("Expected trace fixture.");
    trace.stages = [
      {
        stage: "agent_tools",
        status: "succeeded",
        durationMs: 80,
        provider: null,
        model: null,
        details: {
          round: 1,
          executedCallCount: 1,
          executionScope: "round",
          evidenceChunkIds: ["chunk-1"],
          executions: [{ tool: "speaker_roster", status: "succeeded" }],
        },
      },
      {
        stage: "agent_tools",
        status: "succeeded",
        durationMs: 90,
        provider: null,
        model: null,
        details: {
          round: 2,
          executedCallCount: 1,
          executionScope: "round",
          evidenceChunkIds: ["chunk-1", "chunk-2"],
          executions: [{ tool: "expand_context", status: "succeeded" }],
        },
      },
    ];

    render(<PipelineTraceViewer isOpen message={message} onToggle={vi.fn()} />);

    expect(screen.getByText("Tìm bằng chứng · Vòng 1")).toBeInTheDocument();
    expect(screen.getByText("speaker_roster")).toBeInTheDocument();
    expect(screen.getByText("Tìm bằng chứng · Vòng 2")).toBeInTheDocument();
    expect(screen.getByText("expand_context")).toBeInTheDocument();
    expect(screen.queryByText("Danh sách người nói")).not.toBeInTheDocument();
    expect(screen.queryByText("Mở rộng ngữ cảnh")).not.toBeInTheDocument();
  });

  it("splits cumulative tools from legacy multi-round traces", () => {
    const message = tracedMessage();
    const trace = message.metadata.pipelineTrace;
    if (!trace) throw new Error("Expected trace fixture.");
    trace.stages = [
      {
        stage: "agent_tools",
        status: "succeeded",
        durationMs: 80,
        provider: null,
        model: null,
        details: {
          round: 1,
          executedCallCount: 1,
          executions: [{ tool: "speaker_roster", status: "succeeded" }],
        },
      },
      {
        stage: "agent_tools",
        status: "succeeded",
        durationMs: 90,
        provider: null,
        model: null,
        details: {
          round: 2,
          executedCallCount: 1,
          executions: [
            { tool: "speaker_roster", status: "succeeded" },
            { tool: "expand_context", status: "succeeded" },
          ],
        },
      },
    ];

    render(<PipelineTraceViewer isOpen message={message} onToggle={vi.fn()} />);

    expect(screen.getByText("speaker_roster")).toBeInTheDocument();
    expect(screen.getByText("expand_context")).toBeInTheDocument();
    expect(screen.getAllByText(/_roster|_context/)).toHaveLength(2);
  });
});
