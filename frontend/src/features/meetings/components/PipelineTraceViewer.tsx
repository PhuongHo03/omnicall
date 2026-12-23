import { useEffect, useRef } from "react";

import { Badge } from "../../../shared/components/Badge";
import type {
  JsonValue,
  MeetingChatMessage,
  PipelineTraceStage,
} from "../types/meetingTypes";

export function PipelineTraceViewer({ isOpen, message, onToggle }: {
  isOpen: boolean;
  message: MeetingChatMessage;
  onToggle: () => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const trace = message.metadata.pipelineTrace;

  useEffect(() => {
    if (isOpen && containerRef.current) {
      const bubble = containerRef.current.closest(".chat-message");
      bubble?.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  }, [isOpen]);

  if (!trace) return null;
  const displayStages = normalizeRoundToolExecutions(trace.stages);
  return (
    <div className="flow" ref={containerRef}>
      <button aria-expanded={isOpen} className="sources__badge" type="button" onClick={onToggle}>
        <span>Steps{` (${displayStages.length})`}</span>
        <span className={"sources__chevron" + (isOpen ? " sources__chevron--open" : "")}>&#9662;</span>
      </button>
      {isOpen ? (
        <div className="flow__panel flow__trace" lang="vi">
          <ol className="flow__summary flow__trace-list">
            {displayStages.map((stage, index) => {
              const presentation = presentStage(stage);
              return (
                <li className="flow__row" key={`${stage.stage}-${index}`}>
                  <span
                    aria-hidden="true"
                    className={`flow__marker flow__marker--${presentation.tone}`}
                  />
                  <div className="flow__content">
                    <div className="flow__trace-heading">
                      <strong className="flow__title">{presentation.title}</strong>
                      <span>{presentation.status}{presentation.duration ? ` · ${presentation.duration}` : ""}</span>
                    </div>
                    <p className="flow__trace-description">{presentation.description}</p>
                    {presentation.tools.length > 0 ? (
                      <div className="flow__tools" role="group" aria-label="Các công cụ đã dùng">
                        {presentation.tools.map((tool) => (
                          <Badge key={tool} size="sm" tone="info">{tool}</Badge>
                        ))}
                      </div>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
      ) : null}
    </div>
  );
}

type StagePresentation = {
  title: string;
  status: string;
  duration: string | null;
  description: string;
  tools: string[];
  tone: "active" | "error" | "neutral" | "retry" | "success";
};

const STAGE_TITLES: Record<PipelineTraceStage["stage"], string> = {
  request_gate: "Kiểm tra yêu cầu",
  retrieval: "Tìm bằng chứng",
  agent_planning: "Lập kế hoạch",
  agent_tools: "Tìm bằng chứng",
  agent_synthesis: "Soạn câu trả lời",
  agent_review: "Đánh giá câu trả lời",
  citation_validation: "Kiểm tra trích dẫn",
  output_policy: "Kiểm tra an toàn",
  persistence: "Lưu kết quả",
};

const LIVE_STAGE_DESCRIPTIONS: Partial<Record<PipelineTraceStage["stage"], string>> = {
  request_gate: "Đang kiểm tra yêu cầu trước khi xử lý.",
  retrieval: "Đang tìm các đoạn transcript liên quan.",
  output_policy: "Đang kiểm tra nội dung trước khi trả lời.",
  persistence: "Đang lưu câu trả lời và thông tin trích dẫn.",
};

function presentStage(stage: PipelineTraceStage): StagePresentation {
  const details = detailRecord(stage.details);
  const round = detailNumber(details, "round");
  const title = `${STAGE_TITLES[stage.stage]}${round ? ` · Vòng ${round}` : ""}`;
  const status = presentStatus(stage.status);
  return {
    title,
    status: status.status,
    duration: stage.status === "in_progress" ? null : formatDuration(stage.durationMs),
    description: describeStage(stage.stage, stage.status, details),
    tools: stage.stage === "agent_tools" ? presentTools(details) : [],
    tone: status.tone,
  };
}

function describeStage(
  stage: PipelineTraceStage["stage"],
  status: string,
  details: Record<string, JsonValue>,
): string {
  if (status === "in_progress") {
    return LIVE_STAGE_DESCRIPTIONS[stage] ?? "Agent đang thực hiện bước này.";
  }

  if (stage === "request_gate") {
    const language = languageName(detailString(details, "fallbackLanguage"));
    return language
      ? `Yêu cầu hợp lệ. Ngôn ngữ phản hồi được nhận diện là ${language}.`
      : "Yêu cầu đã được kiểm tra trước khi xử lý.";
  }
  if (stage === "agent_planning") {
    const action = detailString(details, "action");
    const goals = detailNumber(details, "goalCount");
    const tools = detailNumber(details, "toolCount");
    if (action === "respond") return "Agent xác định có thể trả lời trực tiếp mà không cần tìm transcript.";
    return `Agent chọn tìm kiếm transcript${goals ? ` cho ${goals} mục tiêu` : ""}${tools ? ` bằng ${tools} công cụ` : ""}.`;
  }
  if (stage === "agent_tools") {
    const calls = detailNumber(details, "executedCallCount") ?? detailNumber(details, "toolCallCount") ?? 0;
    const evidence = detailNumber(details, "evidenceCount") ?? detailArrayLength(details, "evidenceChunkIds");
    return `Đã chạy ${calls} lượt tìm kiếm và thu thập ${evidence} đoạn bằng chứng liên quan.`;
  }
  if (stage === "agent_synthesis") {
    const sentences = detailNumber(details, "sentenceCount");
    const citations = detailNumber(details, "citationCount");
    if (status === "failed") return "Không thể tạo câu trả lời đã được kiểm chứng từ bằng chứng hiện có.";
    return `Đã soạn${sentences != null ? ` ${sentences} câu` : " câu trả lời"}${citations != null ? ` với ${citations} trích dẫn` : ""}.`;
  }
  if (stage === "agent_review") {
    const action = detailString(details, "action") ?? status;
    const missing = detailArrayLength(details, "missingEvidence");
    if (action === "accept") return "Câu trả lời đáp ứng yêu cầu về độ liên quan và bằng chứng.";
    if (action === "retrieve") return `Cần tìm thêm bằng chứng${missing ? ` cho ${missing} nội dung còn thiếu` : ""}.`;
    if (action === "rewrite") return "Câu trả lời cần được viết lại trước khi sử dụng.";
    if (action === "stop_insufficient") return "Transcript chưa có đủ bằng chứng để hoàn thiện câu trả lời.";
    return "Agent đã hoàn tất việc đánh giá câu trả lời.";
  }
  if (stage === "citation_validation") {
    const citations = detailNumber(details, "citationCount") ?? 0;
    const validated = detailBoolean(details, "validatedAgainstTranscriptSegments");
    if (status === "skipped") return "Không cần trích dẫn cho câu trả lời trực tiếp này.";
    return validated
      ? `${citations} trích dẫn đã được đối chiếu với transcript.`
      : "Không có trích dẫn transcript hợp lệ để đối chiếu.";
  }
  if (stage === "output_policy") {
    return status === "succeeded"
      ? "Nội dung đã vượt qua bước kiểm tra an toàn."
      : "Nội dung không vượt qua bước kiểm tra an toàn.";
  }
  if (stage === "persistence") return "Câu trả lời và thông tin trích dẫn đã được lưu.";
  if (stage === "retrieval") return "Đã hoàn tất việc tìm các đoạn transcript liên quan.";
  return "Agent đã hoàn tất bước xử lý này.";
}

function presentStatus(status: string): Pick<StagePresentation, "status" | "tone"> {
  const normalized = status.toLowerCase();
  if (normalized === "in_progress") return { status: "Đang thực hiện", tone: "active" };
  if (normalized === "succeeded" || normalized === "accept") return { status: "Hoàn tất", tone: "success" };
  if (normalized === "failed" || normalized === "blocked") return { status: "Không thành công", tone: "error" };
  if (normalized === "rewrite" || normalized === "insufficient") return { status: "Cần bổ sung", tone: "retry" };
  if (normalized === "skipped") return { status: "Không cần thực hiện", tone: "neutral" };
  return { status: "Đã xử lý", tone: "neutral" };
}

function formatDuration(durationMs: number): string {
  if (durationMs < 1000) return `${Math.round(durationMs)} ms`;
  return `${(durationMs / 1000).toLocaleString("vi-VN", { maximumFractionDigits: 1 })} giây`;
}

function detailRecord(value: JsonValue): Record<string, JsonValue> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value : {};
}

function detailString(details: Record<string, JsonValue>, key: string): string | null {
  return typeof details[key] === "string" ? details[key] : null;
}

function detailNumber(details: Record<string, JsonValue>, key: string): number | null {
  return typeof details[key] === "number" ? details[key] : null;
}

function detailBoolean(details: Record<string, JsonValue>, key: string): boolean | null {
  return typeof details[key] === "boolean" ? details[key] : null;
}

function detailArrayLength(details: Record<string, JsonValue>, key: string): number {
  return Array.isArray(details[key]) ? details[key].length : 0;
}

function languageName(language: string | null): string | null {
  if (language === "vi") return "tiếng Việt";
  if (language === "en") return "tiếng Anh";
  return language;
}

function presentTools(details: Record<string, JsonValue>): string[] {
  const tools = new Set<string>();
  const liveTools = details.tools;
  if (Array.isArray(liveTools)) {
    liveTools.forEach((tool) => {
      if (typeof tool === "string") tools.add(tool);
    });
  }
  const executions = details.executions;
  if (Array.isArray(executions)) {
    executions.forEach((execution) => {
      const record = detailRecord(execution);
      const tool = detailString(record, "tool");
      if (tool) tools.add(tool);
    });
  }
  return [...tools];
}

function normalizeRoundToolExecutions(
  stages: PipelineTraceStage[],
): PipelineTraceStage[] {
  let priorLegacyExecutionCount = 0;
  return stages.map((stage) => {
    if (stage.stage !== "agent_tools") return stage;
    const details = detailRecord(stage.details);
    const executions = details.executions;
    if (!Array.isArray(executions)) return stage;
    if (details.executionScope === "round") return stage;

    const roundExecutions = executions.slice(priorLegacyExecutionCount);
    priorLegacyExecutionCount = executions.length;
    return {
      ...stage,
      details: {
        ...details,
        executions: roundExecutions,
      },
    };
  });
}
