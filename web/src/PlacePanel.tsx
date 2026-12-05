import Chart from "./Chart";
import { fmtGrowth, fmtPeriod, fmtValue, LEVEL_SINGULAR, ordinal } from "./format";
import type { Metric, Place } from "./types";

interface Props {
  place: Place | null;
  loading: boolean;
  metrics: Metric[];
  current: string;
  window: [string, string] | null;
  rank: { rank: number; of: number; percentile: number } | null;
  onClose: () => void;
  onPickMetric: (id: string) => void;
  onOpenPlace: (geoId: string) => void;
}

function nearest(points: [string, number][], date: string) {
  const t = Date.parse(date);
  let best = points[0];
  for (const p of points) if (Math.abs(Date.parse(p[0]) - t) < Math.abs(Date.parse(best[0]) - t)) best = p;
  return best;
}

function windowChange(points: [string, number][], m: Metric, w: [string, string] | null): string | null {
  if (!w || points.length < 2) return null;
  if (m.growth === "none") {
    const s = points.filter((p) => p[0] > w[0] && p[0] <= w[1]).reduce((a, p) => a + p[1], 0);
    return `${fmtValue(s, m.unit)} total`;
  }
  const a = nearest(points, w[0]), b = nearest(points, w[1]);
  if (a[0] === b[0]) return null;
  const yrs = (Date.parse(b[0]) - Date.parse(a[0])) / (365.25 * 864e5);
  if (m.growth === "diff") return fmtGrowth(b[1] - a[1], m, false);
  if (a[1] <= 0) return null;
  return fmtGrowth(100 * (Math.pow(b[1] / a[1], 1 / yrs) - 1), m, true);
}

const ROLE_TITLES: Record<string, string> = { driver: "Drivers", outcome: "Housing outcomes", context: "Context" };

export default function PlacePanel({ place, loading, metrics, current, window, rank, onClose, onPickMetric, onOpenPlace }: Props) {
  if (!place && !loading) return null;
  const byRole = ["outcome", "driver", "context"].map((r) => ({
    role: r,
    items: metrics.filter((m) => m.role === r && (place?.series[m.metric_id]?.length ?? 0) > 0),
  }));
  return (
    <aside className="panel">
      <header className="panel-head">
        <div>
          <div className="eyebrow">{place ? LEVEL_SINGULAR[place.level] : "Loading"}</div>
          <h2>{place?.name ?? "…"}</h2>
          {place && place.metros.length > 0 && (
            <div className="muted small">
              In{" "}
              {place.metros.map((m, i) => (
                <span key={m.geo_id}>
                  {i > 0 && ", "}
                  <button className="link" onClick={() => onOpenPlace(m.geo_id)}>{m.name}</button>
                </span>
              ))}
            </div>
          )}
        </div>
        <button className="icon-btn" onClick={onClose} aria-label="Close">×</button>
      </header>
      {rank && (
        <div className="rank-card">
          <div className="rank-big">{ordinal(rank.rank)} <span className="muted">of {rank.of}</span></div>
          <div className="muted small">{Math.round(rank.percentile)}th percentile for {metrics.find((m) => m.metric_id === current)?.name.toLowerCase()} over the window</div>
        </div>
      )}
      {loading && <div className="muted pad">Loading…</div>}
      {place && byRole.map(({ role, items }) => items.length > 0 && (
        <section key={role}>
          <h3>{ROLE_TITLES[role]}</h3>
          {items.map((m) => {
            const pts = place.series[m.metric_id];
            const last = pts[pts.length - 1];
            const ch = windowChange(pts, m, window);
            return (
              <div key={m.metric_id} className={"metric-row" + (m.metric_id === current ? " current" : "")}>
                <button className="metric-row-head" onClick={() => onPickMetric(m.metric_id)} title="Show this on the map">
                  <span className="metric-name">{m.name}</span>
                  <span className="metric-val">{fmtValue(last[1], m.unit)}</span>
                </button>
                <div className="muted small metric-sub">
                  <span>{fmtPeriod(last[0], m.frequency)}</span>
                  {ch && <span>Window: {ch}</span>}
                </div>
                <Chart points={pts} metric={m} window={window} />
              </div>
            );
          })}
        </section>
      ))}
      {place && byRole.every((g) => g.items.length === 0) && <div className="muted pad">No data for this place yet.</div>}
    </aside>
  );
}
