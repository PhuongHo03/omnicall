import type { AdminOperationalLog } from "../types/adminTypes";

export type AdminLogProvenanceRow = [label: string, value: string];

export function adminLogProvenanceRows(event: AdminOperationalLog): AdminLogProvenanceRow[] {
  const type = event.executorType;
  const effectiveProvider = event.effectiveProvider ?? event.provider;
  const effectiveModel = event.effectiveModel ?? event.model;
  const rows: Array<[string, string | null]> = [["Executor", executorLabel(type)]];

  if (type === "vector_store") {
    rows.push(["Vector Store", effectiveProvider], ["Collection", event.resource]);
  } else if (type === "embedding") {
    rows.push(["Embedding Provider", effectiveProvider], ["Embedding Model", effectiveModel]);
  } else if (type === "rule") {
    rows.push(["Rule Engine", effectiveProvider], ["Rule", event.resource]);
  } else if (type === "cache") {
    const served = event.details.served === true;
    if (served && event.originProvider) {
      rows.push(
        ["Answer Provider", event.originProvider],
        ["Answer Model", event.originModel],
        ["Cache Store", effectiveProvider],
        ["Cache", event.resource]
      );
    } else {
      rows.push(["Cache Store", effectiveProvider], ["Cache", event.resource]);
    }
  } else if (type === "worker") {
    rows.push(["Worker / Queue", effectiveProvider], ["Resource", event.resource]);
  } else if (type === "asr") {
    rows.push(["ASR Provider", effectiveProvider], ["ASR Model", effectiveModel]);
  } else if (type === "diarization") {
    rows.push(["Diarization Provider", effectiveProvider], ["Diarization Model", effectiveModel]);
  } else if (type === "audio_processing") {
    rows.push(["Implementation", effectiveProvider], ["Version", event.version]);
  } else if (type === "local") {
    rows.push(["Implementation", effectiveProvider], ["Component", event.resource]);
  } else if (type === "guardrail") {
    rows.push(["Guardrail Provider", effectiveProvider], ["Guardrail Model", effectiveModel]);
  } else if (type === "llm") {
    rows.push(["LLM Provider", effectiveProvider], ["LLM Model", effectiveModel]);
  } else if (type === "rerank") {
    rows.push(["Reranker Provider", effectiveProvider], ["Reranker Model", effectiveModel]);
  } else if (type === "tool") {
    rows.push(...toolProvenanceRows(event.details));
  } else if (type === "pipeline") {
    rows.push(["Implementation", effectiveProvider], ["Component", event.resource]);
  } else {
    rows.push(["Provider", effectiveProvider], ["Model", effectiveModel], ["Resource", event.resource]);
  }

  if (event.version && type !== "audio_processing") rows.push(["Version", event.version]);
  if (event.operation) rows.push(["Operation", event.operation]);
  return rows.filter((row): row is AdminLogProvenanceRow => typeof row[1] === "string" && Boolean(row[1]));
}

export function adminLogProvenanceSummary(event: AdminOperationalLog): AdminLogProvenanceRow[] {
  const rows = adminLogProvenanceRows(event).filter(([label]) => label !== "Executor" && label !== "Operation");
  if (event.executorType === "tool") {
    const summaryLabels = new Set(["Tools", "Embedding Model", "Vector Store", "Reranker Model"]);
    return rows.filter(([label]) => summaryLabels.has(label)).slice(0, 4);
  }
  return rows.slice(0, 3);
}

function executorLabel(type: string | null): string | null {
  if (!type) return null;
  const labels: Record<string, string> = {
    llm: "LLM",
    embedding: "Embedding",
    vector_store: "Vector store",
    guardrail: "Guardrail",
    rule: "Rule",
    worker: "Worker",
    cache: "Cache",
    asr: "Speech recognition",
    diarization: "Speaker diarization",
    audio_processing: "Audio processing",
    pipeline: "Pipeline",
    local: "Local logic",
    tool: "Agent tools",
    rerank: "Reranker"
  };
  return labels[type] ?? type;
}

function toolProvenanceRows(details: Record<string, unknown>): Array<[string, string | null]> {
  const executions = Array.isArray(details.executions)
    ? details.executions.filter(isRecord)
    : [];
  const tools = uniqueStrings(executions.map((execution) => execution.tool));
  const embeddingProviders: string[] = [];
  const embeddingModels: string[] = [];
  const vectorStores: string[] = [];
  const rerankerProviders: string[] = [];
  const rerankerModels: string[] = [];

  for (const execution of executions) {
    const executionDetails = isRecord(execution.details) ? execution.details : {};
    const embedding = isRecord(executionDetails.embedding) ? executionDetails.embedding : {};
    const vector = isRecord(executionDetails.vector) ? executionDetails.vector : {};
    const rerank = isRecord(executionDetails.rerank) ? executionDetails.rerank : {};
    embeddingProviders.push(...uniqueStrings([embedding.provider]));
    embeddingModels.push(...uniqueStrings([embedding.model]));
    vectorStores.push(...uniqueStrings([vector.provider]));
    rerankerProviders.push(...uniqueStrings([rerank.provider]));
    rerankerModels.push(...uniqueStrings([rerank.model]));
  }

  return [
    ["Tools", tools.join(", ") || null],
    ["Embedding Provider", uniqueStrings(embeddingProviders).join(", ") || null],
    ["Embedding Model", uniqueStrings(embeddingModels).join(", ") || null],
    ["Vector Store", uniqueStrings(vectorStores).join(", ") || null],
    ["Reranker Provider", uniqueStrings(rerankerProviders).join(", ") || null],
    ["Reranker Model", uniqueStrings(rerankerModels).join(", ") || null],
  ];
}

function uniqueStrings(values: unknown[]): string[] {
  return [...new Set(values.filter((value): value is string => typeof value === "string" && Boolean(value)))];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}
