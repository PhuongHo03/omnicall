import { describe, expect, it } from "vitest";

import { adminLogProvenanceRows } from "../components/adminLogProvenance";
import type { AdminOperationalLog } from "../types/adminTypes";

function event(overrides: Partial<AdminOperationalLog>): AdminOperationalLog {
  return {
    id: "1-0",
    timestamp: "2026-07-21T00:00:00Z",
    level: "info",
    flow: "processing",
    stage: "vector_upsert",
    status: "succeeded",
    message: "done",
    workspaceId: null,
    meetingId: null,
    meetingName: null,
    file: {},
    chat: {},
    provider: null,
    model: null,
    executorType: null,
    resource: null,
    operation: null,
    version: null,
    configuredProvider: null,
    configuredModel: null,
    effectiveProvider: null,
    effectiveModel: null,
    originProvider: null,
    originModel: null,
    durationMs: null,
    details: {},
    errorType: null,
    errorMessage: null,
    ...overrides
  };
}

describe("adminLogProvenanceRows", () => {
  it("labels a Milvus collection as a collection instead of a model", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "vector_store",
      effectiveProvider: "milvus-rest",
      resource: "meeting_transcript_chunks"
    }));
    expect(rows).toContainEqual(["Vector Store", "milvus-rest"]);
    expect(rows).toContainEqual(["Collection", "meeting_transcript_chunks"]);
    expect(rows.some(([label]) => label === "Model")).toBe(false);
  });

  it("shows the answer producer first when a cached answer is served", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "cache",
      effectiveProvider: "redis",
      resource: "exact-answer-cache",
      originProvider: "openai-chat-completions",
      originModel: "Qwen/Qwen3.6-35B-A3B",
      details: { served: true }
    }));
    expect(rows).toContainEqual(["Answer Provider", "openai-chat-completions"]);
    expect(rows).toContainEqual(["Answer Model", "Qwen/Qwen3.6-35B-A3B"]);
    expect(rows).toContainEqual(["Cache Store", "redis"]);
    expect(rows.some(([label]) => label.startsWith("Configured"))).toBe(false);
  });

  it("does not present configured defaults as runtime provenance", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "pipeline",
      stage: "agent",
      status: "started",
      configuredProvider: "openai-chat-completions",
      configuredModel: "google/gemma-4-E4B-it",
      operation: "answer_generation"
    }));
    expect(rows).toEqual([
      ["Executor", "Pipeline"],
      ["Operation", "answer_generation"]
    ]);
  });

  it("shows only the effective LLM on a completed provider step", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "llm",
      effectiveProvider: "openai-chat-completions",
      effectiveModel: "Qwen/Qwen3.6-35B-A3B",
      configuredProvider: "openai-chat-completions",
      configuredModel: "Qwen/Qwen3.6-35B-A3B"
    }));
    expect(rows).toContainEqual(["LLM Provider", "openai-chat-completions"]);
    expect(rows).toContainEqual(["LLM Model", "Qwen/Qwen3.6-35B-A3B"]);
    expect(rows.some(([label]) => label.startsWith("Configured"))).toBe(false);
  });

  it("labels deterministic local logic as an implementation without a model", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "local",
      effectiveProvider: "local-direct-intent",
      resource: "closed-direct-intent-router"
    }));
    expect(rows).toContainEqual(["Implementation", "local-direct-intent"]);
    expect(rows).toContainEqual(["Component", "closed-direct-intent-router"]);
    expect(rows.some(([label]) => label === "Provider" || label === "Model")).toBe(false);
  });

  it("shows a rule identifier as a rule instead of a version", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "rule",
      effectiveProvider: "rule-based",
      resource: "injection-pattern",
      version: "v6-typed-contact-verification-mode"
    }));

    expect(rows).toContainEqual(["Rule Engine", "rule-based"]);
    expect(rows).toContainEqual(["Rule", "injection-pattern"]);
    expect(rows).toContainEqual(["Version", "v6-typed-contact-verification-mode"]);
    expect(rows.some(([label, value]) => label === "Version" && value === "injection-pattern")).toBe(false);
  });

  it("shows guardrail and agent models as models", () => {
    const guardrailRows = adminLogProvenanceRows(event({
      executorType: "guardrail",
      effectiveProvider: "ollama-guardrail",
      effectiveModel: "llama-guard3:1b"
    }));
    const llmRows = adminLogProvenanceRows(event({
      executorType: "llm",
      effectiveProvider: "openai-chat-completions",
      effectiveModel: "Qwen/Qwen3.6-35B-A3B"
    }));

    expect(guardrailRows).toContainEqual(["Guardrail Model", "llama-guard3:1b"]);
    expect(llmRows).toContainEqual(["LLM Model", "Qwen/Qwen3.6-35B-A3B"]);
    expect([...guardrailRows, ...llmRows].some(([label]) => label === "Version")).toBe(false);
  });

  it("does not present pipeline metadata as a generic provider or model", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "pipeline",
      operation: "persistence"
    }));

    expect(rows).toEqual([
      ["Executor", "Pipeline"],
      ["Operation", "persistence"]
    ]);
  });

  it("shows model provenance for each hybrid retrieval component", () => {
    const rows = adminLogProvenanceRows(event({
      executorType: "tool",
      details: {
        executions: [
          {
            tool: "hybrid_search",
            details: {
              embedding: {
                provider: "ollama-embedding",
                model: "nomic-embed-text"
              },
              vector: { provider: "milvus-transcript-vector" },
              rerank: {
                provider: "local-model-rerank",
                model: "bge-reranker-v2-m3"
              }
            }
          }
        ]
      }
    }));

    expect(rows).toContainEqual(["Tools", "hybrid_search"]);
    expect(rows).toContainEqual(["Embedding Provider", "ollama-embedding"]);
    expect(rows).toContainEqual(["Embedding Model", "nomic-embed-text"]);
    expect(rows).toContainEqual(["Vector Store", "milvus-transcript-vector"]);
    expect(rows).toContainEqual(["Reranker Provider", "local-model-rerank"]);
    expect(rows).toContainEqual(["Reranker Model", "bge-reranker-v2-m3"]);
  });
});
