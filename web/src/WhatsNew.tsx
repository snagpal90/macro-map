import type { Release } from "./types";

const STATUS: Record<string, string> = { loaded: "Loaded", held: "Held for review", failed: "Failed" };

export default function WhatsNew({ rows, error }: { rows: Release[] | null; error: string | null }) {
  return (
    <div className="rankings">
      <div className="rank-toolbar">
        <div>
          <h2>What's new</h2>
          <div className="muted small">Each file or data pull the nightly job brought in. Held releases failed a quality check and were not loaded.</div>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      {!rows && !error && <div className="muted pad">Loading…</div>}
      {rows && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>When</th><th>Source</th><th>Release</th><th>Status</th><th className="num">Rows</th></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td>{new Date(r.fetched_at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</td>
                  <td>{r.source}</td>
                  <td className="mono small">{r.dataset}</td>
                  <td><span className={`tag ${r.status}`}>{r.status === "loaded" ? "✓ " : r.status === "held" ? "! " : "× "}{STATUS[r.status] ?? r.status}</span></td>
                  <td className="num">{r.rows?.toLocaleString() ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
