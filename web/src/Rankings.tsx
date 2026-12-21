import { useEffect, useMemo, useState } from "react";
import { fmtGrowth, fmtPeriod, fmtValue, LEVEL_NAMES, perCapLabel, perResident } from "./format";
import type { Api, FlowRow, GrowthRow, Level, Metric } from "./types";

type Row = GrowthRow | FlowRow;
interface Col { key: string; label: string; num: boolean; get: (r: any) => number | string | null; fmt: (r: any) => string }

interface Props {
  api: Api;
  metric: Metric;
  level: Level;
  window: [string, string];
  rows: Row[] | null;
  error: string | null;
  selected: string | null;
  onSelect: (geoId: string, name: string) => void;
  colorOf?: (code: string) => string | undefined;
}

const FLOORS = [0, 100000, 250000, 500000, 1000000];
const floorName = (f: number) => (f === 0 ? "All sizes" : f >= 1e6 ? `${f / 1e6}M+ residents` : `${f / 1e3}k+ residents`);

export default function Rankings({ api, metric, level, window, rows: allRows, error, selected, onSelect, colorOf }: Props) {
  const [floor, setFloor] = useState(250000);
  const [big, setBig] = useState<Set<string> | null>(null);
  const sized = level === "cbsa" || level === "county";
  useEffect(() => {
    if (!sized || !floor) { setBig(null); return; }
    let live = true;
    api.screen(level, floor, [], 5000).then((r) => live && setBig(new Set(r.rows.map((x) => x.geo_id)))).catch(() => live && setBig(null));
    return () => { live = false; };
  }, [api, level, floor, sized]);
  // Rank again among the places above the floor, keeping the server's order
  const rows = useMemo(() => {
    if (!allRows || !big) return allRows;
    const kept = [...allRows].filter((r) => big.has(r.geo_id)).sort((a, b) => a.rank - b.rank);
    const n = kept.length;
    return kept.map((r, i) => ({ ...r, rank: i + 1, percentile: n > 1 ? (100 * (n - 1 - i)) / (n - 1) : 100 }));
  }, [allRows, big]);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ key: string; desc: boolean }>({ key: "rank", desc: false });
  const [limit, setLimit] = useState(250);
  const flow = metric.growth === "none";

  const cols: Col[] = flow
    ? [
        { key: "rank", label: "Rank", num: true, get: (r) => r.rank, fmt: (r) => String(r.rank) },
        { key: "name", label: "Place", num: false, get: (r) => r.name, fmt: (r) => r.name },
        { key: "total", label: "Total over window", num: true, get: (r) => r.total, fmt: (r) => fmtValue(r.total, metric.unit) },
        { key: "per_1k", label: perCapLabel(metric), num: true, get: (r) => r.per_1k, fmt: (r) => (r.per_1k == null ? "–" : perResident(metric) ? fmtValue(r.per_1k / 1000, "usd") : r.per_1k.toFixed(1)) },
        { key: "percentile", label: "Percentile", num: true, get: (r) => r.percentile, fmt: (r) => String(Math.round(r.percentile)) },
      ]
    : [
        { key: "rank", label: "Rank", num: true, get: (r) => r.rank, fmt: (r) => String(r.rank) },
        { key: "name", label: "Place", num: false, get: (r) => r.name, fmt: (r) => r.name },
        { key: "start_value", label: fmtPeriod(window[0], metric.frequency), num: true, get: (r) => r.start_value, fmt: (r) => fmtValue(r.start_value, metric.unit) },
        { key: "end_value", label: fmtPeriod(window[1], metric.frequency), num: true, get: (r) => r.end_value, fmt: (r) => fmtValue(r.end_value, metric.unit) },
        { key: "total_change_pct", label: "Total change", num: true, get: (r) => r.total_change_pct, fmt: (r) => fmtGrowth(r.total_change_pct, metric, false) },
        { key: "annual_rate_pct", label: "Per year", num: true, get: (r) => r.annual_rate_pct, fmt: (r) => fmtGrowth(r.annual_rate_pct, metric, true) },
        { key: "percentile", label: "Percentile", num: true, get: (r) => r.percentile, fmt: (r) => String(Math.round(r.percentile)) },
      ];

  const shown = useMemo(() => {
    if (!rows) return [];
    const ql = q.trim().toLowerCase();
    const f = ql ? rows.filter((r) => r.name.toLowerCase().includes(ql)) : rows;
    const c = cols.find((x) => x.key === sort.key) ?? cols[0];
    return [...f].sort((a, b) => {
      const va = c.get(a), vb = c.get(b);
      const cmp = typeof va === "string" ? String(va).localeCompare(String(vb)) : ((va as number) ?? -Infinity) - ((vb as number) ?? -Infinity);
      return sort.desc ? -cmp : cmp;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, q, sort, metric.metric_id]);

  const barKey = flow ? "per_1k" : "annual_rate_pct";
  const maxAbs = useMemo(() => Math.max(1e-9, ...(rows ?? []).map((r) => Math.abs(((r as any)[barKey] as number) ?? 0))), [rows, barKey]);

  function cell(c: Col, r: any) {
    if (c.key === "rank") return <td key={c.key} className="num rank">{r.rank}</td>;
    if (c.key === "name") {
      const col = colorOf?.(r.code);
      return <td key={c.key} className="place">{col ? <span className="sw" style={{ background: col }} /> : <span className="sw nodata" />}{r.name}</td>;
    }
    if (c.key === barKey) {
      const v = (r[barKey] as number | null) ?? 0;
      const w = (Math.abs(v) / maxAbs) * 45;
      return (
        <td key={c.key} className="num">
          <span className="gbar">
            <span className={v > 0 ? "up" : v < 0 ? "down" : ""}>{c.fmt(r)}</span>
            <span className="track"><span className="zero" style={{ left: "50%" }} />
              <i style={{ left: v >= 0 ? "50%" : `${50 - w}%`, width: `${w}%`, background: v >= 0 ? "var(--bar-up)" : "var(--bar-down)" }} /></span>
          </span>
        </td>
      );
    }
    if (c.key === "percentile") return <td key={c.key} className="num"><span className="pct">{c.fmt(r)}</span></td>;
    return <td key={c.key} className={c.num ? "num" : ""}>{c.fmt(r)}</td>;
  }

  function exportCsv() {
    const head = ["geo_id", ...cols.map((c) => c.label)];
    const esc = (s: unknown) => `"${String(s ?? "").replace(/"/g, '""')}"`;
    const lines = [head.map(esc).join(",")].concat(shown.map((r) => [r.geo_id, ...cols.map((c) => c.get(r))].map(esc).join(",")));
    const blob = new Blob([lines.join("\n")], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${metric.metric_id}_${level}_${window[0]}_${window[1]}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  const title = flow
    ? `${metric.name}, ${fmtPeriod(window[0], metric.frequency)} to ${fmtPeriod(window[1], metric.frequency)}, ranked ${perCapLabel(metric).toLowerCase()}`
    : `${metric.name}: ${metric.growth === "diff" ? "change" : "growth"} from ${fmtPeriod(window[0], metric.frequency)} to ${fmtPeriod(window[1], metric.frequency)}`;

  return (
    <div className="rankings">
      <div className="rank-toolbar">
        <div>
          <h2>{LEVEL_NAMES[level]} ranked</h2>
          <div className="muted small">{title}{rows ? ` · ${rows.length.toLocaleString()} places${big ? ` with ${floorName(floor).replace(" residents", "")} residents, ranked among themselves` : ""}` : ""}</div>
        </div>
        <div className="row gap">
          {sized && (
            <label className="chip"><select value={floor} onChange={(e) => setFloor(+e.target.value)} aria-label="Size floor">
              {FLOORS.map((f) => <option key={f} value={f}>{floorName(f)}</option>)}
            </select></label>
          )}
          <input className="input" placeholder="Filter, e.g. TX or Florida" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn" onClick={exportCsv} disabled={!shown.length}>↓ CSV</button>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      {!rows && !error && <div className="muted pad">Loading…</div>}
      {rows && rows.length === 0 && <div className="muted pad">No places have data for both ends of this window.</div>}
      {rows && rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                {cols.map((c) => (
                  <th key={c.key} className={c.num ? "num" : ""} onClick={() => setSort((s) => ({ key: c.key, desc: s.key === c.key ? !s.desc : c.key !== "rank" && c.key !== "name" }))}>
                    {c.label}{sort.key === c.key ? (sort.desc ? " ↓" : " ↑") : ""}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.slice(0, limit).map((r) => (
                <tr key={r.geo_id} className={r.geo_id === selected ? "sel" : ""} onClick={() => onSelect(r.geo_id, r.name)}>
                  {cols.map((c) => cell(c, r))}
                </tr>
              ))}
            </tbody>
          </table>
          {shown.length > limit && (
            <button className="btn wide" onClick={() => setLimit((l) => l + 1000)}>Show more ({(shown.length - limit).toLocaleString()} left)</button>
          )}
        </div>
      )}
    </div>
  );
}
