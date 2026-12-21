import { Fragment, useEffect, useMemo, useState } from "react";
import type { Api, RentStudy, StudyInput, StudyMetro } from "./types";

const IC_MEANING = "Ranking accuracy (information coefficient, IC): the rank correlation across metros between the score at the start and what rents did next. 1 = perfect order, 0 = coin flip, negative = backwards.";

type View = "metros" | "backtest" | "layers";
type SortKey = "score_pct" | "name" | "pop" | "realized_1y" | StudyInput;

const REGIONS: Record<string, string> = { NE: "Northeast", MW: "Midwest", S: "South", W: "West" };
const COLS: { k: StudyInput; label: string; tip: string }[] = [
  { k: "rent_g1", label: "Rent 12m", tip: "Zillow rent index, change over the last 12 months (pushes the score up)" },
  { k: "permits5_3y_per_1k", label: "Apt permits", tip: "Permits for 5+ unit buildings over 3 years, per 1,000 people (pushes the score down)" },
  { k: "listings_yoy", label: "Listings yoy", tip: "For-sale listings vs a year ago, Realtor.com (pushes the score down)" },
  { k: "pc_income", label: "Income / person", tip: "Personal income per person, BEA (pushes the score down)" },
  { k: "age_25_44_share", label: "Age 25-44", tip: "Share of residents aged 25 to 44 (pushes the score down)" },
];

const logPct = (v: number | null | undefined, d = 1) => (v == null ? "–" : `${(100 * (Math.exp(v) - 1)).toFixed(d)}%`);
const pct = (v: number | null | undefined, d = 1) => (v == null ? "–" : `${(100 * v).toFixed(d)}%`);
const sgn = (v: number | null | undefined, d = 1) => (v == null ? "–" : `${v >= 0 ? "+" : "−"}${Math.abs(100 * v).toFixed(d)}%`);
const ic = (v: number | null | undefined) => (v == null ? "–" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}`);
const fmtInput = (k: StudyInput, v: number | null) => v == null ? "–"
  : k === "rent_g1" ? logPct(v) : k === "listings_yoy" ? sgn(v, 0) : k === "pc_income" ? `$${Math.round(v / 1000)}k`
  : k === "age_25_44_share" ? pct(v) : v.toFixed(1);
const popFmt = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : `${Math.round(n / 1e3)}k`);

/** A bar from -1..1 (IC) or 0..100 (percentile) */
function Bar({ v, min = -1, max = 1 }: { v: number | null; min?: number; max?: number }) {
  if (v == null) return <span className="muted">–</span>;
  const z = ((0 - min) / (max - min)) * 100, x = ((v - min) / (max - min)) * 100;
  const left = Math.min(z, x), w = Math.abs(x - z);
  return (
    <span className="gbar"><span className="track">
      {min < 0 && <span className="zero" style={{ left: `${z}%` }} />}
      <i style={{ left: `${left}%`, width: `${Math.max(w, 1)}%`, background: v >= 0 ? "var(--accent)" : "var(--down)" }} />
    </span></span>
  );
}

function Metros({ d }: { d: RentStudy }) {
  const [rid, setRid] = useState(d.readings[0]?.id);
  const [region, setRegion] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: "score_pct", desc: true });
  const [open, setOpen] = useState<string | null>(null);
  const reading = d.readings.find((r) => r.id === rid) ?? d.readings[0];
  const hasRealized = reading.metros.some((m) => m.realized_1y != null);
  const quint = Object.fromEntries(d.quintiles.map((x) => [x.q, x]));

  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const val = (m: StudyMetro): number | string | null => sort.k === "name" ? m.name : sort.k === "pop" ? m.pop
      : sort.k === "score_pct" ? m.score_pct : sort.k === "realized_1y" ? m.realized_1y : m.inputs[sort.k];
    return reading.metros.filter((m) => (!region || m.region === region) && (!ql || m.name.toLowerCase().includes(ql)))
      .sort((a, b) => {
        const x = val(a), y = val(b);
        if (x == null) return 1;
        if (y == null) return -1;
        return (x < y ? -1 : x > y ? 1 : 0) * (sort.desc ? -1 : 1);
      });
  }, [reading, region, q, sort]);

  const th = (k: SortKey, label: string, cls = "num", tip?: string) => (
    <th className={cls} title={tip} onClick={() => setSort((s) => ({ k, desc: s.k === k ? !s.desc : k !== "name" }))}>
      {label}{sort.k === k ? (sort.desc ? " ↓" : " ↑") : ""}
    </th>
  );

  return (
    <>
      <div className="proj-controls">
        {d.readings.length > 1 && (
          <div className="seg">
            {d.readings.map((r) => <button key={r.id} className={r.id === reading.id ? "on" : ""} onClick={() => setRid(r.id)}>{r.label}</button>)}
          </div>
        )}
        <div className="seg">
          <button className={!region ? "on" : ""} onClick={() => setRegion("")}>All regions</button>
          {Object.entries(REGIONS).map(([k, v]) => <button key={k} className={region === k ? "on" : ""} onClick={() => setRegion(k)}>{v}</button>)}
        </div>
        <input className="input" placeholder="Find a metro" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="muted small proj-note">{reading.note} Read the score as a supply-risk filter: a high score mostly means momentum without a wave of new supply behind it. "Vs median metro" is what metros in the same score fifth did on average over the next 3 years, per year, relative to the median metro ({d.summary.years} backtest).</div>
      <div className="table-wrap">
        <table>
          <thead><tr>
            <th className="rank">#</th>
            {th("name", "Metro", "")}
            {th("score_pct", "Score", "num", "Percentile of the score among these metros (100 = strongest momentum with the least supply risk)")}
            <th className="num" title="Average annual rent growth vs the median metro for metros in this score fifth, 2016-2023 starts">Vs median metro</th>
            {COLS.map((c) => <Fragment key={c.k}>{th(c.k, c.label, "num", c.tip)}</Fragment>)}
            <th title="Top fifth of these metros on apartment permits or on for-sale listings growth: new supply that has tended to cap rents">Supply risk</th>
            {hasRealized && th("realized_1y", "Next 12m actual", "num", "What rents actually did in the 12 months after this reading (Zillow)")}
            {th("pop", "Pop.", "num")}
          </tr></thead>
          <tbody>
            {rows.map((m, i) => {
              const qq = quint[m.quintile];
              return (
                <Fragment key={m.cbsa}>
                  <tr className={open === m.cbsa ? "sel" : ""} onClick={() => setOpen(open === m.cbsa ? null : m.cbsa)}>
                    <td className="rank">{i + 1}</td>
                    <td className="place">{m.name}</td>
                    <td className="num"><span className="gbar"><Bar v={m.score_pct} min={0} max={100} /><span className="pct">{m.score_pct}</span></span></td>
                    <td className="num">{sgn(m.expected_rel)}<span className="muted"> /yr</span></td>
                    {COLS.map((c) => (
                      <td key={c.k} className="num">{fmtInput(c.k, m.inputs[c.k])}
                        {m.inputs_pct[c.k] != null && <span className="muted proj-p"> p{m.inputs_pct[c.k]}</span>}</td>
                    ))}
                    <td>{(m.supply_risk ?? []).map((k) => <span key={k} className="tag warn" title={COLS.find((c) => c.k === k)?.tip}>{k === "listings_yoy" ? "Listings" : "Permits"}</span>)}</td>
                    {hasRealized && <td className="num">{logPct(m.realized_1y)}</td>}
                    <td className="num muted">{popFmt(m.pop)}</td>
                  </tr>
                  {open === m.cbsa && (
                    <tr className="proj-detail"><td />
                      <td colSpan={COLS.length + 5 + (hasRealized ? 1 : 0)}>
                        <div className="small">
                          Score fifth {m.quintile} of 5. In the backtest, metros in this fifth grew rents {sgn(qq?.rel_per_year)} a year vs the median metro
                          (worst start year {sgn(qq?.worst_year)}, best {sgn(qq?.best_year)}; beat the median in {Math.round(100 * (qq?.years_above_median ?? 0))}% of years).
                          {m.momentum_pct != null && <> On rent momentum alone it would rank in the {m.momentum_pct}th percentile.</>}
                          {m.absorption != null && <> Net absorption proxy {sgn(m.absorption)} of the housing stock over 3 years (population-implied households minus permits).</>}
                          {" "}<span className="muted">p = percentile among these metros on that input.</span>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Backtest({ d }: { d: RentStudy }) {
  const [h, setH] = useState<"3y" | "1y">("3y");
  const one = h === "1y" && d.backtest_1y && d.summary_1y;
  const s = one ? d.summary_1y! : d.summary;
  const rows = one ? d.backtest_1y! : d.backtest;
  const quint = one && d.quintiles_1y ? d.quintiles_1y : d.quintiles;
  const ab = d.absorption_test?.[h];
  const horizon = h === "1y" ? "next 12 months" : "next 3 years";
  return (
    <div className="ideas-body proj-doc">
      <p className="small"><b>How to read this.</b> {d.ic_meaning ?? IC_MEANING}</p>
      {d.backtest_1y && (
        <div className="seg">
          <button className={h === "3y" ? "on" : ""} onClick={() => setH("3y")}>Next 3 years (overlapping windows)</button>
          <button className={h === "1y" ? "on" : ""} onClick={() => setH("1y")}>Next 12 months (separate windows)</button>
        </div>
      )}
      <div className="proj-cards">
        <div className="proj-card"><div className="eyebrow">Score (equal weights)</div><b>{ic(s.score_ic)}</b><div className="muted small">average ranking accuracy, {s.years}; worst year {ic(s.score_worst)}</div></div>
        <div className="proj-card"><div className="eyebrow">Rent momentum alone</div><b>{ic(s.momentum_ic)}</b><div className="muted small">average; worst year {ic(s.momentum_worst)}</div></div>
        {s.fitted_ic != null && <div className="proj-card"><div className="eyebrow">First proposal (fitted weights)</div><b>{ic(s.fitted_ic)}</b><div className="muted small">average; worst year {ic(s.fitted_worst)}. Flattered: weights picked after seeing results</div></div>}
      </div>
      {s.beats_momentum != null && (
        <p className="small muted">The score beat momentum in {s.beats_momentum} of {s.n} start years.
          {h === "1y" ? " Each 12-month window is separate, so this is the fairer test; the score has no average edge here. What it buys is milder bad years." : " The 3-year windows overlap, so neighbouring years are not independent, and most of the gap comes from 2021-22 starts."}</p>
      )}
      <h3>By start year</h3>
      <table className="proj-tbl">
        <thead><tr><th>Start (December)</th><th className="num">Metros</th><th className="num">Score</th><th /><th className="num">Momentum</th><th /><th className="num">Median metro, {horizon}</th></tr></thead>
        <tbody>{rows.map((y) => (
          <tr key={y.year}><td>{y.year}</td><td className="num">{y.metros}</td>
            <td className="num">{ic(y.score_ic)}</td><td><Bar v={y.score_ic} /></td>
            <td className="num">{ic(y.momentum_ic)}</td><td><Bar v={y.momentum_ic} /></td>
            <td className="num">{logPct(y.median ?? y.median_3y)}</td></tr>
        ))}</tbody>
      </table>
      <h3>What each fifth of the score went on to do</h3>
      <table className="proj-tbl">
        <thead><tr><th>Score fifth</th><th className="num">Vs median metro, per year</th><th className="num">Worst start year</th><th className="num">Best start year</th><th className="num">Years above median</th></tr></thead>
        <tbody>{[...quint].reverse().map((x) => (
          <tr key={x.q}><td>{x.q === 5 ? "5 (top)" : x.q === 1 ? "1 (bottom)" : x.q}</td><td className="num">{sgn(x.rel_per_year)}</td>
            <td className="num">{sgn(x.worst_year)}</td><td className="num">{sgn(x.best_year)}</td><td className="num">{Math.round(100 * x.years_above_median)}%</td></tr>
        ))}</tbody>
      </table>
      {ab && (
        <>
          <h3>Net absorption test</h3>
          <p className="small">Gemini asked whether demand net of new supply does better than either alone. Proxy: households implied by 3 years of
            population growth (people / 2.5) minus 3 years of permits, as a share of the housing stock. Real absorption (occupied units) needs paid data.</p>
          <table className="proj-tbl">
            <thead><tr><th>Measure, {horizon}</th><th className="num">Average ranking accuracy</th><th className="num">Worst year</th></tr></thead>
            <tbody>
              <tr><td>Population growth alone</td><td className="num">{ic(ab.pop_growth_ic)}</td><td className="num">{ic(ab.pop_growth_worst)}</td></tr>
              <tr><td>Net absorption proxy</td><td className="num">{ic(ab.absorption_ic)}</td><td className="num">{ic(ab.absorption_worst)}</td></tr>
              <tr><td>Score (5 inputs)</td><td className="num">{ic(ab.score_ic)}</td><td className="num">–</td></tr>
              <tr><td>Score plus absorption as a 6th input</td><td className="num">{ic(ab.score_plus_absorption_ic)}</td><td className="num">{ic(ab.score_plus_absorption_worst)}</td></tr>
            </tbody>
          </table>
          <p className="small muted">Netting supply out of demand fixes the sign flip that broke population growth after 2021 (positive in {ab.absorption_positive} of {ab.n} years).
            Adding it to the score helps in this backtest, but that is another choice made after seeing the data, so it is not in the score yet.</p>
        </>
      )}
      <h3>The score</h3>
      <table className="proj-tbl">
        <thead><tr><th>Input</th><th className="num">Weight</th><th className="num">First proposal</th></tr></thead>
        <tbody>{d.weights.map((w) => <tr key={w.id}><td>{w.name}</td><td className="num">{w.weight > 0 ? "+" : "−"}{Math.round(Math.abs(w.weight) * 100)}%</td>
          <td className="num muted">{w.fitted == null ? "–" : `${w.fitted > 0 ? "+" : "−"}${Math.round(Math.abs(w.fitted) * 100)}%`}</td></tr>)}</tbody>
      </table>
      <p className="small muted">Each input is turned into a percentile rank among the metros that year, then weighted and added. Target: {d.target}. {d.universe}.</p>
      <h3>Read before using</h3>
      <ul className="small proj-caveats">{d.caveats.map((c) => <li key={c}>{c}</li>)}</ul>
    </div>
  );
}

function Layers({ d }: { d: RentStudy }) {
  const layers = [...d.layers].sort((a, b) => Math.abs(b.mean_ic) - Math.abs(a.mean_ic));
  const years = [...new Set(d.flips.flatMap((f) => f.by_year.map((y) => y.year)))].sort();
  return (
    <div className="ideas-body proj-doc">
      <p className="small muted">Each layer on its own: its average ranking accuracy (information coefficient, IC: 1 = perfect order, 0 = coin flip, negative = backwards) against the next 3 years of metro rent growth, start years 2015-2023. Positive means higher values went with faster rent growth.</p>
      <table className="proj-tbl">
        <thead><tr><th>Layer</th><th>Group</th><th className="num">Ranking accuracy (IC)</th><th /><th className="num">Same sign</th><th className="num">Range</th></tr></thead>
        <tbody>{layers.map((l) => (
          <tr key={l.id}><td>{l.name}</td><td className="muted">{l.group}</td><td className="num">{ic(l.mean_ic)}</td><td><Bar v={l.mean_ic} min={-0.5} max={0.5} /></td>
            <td className="num">{Math.round(100 * l.same_sign_share)}%</td><td className="num muted">{ic(l.min_ic)} to {ic(l.max_ic)}</td></tr>
        ))}</tbody>
      </table>
      <h3>Demand layers flipped after 2021</h3>
      <p className="small muted">Growth in people and jobs pointed to faster rent growth for 2015-2020 starts, then to slower growth once the new supply they attracted was delivered.</p>
      <table className="proj-tbl">
        <thead><tr><th>Layer</th>{years.map((y) => <th key={y} className="num">{y}</th>)}</tr></thead>
        <tbody>{d.flips.map((f) => (
          <tr key={f.id}><td>{f.name}</td>{years.map((y) => {
            const v = f.by_year.find((x) => x.year === y)?.ic ?? null;
            return <td key={y} className={"num " + (v == null ? "" : v >= 0 ? "pos" : "neg")}>{ic(v)}</td>;
          })}</tr>
        ))}</tbody>
      </table>
    </div>
  );
}

/** Projections: the rent growth study's proposed score by metro, its backtest and how each layer predicted rents. */
export default function Projections({ api }: { api: Api }) {
  const [d, setD] = useState<RentStudy | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [view, setView] = useState<View>("metros");
  useEffect(() => {
    api.study("rent_growth").then((x) => (x ? setD(x) : setErr("The study hasn't been loaded yet. It arrives with the next data update.")))
      .catch((e) => setErr(String(e.message ?? e)));
  }, [api]);

  return (
    <div className="rankings projections">
      <div className="rank-toolbar">
        <div>
          <h2>Projections: expected rent growth</h2>
          <div className="muted small">
            Metros ranked by the rent growth study's score: recent rent momentum, minus new apartment supply, rising for-sale listings,
            high incomes and a young-adult-heavy population.
            {d && <> <span className="tag-parked">Parked</span> {d.status_note}</>}
          </div>
        </div>
        <div className="seg">
          <button className={view === "metros" ? "on" : ""} onClick={() => setView("metros")}>Metros</button>
          <button className={view === "backtest" ? "on" : ""} onClick={() => setView("backtest")}>Backtest</button>
          <button className={view === "layers" ? "on" : ""} onClick={() => setView("layers")}>What predicts rents</button>
        </div>
      </div>
      {err && <div className="ideas-body"><p className="muted">{err}</p></div>}
      {!d && !err && <div className="ideas-body"><p className="muted">Loading…</p></div>}
      {d && view === "metros" && <Metros d={d} />}
      {d && view === "backtest" && <Backtest d={d} />}
      {d && view === "layers" && <Layers d={d} />}
    </div>
  );
}
