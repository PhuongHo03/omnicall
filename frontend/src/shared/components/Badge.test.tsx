import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Badge } from "./Badge";

describe("Badge", () => {
  it("applies deliberate tone and size variants", () => {
    render(<Badge className="domain-badge" size="sm" tone="warning">queued</Badge>);

    expect(screen.getByText("queued")).toHaveClass(
      "badge",
      "badge--sm",
      "badge--warning",
      "domain-badge"
    );
  });

  it("uses neutral medium defaults", () => {
    render(<Badge>draft</Badge>);

    expect(screen.getByText("draft")).toHaveClass("badge--md", "badge--neutral");
  });
});
