import type { AdminMetricsTarget } from "../types/adminTypes";
import { Badge, type BadgeTone } from "../../../shared/components/Badge";

type AdminTargetsTableProps = {
  targets: AdminMetricsTarget[];
};

export function AdminTargetsTable({ targets }: AdminTargetsTableProps) {
  return (
    <section className="admin-panel">
      <div className="panel-heading">
        <h2>Prometheus Targets</h2>
      </div>
      <div className="admin-table-wrap">
        <table className="admin-table">
          <thead>
            <tr>
              <th>Job</th>
              <th>Instance</th>
              <th>Health</th>
              <th>Last Scrape</th>
            </tr>
          </thead>
          <tbody>
            {targets.map((target) => (
              <tr key={`${target.job}:${target.instance}`}>
                <td>{target.job}</td>
                <td>{target.instance}</td>
                <td>
                  <Badge className="target-health" tone={targetHealthTone(target.health)}>
                    {target.health}
                  </Badge>
                </td>
                <td>{target.lastScrape ? new Date(target.lastScrape).toLocaleString() : "-"}</td>
              </tr>
            ))}
            {targets.length === 0 ? (
              <tr>
                <td colSpan={4}>No targets reported.</td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function targetHealthTone(health: string): BadgeTone {
  if (health === "up") return "primary";
  if (health === "down") return "danger";
  return "neutral";
}
