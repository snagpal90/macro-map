import { useEffect, useMemo, useState } from "react";
import type { Api, ChangeDetail, DataChange, DataChanges, Level, Release, Swing } from "./types";
import { fmtPeriod, fmtValue, LEVEL_NAMES } from "./format";

const STATUS: Record<string, string> = { loaded: "Loaded", held: "Held for review", failed: "Failed" };
const LEVEL_ORDER = ["nation", "state", "cbsa", "county", "tract"];
const plural = (n: number, one: string, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;
/** "2026-12-22" is a New York date; read it as one, whatever the browser's time zone */
const fmtDay = (d: string, weekday = true) => new Date(d + "T12:00:00Z").toLocaleDateString("en-US",
  { ...(weekday ? { weekday: "short" as const } : {}), month: "short", day: "numeric", timeZone: "UTC" });
const fmtTime = (t: string) => new Date(t).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

/** Census flows cover July to June and are stored at their start; "2025" alone would read as the wrong year */
function periodName(c: DataChange, p: string | null): string {
  if (!p) return "–";
  if (c.is_flow && c.frequency === "annual" && p.slice(5) === "07-01") return `Jul ${p.slice(0, 4)} – Jun ${+p.slice(0, 4) + 1}`;
  return fmtPeriod(p, c.frequency);
}

/** National figures sit next to their previous value, so they need more digits than the map: 3.58M, was 3.63M */
const compact2 = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 });
function fmtUs(v: number | null, unit: string): string {
  if (v == null) return "–";
  if (unit === "percent") return `${v.toFixed(2)}%`;
  if (Math.abs(v) < 1e6) return fmtValue(v, unit);
  if (unit.startsWith("usd")) return `${v < 0 ? "-" : ""}$${compact2.format(Math.abs(v))}`;
  return ["people", "units", "count", "jobs"].includes(unit) ? compact2.format(v) : fmtValue(v, unit);
}
/** Quality check messages use the pipeline's level names */
const plainReason = (r: string) => r.replace(/\bcbsa\b/g, "metros").replace(/\bcounty\b/g, "counties").replace(/\bstate\b/g, "states");

type Method = "swing" | "change" | "flow";
const signed = (v: number, d: number) => `${v > 0 ? "+" : ""}${Math.abs(v) < 0.5 * 10 ** -d ? (0).toFixed(d) : v.toFixed(d)}`;
/** A growth figure: percent for amounts, points for rates, per 1,000 residents for flows */
function fmtChg(v: number | null | undefined, c: DataChange, difference = false): string {
  if (v == null) return "–";
  if (c.growth === "none") {
    const dollars = c.unit.startsWith("usd");
    return dollars ? `${v < 0 ? "-" : difference ? "+" : ""}$${Math.abs(v / 1000).toFixed(0)} per resident` : `${signed(v, 1)} per 1k`;
  }
  if (c.growth === "pct") return difference ? `${signed(v, 1)} pts` : `${signed(v, 1)}%`;
  return c.unit === "percent" ? `${signed(v, 1)} pts` : signed(v, 2);
}

interface Layer { id: string; day: string; c: DataChange; levels: DataChange[]; kind: DataChange["kind"]; revised: number }

/** One entry per layer and day, led by the level with the most news (a new period beats a revision, metros beat counties) */
function toLayers(rows: DataChange[]): Layer[] {
  const by = new Map<string, DataChange[]>();
  for (const r of rows) by.set(`${r.day}|${r.metric_id}`, [...(by.get(`${r.day}|${r.metric_id}`) ?? []), r]);
  const kinds: DataChange["kind"][] = ["new_period", "revised", "filled", "new_layer"];
  const lead = ["cbsa", "state", "county", "nation", "tract"];
  return [...by.entries()].map(([id, ls]) => {
    const kind = kinds.find((k) => ls.some((l) => l.kind === k))!;
    const c = ls.filter((l) => l.kind === kind).sort((a, b) => lead.indexOf(a.level) - lead.indexOf(b.level))[0];
    return { id, day: c.day, c, kind, levels: ls.sort((a, b) => LEVEL_ORDER.indexOf(a.level) - LEVEL_ORDER.indexOf(b.level)),
      revised: ls.reduce((a, l) => a + l.revised_values, 0) };
  });
}

export default function WhatsNew({ api, onShow, onPlace }: { api: Api; onShow: (metricId: string) => void; onPlace: (geoId: string) => void }) {
  const [d, setD] = useState<DataChanges | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [span, setSpan] = useState<string>("latest");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { api.dataChanges().then(setD).catch((e) => setErr(String(e.message ?? e))); }, [api]);

  const days = d?.days ?? [];
  const latest = days[0]?.day;
  const layers = useMemo(() => {
    if (!d || !latest) return [];
    const back = span === "7" || span === "30" ? +span : null;
    const from = back ? new Date(Date.now() - back * 864e5).toISOString().slice(0, 10) : null;
    const day = span === "latest" ? latest : span;
    const ql = q.trim().toLowerCase();
    return toLayers(d.changes.filter((c) => (from ? c.day >= from : c.day === day)))
      .filter((l) => !ql || `${l.c.name} ${l.c.source}`.toLowerCase().includes(ql));
  }, [d, latest, span, q]);
  const readings = layers.filter((l) => l.kind === "new_period");
  const revised = layers.filter((l) => l.kind === "revised");
  const added = layers.filter((l) => l.kind === "new_layer" || l.kind === "filled");
  const multiDay = span === "7" || span === "30";
  const toggle = (id: string) => setOpen((x) => (x === id ? null : id));

  return (
    <div className="rankings directory whatsnew">
      <div className="rank-toolbar">
        <div>
          <h2>What's new</h2>
          <div className="muted small">
            {latest ? <>Last update with new numbers: <b>{fmtDay(latest)}</b>.</> : "What each data update changed."}
            {d?.last_checked && <> Sources last checked {fmtTime(d.last_checked)}.</>}
          </div>
        </div>
        <div className="row gap wn-controls">
          <label className="chip"><select value={span} onChange={(e) => { setSpan(e.target.value); setOpen(null); }} aria-label="Which update">
            <option value="latest">Latest update{latest ? ` (${fmtDay(latest, false)})` : ""}</option>
            <option value="7">Last 7 days</option>
            <option value="30">Last 30 days</option>
            {days.length > 1 && <optgroup label="Earlier updates">{days.slice(1).map((x) => <option key={x.day} value={x.day}>{fmtDay(x.day)}</option>)}</optgroup>}
          </select></label>
          <input className="input" placeholder="Filter layers" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      {err && <div className="error">{err}</div>}
      {!d && !err && <div className="muted pad">Loading…</div>}
      {d && (
        <div className="ideas-body">
          {d.held.length > 0 && (
            <div className="wn-held">
              <b>{plural(d.held.length, "file")} held back by a quality check.</b> These numbers stay off the map until they pass.
              <ul>{d.held.map((h) => <li key={h.source + h.dataset}>{h.source} <span className="mono small">{h.dataset}</span>, {fmtDay(h.fetched_at.slice(0, 10), false)}{h.reason ? `: ${plainReason(h.reason)}` : ""}</li>)}</ul>
            </div>
          )}
          {!latest && <div className="muted pad">This page fills in after the next data update.</div>}
          {latest && layers.length === 0 && <div className="muted pad">{q ? "No layer matches that filter." : "No numbers changed in this period."}</div>}

          {readings.length > 0 && (
            <section>
              <h3>New readings <span className="muted">· {readings.length}</span></h3>
              <p className="muted small wn-note">Layers with a newer period than before. The biggest swings are the places whose growth changed most since the previous reading. Open a row for the full lists.</p>
              <div className="wn-table-wrap"><table className="wn-table">
                <thead><tr>{multiDay && <th>Update</th>}<th>Layer</th><th>Newest data</th><th>United States</th><th>Biggest swing up</th><th>Biggest swing down</th><th className="num">Older values revised</th></tr></thead>
                <tbody>{readings.map((l) => {
                  const us = l.levels.find((x) => x.level === "nation" && x.kind === "new_period")?.summary.us;
                  const s = l.levels.filter((x) => x.kind === "new_period" && (x.summary.up || x.summary.down))
                    .sort((a, b) => ["cbsa", "state", "county"].indexOf(a.level) - ["cbsa", "state", "county"].indexOf(b.level))[0]?.summary;
                  return [
                    <tr key={l.id} className={"wn-row" + (open === l.id ? " open" : "")} onClick={() => toggle(l.id)}>
                      {multiDay && <td className="nowrap">{fmtDay(l.day, false)}</td>}
                      <td><button className="wn-name" aria-expanded={open === l.id}><span className="wn-caret" aria-hidden="true">›</span>{l.c.name}</button><div className="muted small wn-src">{l.c.source}</div></td>
                      <td className="nowrap">{periodName(l.c, l.c.latest_period)}<div className="muted small">was {periodName(l.c, l.c.prev_period)}</div></td>
                      <td className="nowrap">{us ? <>{fmtUs(us.value, l.c.unit)}<div className="muted small">was {fmtUs(us.prev, l.c.unit)}</div></> : <span className="muted">–</span>}</td>
                      <td><SwingCell s={s?.up} c={l.c} /></td>
                      <td><SwingCell s={s?.down} c={l.c} /></td>
                      <td className="num">{l.revised ? l.revised.toLocaleString() : "–"}</td>
                    </tr>,
                    open === l.id && <tr key={l.id + "d"} className="wn-detail"><td colSpan={multiDay ? 7 : 6}><Detail api={api} l={l} onShow={onShow} onPlace={onPlace} /></td></tr>,
                  ];
                })}</tbody>
              </table></div>
            </section>
          )}

          {revised.length > 0 && (
            <section>
              <h3>Revisions only <span className="muted">· {revised.length}</span></h3>
              <p className="muted small wn-note">No newer period, but the source changed numbers it had already published.</p>
              <div className="wn-table-wrap"><table className="wn-table">
                <thead><tr>{multiDay && <th>Update</th>}<th>Layer</th><th>Newest data</th><th className="num">Values revised</th><th className="num">Typical size</th></tr></thead>
                <tbody>{revised.map((l) => [
                  <tr key={l.id} className={"wn-row" + (open === l.id ? " open" : "")} onClick={() => toggle(l.id)}>
                    {multiDay && <td className="nowrap">{fmtDay(l.day, false)}</td>}
                    <td><button className="wn-name" aria-expanded={open === l.id}><span className="wn-caret" aria-hidden="true">›</span>{l.c.name}</button><div className="muted small wn-src">{l.c.source}</div></td>
                    <td className="nowrap">{periodName(l.c, l.c.latest_period)}</td>
                    <td className="num">{l.revised.toLocaleString()}</td>
                    <td className="num">{typical(l.c)}</td>
                  </tr>,
                  open === l.id && <tr key={l.id + "d"} className="wn-detail"><td colSpan={multiDay ? 5 : 4}><Detail api={api} l={l} onShow={onShow} onPlace={onPlace} /></td></tr>,
                ])}</tbody>
              </table></div>
            </section>
          )}

          {added.length > 0 && (
            <section>
              <h3>New layers and added history <span className="muted">· {added.length}</span></h3>
              <ul className="wn-added">{added.map((l) => (
                <li key={l.id}>
                  <button className="wn-link" onClick={() => onShow(l.c.metric_id)}>{l.c.name}</button>
                  <span className="muted"> {multiDay && `${fmtDay(l.day, false)}, `}{l.kind === "new_layer"
                    ? `first load, ${l.levels.map((x) => LEVEL_NAMES[x.level].toLowerCase().replace("united states", "US")).join(", ")}, ${periodName(l.c, l.c.summary.first_period ?? null)} to ${periodName(l.c, l.c.latest_period)}`
                    : `${plural(l.levels.reduce((a, x) => a + x.new_values, 0), "missing value")} filled in`}</span>
                </li>))}</ul>
            </section>
          )}
          <FileLog api={api} />
        </div>
      )}
    </div>
  );
}

function typical(c: DataChange): string {
  const t = c.summary.typical_revision;
  if (t == null) return "–";
  const s = fmtChg(t, c).replace("+", "");
  return /^\$?0(\.0+)?\D*$/.test(s) ? "tiny" : `±${s}`;
}

function SwingCell({ s, c }: { s: Swing | null | undefined; c: DataChange }) {
  if (!s) return <span className="muted">–</span>;
  return <><span className="wn-place">{s.name}</span><div className="small"><b className={s.swing! > 0 ? "wn-up" : "wn-down"}>{fmtChg(s.swing, c, true)}</b></div></>;
}

const HOW: Record<Method, string> = {
  swing: "Now and Before are changes from a year earlier, at the newest reading and the one before it. Swing is the difference between them, so seasonal ups and downs drop out.",
  change: "Change since the previous reading. This layer has no year-earlier figures to compare with yet.",
  flow: "Now and Before are the newest and previous periods per 1,000 residents (dollars: per resident). Swing is the difference.",
};

function Detail({ api, l, onShow, onPlace }: { api: Api; l: Layer; onShow: (id: string) => void; onPlace: (g: string) => void }) {
  const [rows, setRows] = useState<{ level: Level; detail: ChangeDetail }[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [level, setLevel] = useState<Level | null>(null);
  useEffect(() => { api.dataChange(l.day, l.c.metric_id).then(setRows).catch((e) => setErr(String(e.message ?? e))); }, [api, l.day, l.c.metric_id]);
  if (err) return <div className="error">{err}</div>;
  if (!rows) return <div className="muted small">Loading…</div>;
  const usable = rows.filter((r) => r.detail.up?.length || r.detail.down?.length || r.detail.revisions?.length);
  const cur = usable.find((r) => r.level === level) ?? usable.find((r) => r.level === l.c.level) ?? usable[0];
  const c = l.levels.find((x) => x.level === cur?.level) ?? l.c;
  const x = cur?.detail;
  const list = (title: string, s: Swing[]) => (
    <div>
      <h4>{title}</h4>
      <table><thead><tr><th>Place</th><th className="num">Latest</th>{x!.method !== "change" && <><th className="num">Now</th><th className="num">Before</th></>}<th className="num">{x!.method === "change" ? "Change" : "Swing"}</th></tr></thead>
        <tbody>{s.map((r) => (
          <tr key={r.geo_id}><td><button className="wn-link" onClick={() => onPlace(r.geo_id)}>{r.name}</button></td>
            <td className="num">{fmtValue(r.value, c.unit)}</td>
            {x!.method !== "change" && <><td className="num">{fmtChg(r.chg, c)}</td><td className="num muted">{fmtChg(r.prev_chg, c)}</td></>}
            <td className="num"><b className={r.swing! > 0 ? "wn-up" : "wn-down"}>{fmtChg(r.swing, c, true)}</b></td></tr>))}
          {s.length === 0 && <tr><td colSpan={5} className="muted">None</td></tr>}</tbody></table>
    </div>
  );
  return (
    <div className="wn-panel">
      <div className="row gap wn-panel-top">
        {usable.length > 1 && <div className="seg">{usable.map((r) => <button key={r.level} className={r === cur ? "on" : ""} onClick={() => setLevel(r.level)}>{LEVEL_NAMES[r.level]}</button>)}</div>}
        <button className="btn small-btn" onClick={() => onShow(l.c.metric_id)}>Show on map</button>
      </div>
      {!cur && <div className="muted small">No place-by-place list for this layer: too few comparable places.</div>}
      {x && (x.up || x.down) && <>
        <div className="wn-lists">{list("Biggest swings up", x.up ?? [])}{list("Biggest swings down", x.down ?? [])}</div>
        <p className="muted small">{HOW[x.method ?? "swing"]}{(c.level === "cbsa" || c.level === "county") && " Places with 250,000+ residents."}</p>
      </>}
      {x?.revisions && x.revisions.length > 0 && <>
        <h4>Largest revisions <span className="muted">· {plural(c.revised_values, "value")} in {plural(c.revised_places, "place")}, typical size {typical(c)}</span></h4>
        <table className="wn-rev"><thead><tr><th>Place</th><th>Period</th><th className="num">Was</th><th className="num">Now</th><th className="num">Revision</th></tr></thead>
          <tbody>{x.revisions.map((r) => <tr key={r.geo_id + r.period}><td><button className="wn-link" onClick={() => onPlace(r.geo_id)}>{r.name}</button></td><td>{periodName(c, r.period)}</td>
            <td className="num muted">{fmtValue(r.old, c.unit)}</td><td className="num">{fmtValue(r.new, c.unit)}</td><td className="num">{fmtChg(r.chg, c)}</td></tr>)}</tbody></table>
      </>}
    </div>
  );
}

/** Every file the nightly job brought in, for tracing a number back to its source */
function FileLog({ api }: { api: Api }) {
  const [on, setOn] = useState(false);
  const [rows, setRows] = useState<Release[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (on && !rows) api.releases().then(setRows).catch((e) => setErr(String(e.message ?? e))); }, [on, rows, api]);
  return (
    <details className="wn-log" onToggle={(e) => setOn((e.target as HTMLDetailsElement).open)}>
      <summary>File log</summary>
      <p className="muted small wn-note">Each new file the nightly job downloaded, including files whose numbers turned out the same.</p>
      {err && <div className="error">{err}</div>}
      {on && !rows && !err && <div className="muted small">Loading…</div>}
      {rows && (
        <div className="wn-table-wrap"><table>
          <thead><tr><th>When</th><th>Source</th><th>File</th><th>Status</th><th className="num">Rows</th></tr></thead>
          <tbody>{rows.map((r, i) => (
            <tr key={i}>
              <td className="nowrap">{fmtTime(r.fetched_at)}</td>
              <td>{r.source}</td>
              <td className="mono small">{r.dataset}</td>
              <td><span className={`tag ${r.status}`}>{r.status === "loaded" ? "✓ " : r.status === "held" ? "! " : "× "}{STATUS[r.status] ?? r.status}</span></td>
              <td className="num">{r.rows?.toLocaleString() ?? "–"}</td>
            </tr>))}</tbody>
        </table></div>
      )}
    </details>
  );
}
