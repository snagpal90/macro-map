import Chart from "./Chart";
import { CALC_TIP, fmtGrowth, fmtPeriod, fmtValue, isOverlayCalc, LEVEL_SINGULAR, ordinal } from "./format";
import { primaryStat, type Score, type Stat } from "./scorecard";
import type { CmbsLoanList, FlowsInfo, HealthInfo, Metric, Place, TradeInfo, TradeItem } from "./types";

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
  flows?: FlowsInfo | null;
  trade?: TradeInfo | null;
  health?: HealthInfo | null;
  /** The nation, for "vs US" comparisons */
  us?: Place | null;
  /** CMBS totals for this place, with a link to the loan list */
  cmbs?: CmbsLoanList | null;
  onCmbs?: () => void;
  /** Peer percentiles per layer (scorecard), and who the peers are */
  scores?: Map<string, Partial<Record<Stat, Score>>>;
  peers?: { label: string; years: number } | null;
  /** Metros: opens the in-depth market overview */
  onOverview?: () => void;
}

const windowName = (y: number) => (y < 1 ? `${Math.round(y * 12)}-month` : `${y}-year`);
const statName = (s: Score) => (s.stat === "level" ? "latest level" : s.stat === "per1k" ? "per 1,000 residents" : `${windowName(s.years)} growth`);
function statValue(s: Score, m: Metric): string {
  if (s.stat === "level") return fmtValue(s.x, m.unit, true);
  if (s.stat === "per1k") return `${s.x > 0 ? "+" : ""}${s.x.toFixed(1)} per 1k`;
  if (m.growth === "diff" && m.unit !== "percent") return `${s.x > 0 ? "+" : ""}${fmtValue(s.x, m.unit, true)}`;
  return fmtGrowth(s.x, m, m.growth !== "diff");
}
const ord = (p: number) => ordinal(Math.round(p));

/** A 0-100 track with the place's dot: where it sits among its peers */
export function PctBar({ s, m, peers }: { s: Score; m: Metric; peers?: string }) {
  const p = Math.round(s.pct);
  return (
    <span className={"pct" + (p >= 90 || p <= 10 ? " edge" : "")}
      title={`${ord(p)} percentile on ${statName(s)} (${statValue(s, m)}) among ${s.peers.toLocaleString()} ${peers ?? "peers"}`}>
      <i className="pct-track"><i className="pct-dot" style={{ left: `${p}%` }} /></i>
      <span className="pct-n">{ord(p)}</span>
    </span>
  );
}

function nearest(points: [string, number][], date: string) {
  const t = Date.parse(date);
  let best = points[0];
  for (const p of points) if (Math.abs(Date.parse(p[0]) - t) < Math.abs(Date.parse(best[0]) - t)) best = p;
  return best;
}

/** Change over the window: [text, sign] */
function windowChange(points: [string, number][], m: Metric, w: [string, string] | null): [string, number] | null {
  if (!w || points.length < 2) return null;
  if (m.growth === "none") {
    const s = points.filter((p) => p[0] > w[0] && p[0] <= w[1]).reduce((a, p) => a + p[1], 0);
    return [`${s > 0 ? "+" : ""}${fmtValue(s, m.unit, true)} total`, Math.sign(s)];
  }
  const a = nearest(points, w[0]), b = nearest(points, w[1]);
  if (a[0] === b[0]) return null;
  const yrs = (Date.parse(b[0]) - Date.parse(a[0])) / (365.25 * 864e5);
  if (m.growth === "diff") return [fmtGrowth(b[1] - a[1], m, false), Math.sign(b[1] - a[1])];
  if (a[1] <= 0) return null;
  const g = 100 * (Math.pow(b[1] / a[1], 1 / yrs) - 1);
  return [fmtGrowth(g, m, true), Math.sign(g)];
}

export function Spark({ pts }: { pts: [string, number][] }) {
  const tail = pts.slice(-60);
  if (tail.length < 2) return <svg className="spark" />;
  const ys = tail.map((p) => p[1]);
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const X = (i: number) => (i / (tail.length - 1)) * 84;
  const Y = (v: number) => 28 - ((v - lo) / span) * 26;
  const d = tail.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  return (
    <svg className="spark" viewBox="0 0 84 30" preserveAspectRatio="none" aria-hidden="true">
      <path className="a" d={`${d}L84,30L0,30Z`} />
      <path className="l" d={d} />
      <circle cx={X(tail.length - 1)} cy={Y(ys[ys.length - 1])} r={2.2} />
    </svg>
  );
}

const ROLE_TITLES: Record<string, string> = { outcome: "Housing", driver: "Drivers", context: "Context" };
const sideClass = (s: number) => (s > 0 ? "up" : s < 0 ? "down" : "");

export default function PlacePanel({ place, loading, metrics, current, window, rank, onClose, onPickMetric, onOpenPlace, flows, trade, health, us, cmbs, onCmbs, scores, peers, onOverview }: Props) {
  if (!place && !loading) return null;
  const cur = metrics.find((m) => m.metric_id === current);
  const curPts = cur && place ? place.series[cur.metric_id] : undefined;
  const curLast = curPts?.[curPts.length - 1];
  const curCh = cur && curPts ? windowChange(curPts, cur, window) : null;
  const isUS = place?.level === "nation";
  const usOf = (m: Metric) => {
    if (isUS || !us) return null;
    const pts = us.series[m.metric_id];
    if (!pts?.length) return null;
    const ch = windowChange(pts, m, window);
    return { last: pts[pts.length - 1], ch };
  };
  const curUs = cur ? usOf(cur) : null;
  const groups = ["outcome", "driver", "context"].map((r) => ({
    role: r,
    items: metrics.filter((m) => m.role === r && m.metric_id !== current && (place?.series[m.metric_id]?.length ?? 0) > 0),
  }));

  return (
    <aside className="panel">
      <header className="panel-head">
        <div>
          <div className="eyebrow">{place ? LEVEL_SINGULAR[place.level] : "Loading"}</div>
          <h2>{place?.name ?? "…"}</h2>
          {place && place.metros.length > 0 && (
            <div className="muted small" style={{ marginTop: 4 }}>
              {place.metros.map((m, i) => (
                <span key={m.geo_id}>{i > 0 && " · "}<button className="link" onClick={() => onOpenPlace(m.geo_id)}>{m.name}</button></span>
              ))}
            </div>
          )}
        </div>
        <button className="icon-btn" onClick={onClose} aria-label="Close">✕</button>
      </header>

      {loading && <div className="muted pad">Loading…</div>}
      {place && onOverview && <button className="btn primary ov-open" onClick={onOverview}>Open market overview</button>}

      {place && cur && curPts && curLast && (
        <div className="hero">
          <div className="hero-label">{cur.name}{isOverlayCalc(cur.metric_id) && <> <span className="excl" title={CALC_TIP}>Overlay Calc</span></>}</div>
          <div className="hero-src">{cur.source} · {fmtPeriod(curLast[0], cur.frequency)}</div>
          <div className="hero-value">{fmtValue(curLast[1], cur.unit)}</div>
          <div className="hero-meta">
            {curCh && <span className={"pill " + sideClass(curCh[1])}>{curCh[1] > 0 ? "▲" : curCh[1] < 0 ? "▼" : ""} {curCh[0]}</span>}
            {rank && <span className="pill">{ordinal(rank.rank)} of {rank.of} · {Math.round(rank.percentile)}th pct</span>}
            {(() => { const sc = cur && scores?.get(cur.metric_id)?.[primaryStat(cur)]; return sc ? <span className="pill quiet" title={`Among ${sc.peers.toLocaleString()} ${peers?.label ?? "peers"}, on ${statName(sc)}`}>{ord(sc.pct)} pct vs peers</span> : null; })()}
            {curUs && <span className="pill quiet">US {curUs.ch ? curUs.ch[0] : fmtValue(curUs.last[1], cur.unit, true)}</span>}
          </div>
          <Chart points={curPts} metric={cur} window={window} />
        </div>
      )}

      {flows && (flows.from.length > 0 || flows.to.length > 0) && (
        <section className="flows">
          <h3>Where people come from and go ({flows.year})</h3>
          <div className="flow-cols">
            {([["Came from", flows.from, "up"], ["Moved to", flows.to, "down"]] as const).map(([title, list, cls]) => (
              <div key={title}>
                <div className="flow-title">{title}</div>
                <ol className="flow-list">
                  {list.slice(0, 8).map((f) => {
                    const max = list[0]?.people || 1;
                    return (
                      <li key={f.geo_id}>
                        <button onClick={() => onOpenPlace(f.geo_id)} title={f.name}>
                          <span className="fname">{f.name.split(",")[0]}<span className="muted">{f.name.includes(",") ? ", " + f.name.split(",")[1].trim().slice(0, 2) : ""}</span></span>
                          <span className="fnum">{f.people.toLocaleString()}</span>
                          <i className={"fbar " + cls} style={{ width: `${(100 * f.people) / max}%` }} />
                        </button>
                      </li>
                    );
                  })}
                </ol>
              </div>
            ))}
          </div>
          <div className="muted small flow-note">People on IRS tax returns who changed counties. Pairs under 20 returns aren't shown.</div>
        </section>
      )}

      {health && health.hospitals > 0 && (
        <section className="flows trade">
          <h3>Health systems here</h3>
          <div className="muted small">{health.hospitals.toLocaleString()} acute care hospitals, {health.beds.toLocaleString()} beds</div>
          {health.systems.length > 0 && (
            <>
              <div className="flow-title">Largest systems by beds</div>
              <TradeList list={health.systems.map((s) => ({ name: `${s.name} (${s.hospitals})`, value: s.beds }))} unit="beds" />
            </>
          )}
          {health.largest.length > 0 && (
            <>
              <div className="flow-title">Largest hospitals</div>
              <TradeList list={health.largest.map((h) => ({ name: h.name, value: h.beds }))} unit="beds" />
            </>
          )}
          <div className="muted small flow-note">CMS Provider of Services{health.period ? ` (${fmtPeriod(health.period, "quarterly")})` : ""}; system ownership from AHRQ's Compendium of U.S. Health Systems{health.systems_year ? ` (${health.systems_year})` : ""}. Count of hospitals in brackets.</div>
        </section>
      )}

      {trade && trade.total > 0 && (
        <section className="flows trade">
          <h3>Where imports come from{trade.period ? ` (12 months to ${fmtPeriod(trade.period, "monthly")})` : ""}</h3>
          <div className="flow-cols">
            {([["By country", trade.countries], ["By product", trade.products]] as const).map(([title, list]) => (
              <div key={title}>
                <div className="flow-title">{title}</div>
                <TradeList list={list} />
              </div>
            ))}
          </div>
          {trade.ports.length > 0 && (
            <>
              <div className="flow-title">Ports of entry</div>
              <TradeList list={trade.ports} />
            </>
          )}
          <div className="muted small flow-note">Census imports by port of entry, where goods clear customs (not always where they're used). Product groups are HS chapters.</div>
        </section>
      )}

      {place && scores && scores.size > 0 && (() => {
        const out = metrics.flatMap((m) => {
          const s = scores.get(m.metric_id)?.[primaryStat(m)];
          return s && m.metric_id !== current && (s.pct >= 90 || s.pct <= 10) ? [{ m, s }] : [];
        }).sort((a, b) => Math.abs(b.s.pct - 50) - Math.abs(a.s.pct - 50)).slice(0, 10);
        return (
          <section className="standout">
            <h3>Stands out</h3>
            {peers && <div className="muted small standout-note">Percentiles compare with {peers.label}. Growth is over {windowName(peers.years)} windows, following the map.</div>}
            {out.length === 0 ? <div className="muted small standout-note">Nothing in the top or bottom 10% of its peers.</div> : (
              <ul className="watch">
                {out.map(({ m, s }) => (
                  <li key={m.metric_id}>
                    <button className="watch-row standout-row" onClick={() => onPickMetric(m.metric_id)} title="Show on the map">
                      <div>
                        <div className="watch-name">{m.name}</div>
                        <div className="watch-sub">{statName(s)} · {fmtPeriod(s.end, m.frequency)}</div>
                      </div>
                      <div className="watch-val">{statValue(s, m)}</div>
                      <PctBar s={s} m={m} peers={peers?.label} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        );
      })()}

      {place && cmbs && cmbs.summary.properties > 0 && (
        <section className="flows cmbs-here">
          <h3>CMBS loans here</h3>
          <div className="cmbs-here-row">
            <div><b>{cmbs.summary.properties.toLocaleString()}</b><span className="muted small">properties</span></div>
            <div><b>{fmtValue(cmbs.summary.balance, "usd", true)}</b><span className="muted small">balance</span></div>
            <div><b>{fmtValue(cmbs.summary.maturing_12m, "usd", true)}</b><span className="muted small">matures in 12 months</span></div>
            <div><b>{fmtValue(cmbs.summary.dq, "usd", true)}</b><span className="muted small">30+ days late</span></div>
          </div>
          {onCmbs && <button className="linkish" onClick={onCmbs}>See the loans →</button>}
        </section>
      )}

      {place && groups.map(({ role, items }) => items.length > 0 && (
        <section key={role}>
          <h3>{ROLE_TITLES[role]}</h3>
          <ul className="watch">
            {items.map((m) => {
              const pts = place.series[m.metric_id];
              const last = pts[pts.length - 1];
              const ch = windowChange(pts, m, window);
              const u = usOf(m);
              return (
                <li key={m.metric_id}>
                  <button className="watch-row" onClick={() => onPickMetric(m.metric_id)} title="Show on the map">
                    <div>
                      <div className="watch-name">{m.name}{isOverlayCalc(m.metric_id) && <> <span className="excl" title={CALC_TIP}>Overlay Calc</span></>}</div>
                      <div className="watch-sub">{m.source} · {fmtPeriod(last[0], m.frequency)}</div>
                    </div>
                    <Spark pts={pts} />
                    <div>
                      <div className="watch-val">{fmtValue(last[1], m.unit, true)}</div>
                      {ch && <div className={"watch-ch " + sideClass(ch[1])}>{ch[0]}</div>}
                      {u && <div className="watch-us">US {u.ch ? u.ch[0] : fmtValue(u.last[1], m.unit, true)}</div>}
                      {(() => { const sc = scores?.get(m.metric_id)?.[primaryStat(m)]; return sc ? <PctBar s={sc} m={m} peers={peers?.label} /> : null; })()}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
      {place && !curPts && groups.every((g) => g.items.length === 0) && <div className="muted pad">No data for this place yet.</div>}
    </aside>
  );
}

function TradeList({ list, unit = "usd" }: { list: TradeItem[]; unit?: "usd" | "beds" }) {
  const max = list[0]?.value || 1;
  return (
    <ol className="flow-list">
      {list.slice(0, 6).map((t) => (
        <li key={(t.code ?? "") + t.name}>
          <span className="trow" title={t.name}>
            <span className="fname">{tidy(t.name)}</span>
            <span className="fnum">{unit === "beds" ? t.value.toLocaleString() : fmtValue(t.value, "usd", true)}</span>
            <i className="fbar up" style={{ width: `${(100 * t.value) / max}%` }} />
          </span>
        </li>
      ))}
    </ol>
  );
}

/** Census labels come in capitals ("ELECTRICAL MACHINERY"); show them in sentence case. */
function tidy(s: string): string {
  if (!s || s !== s.toUpperCase()) return s;
  const t = s.toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}
