import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { fmtPeriod, fmtValue } from "./format";
import { PctBar, Spark } from "./PlacePanel";
import { buildFacts, buildRows, COUNTY_METRICS, countyChange, periodOf, shortPlace, signed, STORY_METROS, unsourced, yearAgo, type OverviewData, type OverviewDoc, type StoryBlock } from "./overviewData";
import { clearJob, jobFor, onJobs, writeStory } from "./overviewWriter";
import type { Api, MarketNote, MarketOverview, MetroCounty, Metric, Place } from "./types";

interface Props {
  api: Api; geoId: string; metrics: Metric[]; us: Place | null;
  onClose: () => void; onPickMetric: (id: string) => void; onOpenPlace: (geoId: string) => void;
}

const PEERS = "metros with 250,000+ residents";
const day = (s: string) => {
  const [y, m, d] = s.slice(0, 10).split("-").map(Number);
  if (!m) return s;
  return new Date(Date.UTC(y, m - 1, d || 1)).toLocaleDateString("en-US", { month: "short", day: d ? "numeric" : undefined, year: "numeric", timeZone: "UTC" });
};
const sideClass = (n: number) => (n > 0 ? "up" : n < 0 ? "down" : "");

/** Story text: **bold**, {f:id} as the saved Overlay figure, [s:id] as a numbered link to its source */
function StoryText({ text, doc }: { text: string; doc: OverviewDoc }) {
  const nums = useMemo(() => new Map(doc.sources.map((s, i) => [s.id, i + 1])), [doc]);
  return <>{text.split(/(\*\*[^*]+\*\*|\{f:[^}\s]+\}|\[s:[^\]\s]+\])/g).map((p, i): ReactNode => {
    if (p.startsWith("**") && p.length > 4) return <b key={i}><StoryText text={p.slice(2, -2)} doc={doc} /></b>;
    if (p.startsWith("{f:")) {
      const f = doc.facts[p.slice(3, -1)];
      return f ? <span key={i} className="ov-fact" title={`${f.label}: ${f.text}\n${f.source}, ${f.period}`}>{f.text}</span> : null;
    }
    if (p.startsWith("[s:")) {
      const s = doc.sources.find((x) => x.id === p.slice(3, -1));
      if (!s) return null;
      const n = nums.get(s.id), tip = `${s.title}\n${s.publisher}, ${day(s.date)}`;
      return s.url ? <a key={i} className="ov-cite" href={s.url} target="_blank" rel="noreferrer" title={tip} aria-label={`Source ${n}: ${s.title}`}>{n}</a>
        : <span key={i} className="ov-cite" title={tip}>{n}</span>;
    }
    return p;
  })}</>;
}

function Blocks({ blocks, doc, plain = false }: { blocks: StoryBlock[]; doc: OverviewDoc; plain?: boolean }) {
  return <>{blocks.map((b, i) => (
    <div key={i} className={"ov-block " + b.kind}>
      {b.kind === "judgment" && !plain && <span className="ov-kind">Our view</span>}
      <p><StoryText text={b.text} doc={doc} />{unsourced(b) && <span className="tag held" title="This paragraph has no source attached">No source</span>}</p>
    </div>
  ))}</>;
}

// ---- Two small charts ----
const W = 460, H = 170, P = { l: 34, r: 58, t: 10, b: 20 };

/** 12-month change in asking rent, this metro against the US */
function RentChart({ place, us }: { place: Place; us: Place | null }) {
  const [hi, setHi] = useState<number | null>(null);
  const yoy = (pl: Place | null) => {
    const m = new Map(pl?.series["zori"] ?? []);
    return new Map([...m].flatMap(([p, v]) => { const a = m.get(`${Number(p.slice(0, 4)) - 1}${p.slice(4)}`); return a ? [[p, 100 * (v / a - 1)] as [string, number]] : []; }));
  };
  const a = useMemo(() => yoy(place), [place]), b = useMemo(() => yoy(us), [us]);
  const xs = [...a.keys()].sort();
  if (xs.length < 12) return null;
  const vals = [...a.values(), ...xs.flatMap((x) => b.get(x) ?? [])];
  const lo = Math.min(0, Math.floor(Math.min(...vals) / 5) * 5), top = Math.ceil(Math.max(...vals) / 5) * 5;
  const X = (i: number) => P.l + (i / (xs.length - 1)) * (W - P.l - P.r), Y = (v: number) => P.t + (1 - (v - lo) / (top - lo)) * (H - P.t - P.b);
  const path = (m: Map<string, number>) => xs.filter((x) => m.has(x)).map((x, i) => `${i ? "L" : "M"}${X(xs.indexOf(x)).toFixed(1)},${Y(m.get(x)!).toFixed(1)}`).join("");
  const end = xs[xs.length - 1], ya = Y(a.get(end)!), yb = b.has(end) ? Y(b.get(end)!) : null;
  const ticks = []; for (let t = lo; t <= top; t += 5) ticks.push(t);
  const years = xs.map((x, i) => [x, i] as const).filter(([x]) => x.slice(5, 7) === "01" && Number(x.slice(0, 4)) % 2 === 0);
  const sh = hi ?? null;
  return (
    <figure className="ov-chart">
      <figcaption><b>Rent growth over 12 months</b><span>Asking rent, all homes · Zillow ZORI · to {fmtPeriod(end, "monthly")}</span></figcaption>
      <div className="ov-plot">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="12-month rent growth, this metro and the United States"
          onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); const i = Math.round((((e.clientX - r.left) / r.width) * W - P.l) / (W - P.l - P.r) * (xs.length - 1)); setHi(Math.max(0, Math.min(xs.length - 1, i))); }}
          onPointerLeave={() => setHi(null)}>
          {ticks.map((t) => <g key={t}><line x1={P.l} x2={W - P.r} y1={Y(t)} y2={Y(t)} className={t === 0 ? "ov-zero" : "ov-grid"} /><text x={P.l - 6} y={Y(t) + 3.5} textAnchor="end">{t}%</text></g>)}
          {years.map(([x, i]) => <text key={x} x={X(i)} y={H - 5} textAnchor="middle">{x.slice(0, 4)}</text>)}
          {b.size > 0 && <path d={path(b)} className="ov-line us" />}
          <path d={path(a)} className="ov-line" />
          {sh != null && <line x1={X(sh)} x2={X(sh)} y1={P.t} y2={H - P.b} className="ov-cross" />}
          {sh != null && a.has(xs[sh]) && <circle cx={X(sh)} cy={Y(a.get(xs[sh])!)} r={4} className="ov-dot" />}
          {sh != null && b.has(xs[sh]) && <circle cx={X(sh)} cy={Y(b.get(xs[sh])!)} r={4} className="ov-dot us" />}
          <text x={W - P.r + 5} y={ya + 3.5} className="ov-end">{shortPlace(place.name).split("-")[0].split(" ").map((w) => w[0]).join("")} {a.get(end)!.toFixed(1)}%</text>
          {yb != null && <text x={W - P.r + 5} y={(Math.abs(yb - ya) < 12 ? ya + 12 * Math.sign(yb - ya || 1) : yb) + 3.5} className="ov-end us">US {b.get(end)!.toFixed(1)}%</text>}
        </svg>
        {sh != null && <div className="chart-tip" style={{ left: `${(X(sh) / W) * 100}%` }}>{fmtPeriod(xs[sh], "monthly")}: <b>{a.get(xs[sh])?.toFixed(1)}%</b>{b.has(xs[sh]) && <> · US {b.get(xs[sh])!.toFixed(1)}%</>}</div>}
      </div>
      <div className="ov-legend"><span><i />{shortPlace(place.name)}</span><span><i className="us" />United States</span></div>
    </figure>
  );
}

/** Apartment units permitted each year */
function PermitChart({ place }: { place: Place }) {
  const [hi, setHi] = useState<number | null>(null);
  const pts = (place.series["permits_units_5plus"] ?? []).slice(-16);
  if (pts.length < 5) return null;
  const top = Math.max(...pts.map((p) => p[1]), 1), step = (W - P.l - 8) / pts.length;
  const Y = (v: number) => P.t + 8 + (1 - v / top) * (H - P.t - P.b - 8);
  const best = pts.reduce((a, p, i) => (p[1] > pts[a][1] ? i : a), 0);
  return (
    <figure className="ov-chart">
      <figcaption><b>Apartment units permitted a year</b><span>Buildings with 5+ units · Census Building Permits Survey · to {pts[pts.length - 1][0].slice(0, 4)}</span></figcaption>
      <div className="ov-plot">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Apartment units permitted by year" onPointerLeave={() => setHi(null)}>
          <line x1={P.l} x2={W - 8} y1={H - P.b} y2={H - P.b} className="ov-zero" />
          {pts.map((p, i) => {
            const x = P.l + i * step + 1.5, w = step - 3, y = Y(p[1]), h = H - P.b - y, r = Math.min(4, h);
            return (
              <g key={p[0]} onPointerEnter={() => setHi(i)}>
                <rect x={P.l + i * step} y={P.t} width={step} height={H - P.t - P.b} fill="transparent" />
                <path className={"ov-bar" + (hi === i ? " on" : "")} d={`M${x},${H - P.b}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${H - P.b}Z`} />
                {(i === best || i === pts.length - 1) && <text x={x + w / 2} y={y - 5} textAnchor="middle" className="ov-end">{Math.round(p[1]).toLocaleString()}</text>}
                {i % 3 === (pts.length - 1) % 3 && <text x={x + w / 2} y={H - 5} textAnchor="middle">{p[0].slice(0, 4)}</text>}
              </g>
            );
          })}
        </svg>
        {hi != null && <div className="chart-tip" style={{ left: `${((P.l + (hi + 0.5) * step) / W) * 100}%` }}>{pts[hi][0].slice(0, 4)}: <b>{Math.round(pts[hi][1]).toLocaleString()}</b> units</div>}
      </div>
    </figure>
  );
}

function Counties({ rows, metrics, onOpen }: { rows: MetroCounty[]; metrics: Metric[]; onOpen: (g: string) => void }) {
  const [all, setAll] = useState(false);
  const cols = COUNTY_METRICS.filter((id) => rows.some((r) => r.vals[id])).map((id) => metrics.find((m) => m.metric_id === id)).filter((m): m is Metric => !!m);
  if (!rows.length || !cols.length) return null;
  const HEAD: Record<string, string> = { pop_total: "Residents", zori: "Rent", zhvi: "Home value", permits_units_5plus: "Apt. permits", qcew_employment: "Jobs", laus_unemployment_rate: "Unemployment", acs_renter_share: "Renters", acs_median_hh_income: "Income" };
  const shown = all ? rows : rows.slice(0, 8);
  return (
    <div className="ov-card">
      <h3>City by city</h3>
      <div className="ov-scroll"><table className="ov-table">
        <thead><tr><th>Place</th>{cols.map((m) => <th key={m.metric_id} className="num" title={`${m.name} · ${m.source}`}>{HEAD[m.metric_id]}</th>)}</tr></thead>
        <tbody>{shown.map((r) => (
          <tr key={r.geo_id} onClick={() => onOpen(r.geo_id)}>
            <td className="place">{shortPlace(r.name)}</td>
            {cols.map((m) => {
              const v = r.vals[m.metric_id], ch = ["zori", "zhvi", "qcew_employment"].includes(m.metric_id) ? countyChange(v) : null;
              return <td key={m.metric_id} className="num" title={v ? periodOf(m, v[0]) : undefined}>{v ? fmtValue(v[1], m.unit) : "–"}
                {ch != null && <small className={sideClass(ch)}>{signed(ch)}%</small>}</td>;
            })}
          </tr>))}</tbody>
      </table></div>
      <div className="ov-foot">Small figures are the change over 1 year. {cols.map((m) => { const v = rows.map((r) => r.vals[m.metric_id]).find(Boolean); return v ? `${HEAD[m.metric_id]}: ${m.source}, ${periodOf(m, v[0])}` : ""; }).filter(Boolean).join(" · ")}.</div>
      {rows.length > 8 && <button className="btn small-btn" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${rows.length}`}</button>}
    </div>
  );
}

function Notes({ api, geoId, notes, onChange }: { api: Api; geoId: string; notes: MarketNote[]; onChange: (n: MarketNote[]) => void }) {
  const [text, setText] = useState(""), [err, setErr] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<number | null>(null);
  async function add() {
    if (!text.trim()) return;
    setBusy(true); setErr(null);
    try { onChange([await api.saveNote(geoId, text.trim()), ...notes]); setText(""); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    setBusy(false);
  }
  async function remove(id: number) {
    try { await api.deleteNote(id); onChange(notes.filter((n) => n.id !== id)); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    setAsking(null);
  }
  return (
    <section id="ov-notes" className="ov-sec">
      <h2>Your notes</h2>
      <p className="ov-lead">What brokers, operators and your own visits tell you. Only you can see these. The next refresh of the story reads them and cites them as your notes.</p>
      <textarea className="input ov-note-in" rows={3} maxLength={4000} value={text} onChange={(e) => setText(e.target.value)} placeholder="Example: broker says Ghent B-class is trading at 5.75 caps" aria-label="New note" />
      <div className="row gap"><button className="btn primary" disabled={busy || !text.trim()} onClick={add}>Save note</button>{err && <span className="error">{err}</span>}</div>
      {notes.map((n) => (
        <div key={n.id} className="ov-note"><div className="muted small">{day(n.created_at)}</div><div className="ov-note-body">{n.body}</div>
          {asking === n.id ? <span className="row gap"><button className="btn small-btn" onClick={() => remove(n.id)}>Delete for good</button><button className="btn small-btn" onClick={() => setAsking(null)}>Keep</button></span>
            : <button className="link small" onClick={() => setAsking(n.id)}>Delete</button>}</div>))}
    </section>
  );
}

const EFFECT = { helps: "Helps owners", hurts: "Hurts owners", mixed: "Cuts both ways" } as const;

export default function Overview({ api, geoId, metrics, us, onClose, onPickMetric, onOpenPlace }: Props) {
  const [data, setData] = useState<OverviewData | null>(null);
  const [story, setStory] = useState<MarketOverview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [, tick] = useState(0);
  const [cat, setCat] = useState<string | null>(null);
  const top = useRef<HTMLDivElement>(null);
  const job = jobFor(geoId);

  useEffect(() => {
    let live = true;
    const soft = <T,>(p: Promise<T>, d: T) => p.catch(() => d);
    Promise.all([api.place(geoId), us ? Promise.resolve(us) : soft(api.place("nation:US"), null), soft(api.peerDist("cbsa", 1), null), soft(api.peerDist("cbsa", 5), null),
      soft(api.marketCycle(), null), soft(api.metroCounties(geoId, COUNTY_METRICS), [])])
      .then(([place, nation, peers1, peers5, cycle, counties]) => {
        if (!live) return;
        if (!place) setErr("This metro isn't in Overlay yet.");
        else setData({ place, us: nation, metrics, peers1, peers5, cycle, counties });
      }).catch((e) => live && setErr(String(e.message ?? e)));
    return () => { live = false; };
  }, [api, geoId, metrics, us]);
  const load = (v?: number) => api.marketOverview(geoId, v).then(setStory).catch(() => setStory({ private: false, story: null, versions: [], notes: [] }));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [geoId]);
  useEffect(() => onJobs(() => { tick((x) => x + 1); if (jobFor(geoId)?.done) load(); }), [geoId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!job || job.done || job.error) return; const t = setInterval(() => tick((x) => x + 1), 1000); return () => clearInterval(t); }, [job]);

  const groups = useMemo(() => (data ? buildRows(data) : []), [data]);
  const facts = useMemo(() => (data ? buildFacts(data) : {}), [data]);
  if (err) return <div className="ov"><div className="ov-in"><div className="error">{err}</div><button className="btn" onClick={onClose}>Close</button></div></div>;
  if (!data) return <div className="ov"><div className="ov-in muted">Loading…</div></div>;

  const { place } = data, doc = story?.story?.doc ?? null;
  const running = !!job && !job.done && !job.error;
  const moved = doc ? Object.entries(doc.facts).filter(([id, f]) => facts[id] && facts[id].period !== f.period).length : 0;
  const cats = doc ? [...new Set(doc.news.map((n) => n.category))] : [];
  const cyc = data.cycle?.rows.find((r) => r.geo_id === geoId);
  const jobs = place.series["ces_payroll_jobs"], mig = place.series["pop_net_domestic_mig"], migM = metrics.find((m) => m.metric_id === "pop_net_domestic_mig");
  const jobsAgo = jobs ? yearAgo(jobs) : null;
  const tiles = [
    facts["zori_mf"] && ["Apartment rent", facts["zori_mf"].text, facts["zori_mf.chg"] && `${facts["zori_mf.chg"].text} in 12 months`, facts["zori_mf"].period],
    cyc?.pipeline_pct != null && ["Apartment pipeline", facts["cycle.pipeline_pct"].text, "of all homes", facts["cycle.pipeline_pct.rank"]?.text],
    cyc?.gross_yield != null && ["Gross rental yield", facts["cycle.gross_yield"].text, "not a cap rate", facts["cycle.gross_yield.rank"]?.text],
    facts["zhvi"] && ["Typical home", facts["zhvi"].text, facts["zhvi.chg"] && `${facts["zhvi.chg"].text} in 12 months`, facts["zhvi"].period],
    jobs && jobsAgo && ["Payroll jobs", fmtValue(jobs[jobs.length - 1][1], "jobs"), `${signed(100 * (jobs[jobs.length - 1][1] / jobsAgo - 1))}% in 12 months`, facts["ces_payroll_jobs"]?.period],
    mig && migM && ["Net moves from the rest of the US", fmtValue(mig[mig.length - 1][1], "people"), "people", periodOf(migM, mig[mig.length - 1][0])],
  ].filter(Boolean) as string[][];
  const go = (id: string) => top.current?.querySelector(`#${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  const canWrite = !!story && !story.private && STORY_METROS.has(geoId);
  const start = () => writeStory(api, geoId, place.name, facts, story?.notes ?? []);
  const secs = job ? Math.round((Date.now() - job.started) / 1000) : 0;

  const writer = canWrite && (
    <div className="ov-writer">
      {running ? <div role="status"><b>{job.step}…</b> {Math.floor(secs / 60)}:{String(secs % 60).padStart(2, "0")}{job.searches > 0 && ` · ${job.searches} searches`}. Keep this window open; you can use other tabs in Overlay.</div>
        : <>
          <button className="btn" onClick={start} disabled={api.demo}>{doc ? "Refresh the story" : "Write the story"}</button>
          <span className="muted small">{doc?.cost_usd != null ? `The last one cost $${doc.cost_usd.toFixed(2)}.` : "Estimated $1 to $3 on your Claude key; the real cost shows here after the first run."} Takes a few minutes. Earlier versions are kept.</span>
        </>}
      {job?.error && <div className="error">{job.error} <button className="link" onClick={() => clearJob(geoId)}>Dismiss</button></div>}
      {job?.done && <div className="small">Saved. It cost ${job.cost.toFixed(2)}.{job.dropped ? ` ${job.dropped} source${job.dropped > 1 ? "s" : ""} couldn't be matched to a page Claude opened, so ${job.dropped > 1 ? "they were" : "it was"} removed.` : ""}</div>}
    </div>
  );

  return (
    <div className="ov" ref={top}>
      <div className="ov-in">
        <header className="ov-head">
          <div><div className="eyebrow">Market overview</div><h1>{place.name}</h1></div>
          <button className="icon-btn" onClick={onClose} aria-label="Close market overview">✕</button>
        </header>
        {doc && <div className="ov-headline"><span className="ov-kind">Our view</span><p className="ov-h"><StoryText text={doc.headline} doc={doc} /></p><p><StoryText text={doc.summary} doc={doc} /></p></div>}
        <div className="ov-tiles">{tiles.map(([k, v, a, b]) => <div key={k}><span>{k}</span><b>{v}</b><span>{a}</span><span className="muted">{b}</span></div>)}</div>
        <nav className="ov-nav" aria-label="On this page">
          <button onClick={() => go("ov-numbers")}>The numbers</button>
          {doc && <><button onClick={() => go("ov-news")}>What's happening</button><button onClick={() => go("ov-story")}>The story</button><button onClick={() => go("ov-bear")}>Bear case</button></>}
          {story && !story.private && <button onClick={() => go("ov-notes")}>Your notes</button>}
          {doc && <button onClick={() => go("ov-sources")}>Sources</button>}
        </nav>

        <section id="ov-numbers" className="ov-sec">
          <h2>The numbers</h2>
          <p className="ov-lead">Straight from Overlay's data, with no AI involved. The dot shows where this metro ranks among {data.peers1?.layers["pop_total"]?.[0]?.peers ?? ""} {PEERS}, from lowest (left) to highest (right). Yearly series use their 5-year trend, everything else 1 year.</p>
          <div className="ov-charts"><RentChart place={place} us={data.us} /><PermitChart place={place} /></div>
          <div className="ov-groups">{groups.map((g) => (
            <div key={g.title} className="ov-card">
              <h3>{g.title}</h3>
              {g.rows.map((r) => (
                <button key={r.id} className="ov-row" onClick={() => onPickMetric(r.id)} title={`${r.source}. Click to see it on the map.`}>
                  <span className="ov-name">{r.name}<small>{r.source} · {r.period}</small></span>
                  {r.id === "defense_mfg_jobs" ? <span /> : <Spark pts={r.points} />}
                  <span className="ov-val"><b>{r.value}</b>{r.change && <small className={sideClass(r.sign)}>{r.change}{r.changeLabel === "5 years" ? ", 5 yrs" : ""}</small>}{(r.us || r.usChange) && <small>US {[r.us, r.usChange].filter(Boolean).join(", ")}</small>}
                    {r.score && r.metric && <PctBar s={r.score} m={r.metric} peers={PEERS} />}</span>
                </button>))}
              {g.cycle.map((c) => (
                <div key={c.id} className="ov-row calc"><span className="ov-name">{c.name}<small>{c.source} · {c.period}</small></span><span />
                  <span className="ov-val"><b>{c.value}</b>{c.rank && <small>{c.rank}</small>}</span></div>))}
              {g.title === "Distress" && <div className="ov-foot">CMBS loan figures are left out: that data is being repaired and is incomplete.</div>}
            </div>))}
          </div>
          {!groups.some((g) => g.title === "Distress") && <div className="ov-foot">CMBS loan figures are left out: that data is being repaired and is incomplete.</div>}
          <Counties rows={data.counties} metrics={metrics} onOpen={onOpenPlace} />
        </section>

        {!story ? <div className="muted">Loading the story…</div> : story.private ? <div className="ov-empty">The written story and notes are private to Overlay's owner.</div>
          : !doc ? <div className="ov-empty">{canWrite ? "No story has been written for this metro yet." : "The written story is being tried on Virginia Beach-Norfolk first. It isn't switched on for this metro yet."}{writer}</div> : <>
            <section id="ov-news" className="ov-sec">
              <h2>What's happening</h2>
              <p className="ov-lead">Dated news, each item linked to where it came from. The colored label is our read of what it means for apartment owners.</p>
              {cats.length > 2 && <div className="ov-cats"><button className={cat == null ? "on" : ""} onClick={() => setCat(null)}>All</button>{cats.map((c) => <button key={c} className={cat === c ? "on" : ""} onClick={() => setCat(c)}>{c}</button>)}</div>}
              <ol className="ov-news">{doc.news.filter((n) => !cat || n.category === cat).map((n, i) => {
                const s = doc.sources.find((x) => x.id === n.source);
                return <li key={i}><time>{day(n.date)}</time><div><div className="ov-news-h"><b>{n.title}</b><span className={"ov-eff " + n.effect}>{EFFECT[n.effect]}</span></div>
                  <p><StoryText text={n.text} doc={doc} /></p>{s && <div className="small">{s.url ? <a href={s.url} target="_blank" rel="noreferrer">{s.publisher}</a> : s.publisher}</div>}</div></li>;
              })}</ol>
            </section>
            <section id="ov-story" className="ov-sec">
              <h2>The story</h2>
              <p className="ov-lead">Numbered links go to the source. Dotted figures come from Overlay; hover for the dataset and date. Shaded paragraphs marked "Our view" are opinion. Written {day(doc.written_at)} by {doc.written_by}.</p>
              {moved > 0 && <div className="ov-stale">{moved} of the {Object.keys(doc.facts).length} Overlay figures quoted here have newer readings above. Refresh to catch the story up.</div>}
              {doc.sections.map((s) => <div key={s.title} className="ov-part"><h3>{s.title}</h3><Blocks blocks={s.blocks} doc={doc} /></div>)}
            </section>
            <section id="ov-bear" className="ov-sec"><h2>The bear case</h2><Blocks blocks={doc.bear} doc={doc} /></section>
            <section className="ov-sec"><h2>What would change this view</h2><p className="ov-lead">Our view: the signals we would watch.</p><Blocks blocks={doc.change_view} doc={doc} plain /></section>
            <section className="ov-sec">{writer}
              {story.versions.length > 1 && <label className="small muted">Version <select value={story.story!.id} onChange={(e) => load(Number(e.target.value))}>{story.versions.map((v) => <option key={v.id} value={v.id}>{day(v.written_at)}{v.origin === "repo" ? " (hand-researched)" : ""}</option>)}</select></label>}
            </section>
          </>}

        {story && !story.private && <Notes api={api} geoId={geoId} notes={story.notes} onChange={(notes) => setStory({ ...story, notes })} />}
        {doc && <section id="ov-sources" className="ov-sec">
          <h2>Sources</h2>
          <ol className="ov-src">{doc.sources.map((s) => <li key={s.id}>{s.url ? <a href={s.url} target="_blank" rel="noreferrer">{s.title}</a> : s.title}<span className="muted"> · {s.publisher}, {day(s.date)}</span></li>)}</ol>
          <details><summary>Overlay figures quoted in the story ({Object.keys(doc.facts).length})</summary>
            <ul className="ov-src">{Object.entries(doc.facts).map(([id, f]) => <li key={id}>{f.label}: <b>{f.text}</b><span className="muted"> · {f.source}, {f.period}</span></li>)}</ul></details>
        </section>}
      </div>
    </div>
  );
}
