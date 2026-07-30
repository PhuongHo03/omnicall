import { describe, expect, it } from "vitest";

import { parseAdminOperationalLogs } from "../dtos/adminDtos";

describe("admin operational log DTOs", () => {
  it("preserves warning as a first-class log level", () => {
    const parsed = parseAdminOperationalLogs({
      limit: 100,
      retained_limit: 1000,
      items: [
        {
          id: "1-0",
          timestamp: "2026-07-30T00:00:00Z",
          level: "warning",
          flow: "rag",
          stage: "request_gate",
          status: "blocked",
          message: "Input policy blocked the request.",
          workspaceId: null,
          meetingId: null,
          meetingName: null,
          file: {},
          chat: {},
          provider: null,
          model: null,
          executorType: "rule",
          resource: "injection-pattern",
          operation: "request_gate",
          version: null,
          configuredProvider: null,
          configuredModel: null,
          effectiveProvider: "rule-based",
          effectiveModel: null,
          originProvider: null,
          originModel: null,
          durationMs: 0,
          details: {},
          errorType: null,
          errorMessage: null
        }
      ]
    });

    expect(parsed.items[0].level).toBe("warning");
  });
});
