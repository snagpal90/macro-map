import { Fragment, useEffect, useMemo, useState } from "react";
import { fmtValue, groupOf } from "./format";
import MarketCycle from "./MarketCycle";
import type { Api, Level, Metric, ScreenFilter, ScreenResult } from "./types";

/** Layers that support day-to-day deal screening vs. the thematic layers used to explore new theses. */
const FRONTIER_GROUPS = new Set(["Defense industrial", "Power & data centers", "Freight & logistics",
  "Healthcare & senior housing", "Towers & wireless", "Climate & hazard risk"]);
export const tierOf = (m: Metric): "core" | "frontier" => (FRONTIER_GROUPS.has(groupOf(m)) ? "frontier" : "core");

type Cond = "top" | "bottom" | "above" | "below" | "any";
interface Row { metric_id: string; stat: ScreenFilter["stat"]; years: number; cond: Cond; x: number }

/** Statistics the nightly job stores for a layer (pipeline/scorecard.py stats_for). */
const LEVEL_USD = new Set(["qcew_avg_weekly_wage", "bea_per_capita_income", "zori", "zhvi", "acs_median_hh_income", "acs_median_gross_rent", "acs_median_home_value"]);
function statsFor(m: Metric): ScreenFilter["stat"][] {
  if (m.growth === "none") return ["per1k"];
  if (m.growth === "diff") return ["level", "growth"];
  return LEVEL_USD.has(m.metric_id) ? ["growth", "level"] : ["growth"];
}
const STAT_NAME = { level: "Latest value", growth: "Growth", per1k: "Per 1,000 residents" } as const;
const WINDOWS = [0.5, 1, 3, 5, 10];
const winName = (y: number) => (y < 1 ? `${Math.round(y * 12)} months` : `${y} year${y === 1 ? "" : "s"}`);

interface Preset { id: string; name: string; tier: "core" | "frontier"; level?: Level; why: string; rows: Row[] }
const CYCLE = "cycle";
const PRESETS: Preset[] = [
  { id: CYCLE, name: "Market cycle", tier: "core", level: "cbsa", why: "", rows: [] },
  { id: "post_supply", name: "Post-supply multifamily", tier: "core", why: "Rents still rising, apartment permits falling, population growth outpacing what's being built.",
    rows: [{ metric_id: "zori", stat: "growth", years: 1, cond: "top", x: 50 },
           { metric_id: "permits_units_5plus", stat: "growth", years: 3, cond: "bottom", x: 33 },
           { metric_id: "residents_per_permit_5y", stat: "level", years: 0, cond: "top", x: 50 }] },
  { id: "refi_stress", name: "CMBS refinancing stress", tier: "core", why: "A large share of CMBS balance maturing within 12 months, with delinquency already above the median.",
    rows: [{ metric_id: "cmbs_maturing_12m_pct", stat: "level", years: 0, cond: "top", x: 25 },
           { metric_id: "cmbs_dq_pct", stat: "level", years: 0, cond: "top", x: 50 }] },
  { id: "momentum", name: "Jobs and rent momentum", tier: "core", level: "cbsa", why: "Payroll jobs and rents both in the top third over the last year (monthly data).",
    rows: [{ metric_id: "ces_payroll_jobs", stat: "growth", years: 1, cond: "top", x: 33 },
           { metric_id: "zori", stat: "growth", years: 1, cond: "top", x: 33 }] },
  { id: "affordable_growth", name: "Affordable growth", tier: "core", why: "Population growing fast while home values stay cheap relative to incomes.",
    rows: [{ metric_id: "pop_total", stat: "growth", years: 3, cond: "top", x: 33 },
           { metric_id: "value_to_income", stat: "level", years: 0, cond: "bottom", x: 33 }] },
  { id: "loosening", name: "Loosening for-sale market", tier: "core", why: "For-sale listings piling up and price cuts spreading: the study's supply-risk warning signs.",
    rows: [{ metric_id: "rdc_active_listings", stat: "growth", years: 1, cond: "top", x: 25 },
           { metric_id: "rdc_price_cut_share", stat: "level", years: 0, cond: "top", x: 50 }] },
  { id: "logistics_grid", name: "Logistics with grid access", tier: "frontier", level: "county", why: "Counties close to both an intermodal rail ramp and a 230 kV+ substation.",
    rows: [{ metric_id: "freight_ramp_km", stat: "level", years: 0, cond: "bottom", x: 25 },
           { metric_id: "grid_hv_sub_km", stat: "level", years: 0, cond: "bottom", x: 25 }] },
  { id: "power_build", name: "Power build-out", tier: "frontier", why: "Planned generating capacity and grid-queue megawatts both growing fast.",
    rows: [{ metric_id: "power_planned_mw", stat: "growth", years: 1, cond: "top", x: 25 },
           { metric_id: "isoq_active_mw", stat: "growth", years: 1, cond: "top", x: 33 }] },
  { id: "senior", name: "Senior housing demand", tier: "frontier", why: "An old population and full nursing homes.",
    rows: [{ metric_id: "acs_age_75plus_pct", stat: "level", years: 0, cond: "top", x: 25 },
           { metric_id: "nh_occupancy_pct", stat: "level", years: 0, cond: "top", x: 25 }] },
  { id: "defense", name: "Defense spending growth", tier: "frontier", why: "DoD contract dollars and defense manufacturing jobs both growing.",
    rows: [{ metric_id: "dod_contracts", stat: "growth", years: 3, cond: "top", x: 25 },
           { metric_id: "defense_mfg_jobs", stat: "growth", years: 3, cond: "top", x: 50 }] },
];

/** A screen's settings, as kept in saved screens and in the page link */
interface Saved { level: Level; floor: number; rows: Row[]; preset: string | null }
const SAVED_KEY = "overlay.screens";
function encode(x: Saved): string {
  return btoa(unescape(encodeURIComponent(JSON.stringify(x)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
function decode(t: string | null | undefined): Saved | null {
  if (!t) return null;
  try {
    const x = JSON.parse(decodeURIComponent(escape(atob(t.replace(/-/g, "+").replace(/_/g, "/")))));
    return x && Array.isArray(x.rows) && x.level ? x as Saved : null;
  } catch { return null; }
}
function loadSaved(): { name: string; s: Saved }[] {
  try { return JSON.parse(localStorage.getItem(SAVED_KEY) ?? "[]"); } catch { return []; }
}

const toFilter = (r: Row): ScreenFilter => ({
  metric_id: r.metric_id, stat: r.stat, years: r.stat === "growth" ? r.years : 0,
  pct_min: r.cond === "top" ? 100 - r.x : null, pct_max: r.cond === "bottom" ? r.x : null,
  val_min: r.cond === "above" ? r.x : null, val_max: r.cond === "below" ? r.x : null,
});

function fmtStat(v: number, m: Metric | undefined, stat: string): string {
  if (!m) return v.toFixed(2);
  if (stat === "per1k") return `${v.toFixed(1)} per 1k`;
  if (stat === "growth") return m.growth === "diff" ? `${v > 0 ? "+" : ""}${fmtValue(v, m.unit)}` : `${v > 0 ? "+" : ""}${v.toFixed(1)}%/yr`;
  return fmtValue(v, m.unit);
}
const statUnit = (m: Metric | undefined, stat: string) =>
  !m ? "" : stat === "growth" ? (m.growth === "diff" ? `change in ${m.unit}` : "% per year") : stat === "per1k" ? "per 1,000 residents" : m.unit;
const popFmt = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : `${Math.round(n / 1e3)}k`);

/** Screen places on several layers at once, above a population floor. */
interface Props {
  api: Api;
  metrics: Metric[];
  onOpenPlace: (geoId: string) => void;
  /** The screen in the page link (encoded), and a callback when it changes */
  initial?: string | null;
  onState?: (encoded: string | null) => void;
  /** Color the passing places on the map */
  onShowOnMap?: (level: Level, codes: string[], label: string) => void;
}

export default function Screen({ api, metrics, onOpenPlace, initial, onState, onShowOnMap }: Props) {
  const init = useMemo(() => decode(initial), []); // eslint-disable-line react-hooks/exhaustive-deps
  const [level, setLevel] = useState<Level>(init?.level ?? "cbsa");
  const [floor, setFloor] = useState(init?.floor ?? 250000);
  const [rows, setRows] = useState<Row[]>(init?.rows ?? PRESETS[1].rows);
  const [preset, setPreset] = useState<string | null>(init ? init.preset : CYCLE);
  const [sort, setSort] = useState<{ col: number; desc: boolean }>({ col: -1, desc: true });   // -2 name, -1 population, i = test
  const [axes, setAxes] = useState<[number, number]>([0, 1]);
  const [saved, setSaved] = useState(loadSaved);
  const [saveName, setSaveName] = useState("");
  const [copied, setCopied] = useState(false);
  const cycle = preset === CYCLE;
  const [tier, setTier] = useState<"core" | "frontier">("core");
  const [res, setRes] = useState<ScreenResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const byId = useMemo(() => new Map(metrics.map((m) => [m.metric_id, m])), [metrics]);
  const usable = useMemo(() => metrics.filter((m) => (m.levels[level]?.length ?? 0) > 0), [metrics, level]);
  const groups = useMemo(() => {
    const g = new Map<string, Metric[]>();
    for (const m of usable) g.set(groupOf(m), [...(g.get(groupOf(m)) ?? []), m]);
    return [...g.entries()].sort((a, b) => (tierOf(a[1][0]) === tierOf(b[1][0]) ? 0 : tierOf(a[1][0]) === "core" ? -1 : 1));
  }, [usable]);
  const active = rows.filter((r) => byId.get(r.metric_id)?.levels[level]?.length);
  const skipped = rows.filter((r) => !active.includes(r));

  useEffect(() => {
    if (cycle) return;
    let live = true;
    setBusy(true); setErr(null);
    api.screen(level, floor, active.map(toFilter), 3000)
      .then((r) => live && setRes(r)).catch((e) => live && setErr(String(e.message ?? e))).finally(() => live && setBusy(false));
    return () => { live = false; };
  }, [api, level, floor, cycle, JSON.stringify(active)]); // eslint-disable-line react-hooks/exhaustive-deps

  const state: Saved = { level, floor, rows, preset };
  useEffect(() => { onState?.(cycle ? null : encode(state)); }, [cycle, JSON.stringify(state)]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { localStorage.setItem(SAVED_KEY, JSON.stringify(saved)); }, [saved]);
  function saveCurrent() {
    const name = saveName.trim() || (PRESETS.find((p) => p.id === preset)?.name ?? `Screen ${saved.length + 1}`);
    setSaved((xs) => [...xs.filter((x) => x.name !== name), { name, s: state }]);
    setSaveName("");
  }
  function openSaved(x: Saved) { setLevel(x.level); setFloor(x.floor); setRows(x.rows); setPreset(x.preset === CYCLE ? null : x.preset); }
  function copyLink() {
    navigator.clipboard?.writeText(location.href).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }).catch(() => {});
  }
  const sorted = useMemo(() => {
    if (!res) return [];
    const val = (r: ScreenResult["rows"][number]) => (sort.col === -2 ? r.name : sort.col === -1 ? r.pop : r.vals[sort.col]?.[0] ?? null);
    return res.rows.slice().sort((a, b) => {
      const va = val(a), vb = val(b);
      if (va == null) return 1;
      if (vb == null) return -1;
      const c = typeof va === "string" ? va.localeCompare(vb as string) : (va as number) - (vb as number);
      return sort.desc ? -c : c;
    });
  }, [res, sort]);
  const th = (col: number, label: string, cls = "num", title?: string) => (
    <th className={cls + " sortable" + (sort.col === col ? " on" : "")} title={title}
      onClick={() => setSort({ col, desc: sort.col === col ? !sort.desc : col !== -2 })}>
      {label}{sort.col === col ? (sort.desc ? " ↓" : " ↑") : ""}
    </th>
  );
  const ax: [number, number] = [Math.min(axes[0], active.length - 1), Math.min(axes[1], active.length - 1)];
  const testName = (i: number) => byId.get(active[i]?.metric_id)?.name ?? active[i]?.metric_id ?? "";

  const set = (i: number, p: Partial<Row>) => { setPreset(null); setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...p } : r))); };
  const pickPreset = (p: Preset) => { setPreset(p.id); if (p.id !== CYCLE) setRows(p.rows); if (p.level) setLevel(p.level); };
  const addRow = () => {
    const m = usable.find((x) => !rows.some((r) => r.metric_id === x.metric_id)) ?? usable[0];
    if (!m) return;
    setPreset(null);
    setRows((rs) => [...rs, { metric_id: m.metric_id, stat: statsFor(m)[0], years: 1, cond: "any", x: 25 }]);
  };

  function exportCsv() {
    if (!res) return;
    const head = ["geo_id", "place", "population", ...active.flatMap((r) => [`${byId.get(r.metric_id)?.name} (${statUnit(byId.get(r.metric_id), r.stat)})`, "percentile"])];
    const esc = (s: unknown) => `"${String(s ?? "").replace(/"/g, '""')}"`;
    const lines = [head.map(esc).join(",")].concat(res.rows.map((r) => [r.geo_id, r.name, Math.round(r.pop), ...r.vals.flat()].map(esc).join(",")));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    a.download = `screen_${level}_${preset ?? "custom"}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  const cur = PRESETS.find((p) => p.id === preset);
  return (
    <div className="rankings screen">
      <div className="rank-toolbar">
        <div>
          <h2>Screen</h2>
          <div className="muted small">{cycle ? "Where every metro sits in the multifamily cycle: rent momentum, the turn, new supply and yield."
            : "Find places that pass several tests at once. Percentiles rank each place against the others above the size floor."}</div>
        </div>
        {!cycle && <div className="row gap">
          <div className="seg">
            {(["cbsa", "county", "state"] as Level[]).map((l) => (
              <button key={l} className={level === l ? "on" : ""} onClick={() => setLevel(l)}>{l === "cbsa" ? "Metros" : l === "county" ? "Counties" : "States"}</button>
            ))}
          </div>
          {level !== "state" && (
            <label className="chip"><select value={floor} onChange={(e) => setFloor(+e.target.value)} aria-label="Population floor">
              {[100000, 250000, 500000, 1000000].map((f) => <option key={f} value={f}>{popFmt(f)}+ residents</option>)}
            </select></label>
          )}
          <button className="btn" onClick={exportCsv} disabled={!res?.rows.length}>↓ CSV</button>
        </div>}
      </div>

      <div className="screen-presets">
        <div className="seg">
          <button className={tier === "core" ? "on" : ""} onClick={() => setTier("core")}>Deal screens</button>
          <button className={tier === "frontier" ? "on" : ""} onClick={() => setTier("frontier")}>Thesis lab</button>
        </div>
        <div className="chips">
          {PRESETS.filter((p) => p.tier === tier).map((p) => (
            <button key={p.id} className={"chip-btn" + (preset === p.id ? " on" : "")} onClick={() => pickPreset(p)}>{p.name}</button>
          ))}
        </div>
      </div>
      {cycle && <MarketCycle api={api} onOpenPlace={onOpenPlace} />}
      {!cycle && cur && <div className="muted small screen-why">{cur.why}</div>}

      {!cycle && <><div className="screen-filters">
        {rows.map((r, i) => {
          const m = byId.get(r.metric_id);
          const stats = m ? statsFor(m) : [r.stat];
          const off = !active.includes(r);
          const meta = res?.filters[active.indexOf(r)];
          return (
            <div key={i} className={"screen-row" + (off ? " off" : "")}>
              <select value={r.metric_id} onChange={(e) => { const nm = byId.get(e.target.value)!; set(i, { metric_id: nm.metric_id, stat: statsFor(nm)[0] }); }} aria-label="Layer">
                {!m && <option value={r.metric_id}>{r.metric_id}</option>}
                {m && !usable.includes(m) && <option value={m.metric_id}>{m.name}</option>}
                {groups.map(([g, ms]) => (
                  <optgroup key={g} label={`${g}${tierOf(ms[0]) === "frontier" ? " (thesis lab)" : ""}`}>
                    {ms.map((x) => <option key={x.metric_id} value={x.metric_id}>{x.name}</option>)}
                  </optgroup>
                ))}
              </select>
              {stats.length > 1
                ? <select value={r.stat} onChange={(e) => set(i, { stat: e.target.value as Row["stat"] })} aria-label="Measure">{stats.map((s) => <option key={s} value={s}>{STAT_NAME[s]}</option>)}</select>
                : <span className="muted small screen-stat">{STAT_NAME[stats[0]]}</span>}
              {r.stat === "growth" && (
                <select value={r.years} onChange={(e) => set(i, { years: +e.target.value })} aria-label="Window">
                  {WINDOWS.map((w) => <option key={w} value={w}>over {winName(w)}</option>)}
                </select>
              )}
              <select value={r.cond} onChange={(e) => set(i, { cond: e.target.value as Cond })} aria-label="Condition">
                <option value="top">in the top</option><option value="bottom">in the bottom</option>
                <option value="above">at or above</option><option value="below">at or below</option>
                <option value="any">any value (just show it)</option>
              </select>
              {r.cond !== "any" && <>
                <input className="input num-in" type="number" value={r.x} onChange={(e) => set(i, { x: +e.target.value })} aria-label="Threshold" />
                <span className="muted small">{r.cond === "top" || r.cond === "bottom" ? "%" : statUnit(m, r.stat)}</span>
              </>}
              <span className="spacer" />
              {off ? <span className="muted small">No {level === "cbsa" ? "metro" : level} data, skipped</span>
                : meta && <span className="muted small">{meta.places} places{meta.end ? ` · ${meta.start ? `${meta.start.slice(0, 7)} to ` : ""}${meta.end.slice(0, 7)}` : ""}{r.stat === "growth" && meta.years != null && meta.years !== r.years ? ` · nearest window ${winName(meta.years)}` : ""}</span>}
              <button className="link danger" onClick={() => { setPreset(null); setRows((rs) => rs.filter((_, j) => j !== i)); }} aria-label="Remove">✕</button>
            </div>
          );
        })}
        <div className="row gap screen-actions">
          <button className="btn small-btn" onClick={addRow} disabled={rows.length >= 6}>+ Add a layer</button>
          <span className="spacer" />
          {res && res.rows.length > 0 && onShowOnMap && (
            <button className="btn small-btn" onClick={() => onShowOnMap(level, res.rows.map((r) => r.code),
              PRESETS.find((p) => p.id === preset)?.name ?? active.map((r) => byId.get(r.metric_id)?.name).filter(Boolean).join(" + "))}>Show on map</button>
          )}
          <button className="btn small-btn" onClick={copyLink}>{copied ? "Link copied" : "Copy link"}</button>
          <input className="input save-in" placeholder="Name this screen" value={saveName} onChange={(e) => setSaveName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && saveCurrent()} />
          <button className="btn small-btn" onClick={saveCurrent} disabled={!active.length}>Save</button>
        </div>
        {saved.length > 0 && (
          <div className="chips saved-screens">
            <span className="muted small">Saved:</span>
            {saved.map((x) => (
              <span key={x.name} className="chip-btn saved-chip">
                <button className="linkish" onClick={() => openSaved(x.s)}>{x.name}</button>
                <button className="link danger" aria-label={`Delete ${x.name}`} onClick={() => setSaved((xs) => xs.filter((y) => y.name !== x.name))}>✕</button>
              </span>
            ))}
          </div>
        )}
      </div>

      {err && <div className="error">{err}</div>}
      <div className="muted small screen-count">
        {res ? <>{res.matched.toLocaleString()} of {res.universe.toLocaleString()} {level === "cbsa" ? "metros" : level === "county" ? "counties" : "states"}{level !== "state" ? ` with ${popFmt(floor)}+ residents` : ""} pass{busy ? " · updating…" : ""}</> : busy ? "Loading…" : ""}
        {skipped.length > 0 && <> · {skipped.length} test{skipped.length > 1 ? "s" : ""} skipped at this level</>}
      </div>
      {res && res.rows.length > 1 && active.length >= 2 && (
        <div className="screen-scatter">
          {active.length > 2 && (
            <div className="row gap muted small">
              Chart
              <select value={ax[0]} onChange={(e) => setAxes([+e.target.value, ax[1]])} aria-label="Across">{active.map((_, i) => <option key={i} value={i}>{testName(i)}</option>)}</select>
              against
              <select value={ax[1]} onChange={(e) => setAxes([ax[0], +e.target.value])} aria-label="Up">{active.map((_, i) => <option key={i} value={i}>{testName(i)}</option>)}</select>
            </div>
          )}
          <Scatter rows={res.rows} xi={ax[0]} yi={ax[1]} xLabel={testName(ax[0])} yLabel={testName(ax[1])}
            fmt={(i, v) => fmtStat(v, byId.get(active[i]?.metric_id), active[i]?.stat)} onOpen={onOpenPlace} />
        </div>
      )}
      {res && res.rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr>
              {th(-2, "Place", "")}{th(-1, "Population")}
              {active.map((r, i) => <Fragment key={i}>{th(i, byId.get(r.metric_id)?.name ?? r.metric_id, "num", statUnit(byId.get(r.metric_id), r.stat))}</Fragment>)}
            </tr></thead>
            <tbody>{sorted.map((p) => (
              <tr key={p.geo_id} onClick={() => onOpenPlace(p.geo_id)}>
                <td className="place">{p.name}</td><td className="num muted">{popFmt(p.pop)}</td>
                {p.vals.map(([v, pc], i) => (
                  <td key={i} className="num">{fmtStat(v, byId.get(active[i]?.metric_id), active[i]?.stat)} <span className="muted proj-p">p{Math.round(pc)}</span></td>
                ))}
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {res && res.rows.length === 0 && !busy && <div className="muted pad">No places pass every test. Loosen a threshold or lower the size floor.</div>}
      </>}
    </div>
  );
}

/** Passing places on two layers' percentiles (0-100 each), so units don't matter. Click a dot to open the place. */
function Scatter({ rows, xi, yi, xLabel, yLabel, fmt, onOpen }: {
  rows: ScreenResult["rows"]; xi: number; yi: number; xLabel: string; yLabel: string;
  fmt: (i: number, v: number) => string; onOpen: (geoId: string) => void;
}) {
  const W = 640, H = 340, L = 44, R = 12, T = 12, B = 40;
  const X = (p: number) => L + (p / 100) * (W - L - R);
  const Y = (p: number) => T + (1 - p / 100) * (H - T - B);
  const maxPop = Math.max(...rows.map((r) => r.pop), 1);
  const pts = rows.filter((r) => r.vals[xi] && r.vals[yi]);
  return (
    <svg className="scatter" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${yLabel} against ${xLabel}`}>
      {[0, 25, 50, 75, 100].map((g) => (
        <g key={g}>
          <line className="grid" x1={X(g)} x2={X(g)} y1={Y(0)} y2={Y(100)} />
          <line className="grid" x1={X(0)} x2={X(100)} y1={Y(g)} y2={Y(g)} />
          <text className="tick" x={X(g)} y={H - B + 14} textAnchor="middle">{g}</text>
          <text className="tick" x={L - 6} y={Y(g) + 3} textAnchor="end">{g}</text>
        </g>
      ))}
      <text className="axis" x={(L + W - R) / 2} y={H - 6} textAnchor="middle">{xLabel} (percentile)</text>
      <text className="axis" x={12} y={(T + H - B) / 2} textAnchor="middle" transform={`rotate(-90 12 ${(T + H - B) / 2})`}>{yLabel} (percentile)</text>
      {pts.map((r) => (
        <circle key={r.geo_id} className="dot" cx={X(r.vals[xi][1])} cy={Y(r.vals[yi][1])} r={3 + 6 * Math.sqrt(r.pop / maxPop)}
          onClick={() => onOpen(r.geo_id)}>
          <title>{`${r.name}\n${xLabel}: ${fmt(xi, r.vals[xi][0])} (p${Math.round(r.vals[xi][1])})\n${yLabel}: ${fmt(yi, r.vals[yi][0])} (p${Math.round(r.vals[yi][1])})`}</title>
        </circle>
      ))}
    </svg>
  );
}
