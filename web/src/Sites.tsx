// Sites tab: type an address, get a one-page market sheet for it. Rings of 3, 5 and 10 miles built from census
// tracts, points of interest nearby, and the county / metro / US numbers Overlay already loads. Facts only.
import { useEffect, useMemo, useRef, useState } from "react";
import * as maplibregl from "maplibre-gl";
import { fmtPeriod, fmtValue, ordinal } from "./format";
import { pctOf, primaryStat } from "./scorecard";
import type { Deal, Api, CmbsLoanList, GeoMatch, Metric, PeerDist, Place, PoiNear, Site } from "./types";

const RINGS = [3, 5, 10] as const;
const LIGHT = (import.meta.env.VITE_BASEMAP as string | undefined) ?? "https://tiles.openfreemap.org/styles/positron";
const SATELLITE = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";

export const POI_CATS: { id: string; label: string; color: string; countOnly?: boolean }[] = [
  { id: "grocery", label: "Grocery stores", color: "#2f8f5b" },
  { id: "bigbox", label: "Big-box stores", color: "#c2410c" },
  { id: "mall", label: "Shopping centers and malls", color: "#b45309" },
  { id: "dining", label: "Restaurants", color: "#9f1239", countOnly: true },
  { id: "coffee", label: "Coffee shops and cafes", color: "#7c4a1e", countOnly: true },
  { id: "hospital", label: "Hospitals", color: "#be123c" },
  { id: "college", label: "Colleges and universities", color: "#4338ca" },
  { id: "school", label: "K-12 schools", color: "#0e7490" },
  { id: "rail", label: "Rail and subway stations", color: "#334155" },
  { id: "airport", label: "Airports (scheduled flights)", color: "#0f172a" },
  { id: "park", label: "Parks", color: "#15803d" },
];
const CAT = Object.fromEntries(POI_CATS.map((c) => [c.id, c]));

// ---- small number helpers ----
const YEAR = 365.25 * 864e5;
type Pts = [string, number][];
const last = (p?: Pts) => (p && p.length ? p[p.length - 1] : null);
function ago(p: Pts | undefined, years: number): [string, number] | null {
  const l = last(p);
  if (!p || !l) return null;
  const t = Date.parse(l[0]) - years * YEAR;
  let best: [string, number] | null = null;
  for (const x of p) if (!best || Math.abs(Date.parse(x[0]) - t) < Math.abs(Date.parse(best[0]) - t)) best = x;
  return best && Math.abs(Date.parse(best[0]) - t) < 0.3 * YEAR * Math.max(1, years / 2) && best[0] !== l[0] ? best : null;
}
function cagr(p: Pts | undefined, years: number): number | null {
  const b = last(p), a = ago(p, years);
  if (!a || !b || a[1] <= 0 || b[1] <= 0) return null;
  return 100 * (Math.pow(b[1] / a[1], 1 / ((Date.parse(b[0]) - Date.parse(a[0])) / YEAR)) - 1);
}
const pct = (v: number | null | undefined, d = 1) => (v == null || !Number.isFinite(v) ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(d)}%`);
const share = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "–" : `${v.toFixed(1)}%`);
const num = (v: number | null | undefined) => fmtValue(v, "people", true);
const usd = (v: number | null | undefined) => fmtValue(v, "usd");
const mi = (v: number) => `${v < 10 ? v.toFixed(1) : Math.round(v)} mi`;
const year = (p: string | null | undefined) => (p ? p.slice(0, 4) : "");

/** First of several layers a place has (metros have monthly payroll jobs, counties only QCEW). */
function firstSeries(place: Place | null, ids: string[]): [string, Pts] | null {
  for (const id of ids) { const s = place?.series[id]; if (s && s.length) return [id, s]; }
  return null;
}

/** A ring of n points around (lat, lon), radius in miles, as a GeoJSON polygon ring */
function circle(lat: number, lon: number, miles: number, n = 96): [number, number][] {
  const out: [number, number][] = [];
  const dLat = miles / 69.0, dLon = miles / (69.0 * Math.cos((lat * Math.PI) / 180));
  for (let i = 0; i <= n; i++) {
    const a = (2 * Math.PI * i) / n;
    out.push([lon + dLon * Math.cos(a), lat + dLat * Math.sin(a)]);
  }
  return out;
}

interface Loaded {
  site: Site;
  tract: Place | null; county: Place | null; cbsa: Place | null; state: Place | null; us: Place | null;
  cmbs: CmbsLoanList | null;
  metroPeers: PeerDist | null;
  metrics: Metric[];
}

interface Props {
  api: Api;
  /** where to start (from the page link): "lat,lon" plus the label and tract the geocoder gave */
  at: { lat: number; lon: number; label: string; tract: string | null } | null;
  onAt: (at: { lat: number; lon: number; label: string; tract: string | null } | null) => void;
  /** start a deal record for this address (Deals tab) */
  onSaveDeal?: (d: Partial<Deal>) => void;
}

export default function Sites({ api, at, onAt, onSaveDeal }: Props) {
  const [q, setQ] = useState(at?.label ?? "");
  const [matches, setMatches] = useState<GeoMatch[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [data, setData] = useState<Loaded | null>(null);

  useEffect(() => {
    if (!at) { setData(null); return; }
    let live = true;
    setBusy(true); setErr(null);
    (async () => {
      const site = await api.site(at.lat, at.lon, at.tract);
      const get = (g: string | null) => (g ? api.place(g).catch(() => null) : Promise.resolve(null));
      const [tract, county, cbsa, state, us, cmbs, metroPeers, metrics] = await Promise.all([
        get(site.tract), get(site.county), get(site.cbsa), get(site.state), get("nation:US"),
        site.county ? api.cmbsLoans({ geo: site.county, ptype: "MF", months: null, maxDscr: null, status: null, limit: 8 }).catch(() => null) : null,
        site.cbsa ? api.peerDist("cbsa", 5).catch(() => null) : null,
        api.metrics().catch(() => [] as Metric[]),
      ]);
      if (live) setData({ site, tract, county, cbsa, state, us, cmbs, metroPeers, metrics });
    })().catch((e) => live && setErr(String(e.message ?? e))).finally(() => live && setBusy(false));
    return () => { live = false; };
  }, [api, at?.lat, at?.lon, at?.tract]);

  async function lookUp(e?: React.FormEvent) {
    e?.preventDefault();
    const text = q.trim();
    if (!text) return;
    const ll = text.match(/^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$/);
    if (ll) { pick({ label: text, lat: Number(ll[1]), lon: Number(ll[2]), tract: null, source: "coords" }); return; }
    setBusy(true); setErr(null); setMatches(null);
    try {
      const m = await api.geocode(text);
      if (!m.length) setErr("No match for that address. Try adding the city and state, or paste coordinates like 33.92, -84.34.");
      else if (m.length === 1) pick(m[0]);
      else setMatches(m);
    } catch (e2) { setErr(String((e2 as Error).message)); }
    finally { setBusy(false); }
  }
  function pick(m: GeoMatch) {
    setMatches(null);
    setQ(m.label);
    onAt({ lat: m.lat, lon: m.lon, label: m.label, tract: m.tract });
  }

  return (
    <div className="sites">
      <form className="sites-search noprint" onSubmit={lookUp}>
        <input className="input" placeholder="Street address, city, state (or lat, lon)" value={q} onChange={(e) => setQ(e.target.value)} autoFocus={!at} />
        <button className="btn primary" disabled={busy}>{busy ? "Looking up…" : "Get market sheet"}</button>
        {data && <button type="button" className="btn" onClick={() => window.print()}>Print or save PDF</button>}
        {data && onSaveDeal && at && (
          <button type="button" className="btn" onClick={() => {
            const parts = at.label.split(",").map((x) => x.trim());
            const st = parts.find((x) => /^[A-Z]{2}( \d{5})?$/.test(x))?.slice(0, 2) ?? null;
            onSaveDeal({ name: parts[0] || at.label, address: at.label, city: parts.length > 2 ? parts[1] : null, state: st,
              lat: data.site.lat, lon: data.site.lon, tract: data.site.tract?.split(":")[1] ?? at.tract, status: "screening" });
          }}>Save as deal</button>
        )}
        {matches && (
          <ul className="hits sites-hits">
            {matches.map((m, i) => <li key={i}><button type="button" onClick={() => pick(m)}><span>{m.label}</span><span className="muted small">{m.source === "census" ? "Census" : "OpenStreetMap"}</span></button></li>)}
          </ul>
        )}
      </form>
      {err && <div className="error sites-pad">{err}</div>}
      {!at && !err && <Intro />}
      {at && !data && !err && <div className="muted sites-pad">Building the sheet…</div>}
      {data && at && <Sheet d={data} label={at.label} onMove={(lat, lon) => onAt({ lat, lon, label: `Pin at ${lat.toFixed(5)}, ${lon.toFixed(5)}`, tract: null })} />}
    </div>
  );
}

function Intro() {
  return (
    <div className="sites-intro">
      <h2>Market sheet for any address</h2>
      <p className="muted">Type an address. Overlay finds its census tract, county and metro, then builds rings of 3, 5 and 10 miles
        from the census tracts whose centers fall inside them, lists points of interest nearby, and sets it all against the county,
        metro and US. Click the map afterwards to move the pin.</p>
      <p className="muted small">Sources: Census ACS 5-year (tracts), Census LODES jobs by workplace, Overture Maps places, OurAirports,
        Census population estimates, BLS, Zillow and SEC CMBS filings. Facts only; no scores or forecasts.</p>
    </div>
  );
}

// ---- the sheet ----
function Sheet({ d, label, onMove }: { d: Loaded; label: string; onMove: (lat: number, lon: number) => void }) {
  const { site } = d;
  const ring = (m: number) => site.rings.find((r) => r.miles === m);
  const rv = (m: number, id: string) => ring(m)?.values[id]?.value ?? null;
  const counts = useMemo(() => {
    const c: Record<string, number[]> = {};
    for (const [cat, flag, a, b, e] of site.poi_counts) {
      const add = (k: string) => { c[k] = c[k] ?? [0, 0, 0]; c[k][0] += a; c[k][1] += b; c[k][2] += e; };
      add(cat);
      if (flag) add(`${cat}:${flag}`);
      if (cat === "grocery" && flag) add("grocery:any-chain");
    }
    return c;
  }, [site]);
  const cnt = (k: string, i: number) => counts[k]?.[i] ?? 0;
  const metroPop = cagr(d.cbsa?.series.pop_total, 5);
  const jobs = firstSeries(d.cbsa ?? d.county, ["ces_payroll_jobs", "ces_nonfarm", "qcew_employment"]);
  const metroJobs = jobs ? cagr(jobs[1], 5) : null;
  const rent1 = cagr((d.cbsa ?? d.county)?.series.zori, 1);
  const where = [site.tract && (site.names[site.tract] ?? d.tract?.name)?.split(",")[0], site.county && site.names[site.county], site.cbsa && site.names[site.cbsa]].filter(Boolean).join(" · ");

  return (
    <div className="sheet-doc">
      <header className="ts-head">
        <div className="ts-title">
          <h1>{label}</h1>
          <div className="ts-sub">{where || "Location found"} · {site.lat.toFixed(5)}, {site.lon.toFixed(5)}</div>
        </div>
        <div className="ts-tiles">
          <Tile k="Population, 3 mi" v={num(rv(3, "acs_pop"))} />
          <Tile k="Median HH income, 3 mi" v={usd(rv(3, "acs_median_hh_income"))} />
          <Tile k="Median rent, 3 mi" v={usd(rv(3, "acs_median_gross_rent"))} />
          <Tile k="Jobs within 5 mi" v={num(rv(5, "lodes_jobs"))} />
          <Tile k="Metro population, 5-yr" v={metroPop == null ? "–" : `${pct(metroPop, 2)}/yr`} />
          <Tile k="Metro jobs, 5-yr" v={metroJobs == null ? "–" : `${pct(metroJobs, 2)}/yr`} />
          <Tile k={d.cbsa ? "Metro asking rent, 1-yr" : "County asking rent, 1-yr"} v={pct(rent1)} />
          <Tile k="Specialty grocers, 3 mi" v={String(cnt("grocery:premium", 0))} />
        </div>
      </header>

      <div className="ts-grid">
        <section className="ts-card ts-map-card">
          <div className="ts-card-h">Location<span className="muted small"> · rings at 3, 5 and 10 miles · click the map to move the pin</span></div>
          <SiteMap site={site} onMove={onMove} />
        </section>

        <section className="ts-card">
          <div className="ts-card-h">Around the site</div>
          <RingTable d={d} />
        </section>

        <section className="ts-card">
          <div className="ts-card-h">Points of interest</div>
          <PoiTable site={site} cnt={cnt} />
        </section>

        <section className="ts-card">
          <div className="ts-card-h">Market{d.cbsa ? `: ${site.names[d.cbsa.geo_id] ?? d.cbsa.name}` : ""}</div>
          <MarketTable d={d} />
        </section>

        <section className="ts-card">
          <div className="ts-card-h">Nearest schools</div>
          <Schools near={site.poi_near} />
          <div className="muted small ts-note">School ratings aren't loaded yet; these are the closest schools by straight-line distance, not
            necessarily the assigned ones.</div>
        </section>

        <section className="ts-card">
          <div className="ts-card-h">Multifamily CMBS loans in {site.county ? site.names[site.county] ?? "the county" : "the county"}</div>
          <Cmbs list={d.cmbs} />
        </section>
      </div>
      <Sources d={d} />
    </div>
  );
}

function Tile({ k, v }: { k: string; v: string }) {
  return <div className="ts-tile"><div className="ts-tile-k">{k}</div><div className="ts-tile-v">{v}</div></div>;
}

// ---- around the site: rings vs county, metro, US ----
function RingTable({ d }: { d: Loaded }) {
  const { site } = d;
  const v = (m: number, id: string) => site.rings.find((r) => r.miles === m)?.values[id] ?? null;
  const placeLast = (p: Place | null, id: string) => last(p?.series[id])?.[1] ?? null;
  const change = (m: number, id: string) => {
    const x = v(m, id);
    return x?.same_start && x.same_end != null ? 100 * (x.same_end / x.same_start - 1) : null;
  };
  const per = site.ring_periods;
  const span = (id: string) => (per[id]?.start && per[id]?.end && per[id].start !== per[id].end ? `${year(per[id].start)} to ${year(per[id].end)}` : "");
  type Row = { label: string; hint?: string; ring: (m: number) => string; place?: (p: Place | null) => string };
  const ratio = (a: number | null, b: number | null) => (a != null && b ? a / b : null);
  const rentInc = (r: number | null, i: number | null) => (r != null && i ? (1200 * r) / i : null);
  const rows: Row[] = [
    { label: "Population", ring: (m) => num(v(m, "acs_pop")?.value), place: (p) => num(placeLast(p, "acs_pop")) },
    { label: "Population change", hint: span("acs_pop") + ", same tracts, total", ring: (m) => pct(change(m, "acs_pop")) },
    { label: "Median household income", hint: "tract medians weighted by population", ring: (m) => usd(v(m, "acs_median_hh_income")?.value), place: (p) => usd(placeLast(p, "acs_median_hh_income")) },
    { label: "Households earning $100k+", ring: (m) => share(v(m, "acs_hh_income_100k_plus_pct")?.value), place: (p) => share(placeLast(p, "acs_hh_income_100k_plus_pct")) },
    { label: "Median gross rent", ring: (m) => usd(v(m, "acs_median_gross_rent")?.value), place: (p) => usd(placeLast(p, "acs_median_gross_rent")) },
    { label: "Rent as % of income", hint: "median rent x 12 / median income", ring: (m) => share(rentInc(v(m, "acs_median_gross_rent")?.value ?? null, v(m, "acs_median_hh_income")?.value ?? null)),
      place: (p) => share(rentInc(placeLast(p, "acs_median_gross_rent"), placeLast(p, "acs_median_hh_income"))) },
    { label: "Median home value", ring: (m) => usd(v(m, "acs_median_home_value")?.value), place: (p) => usd(placeLast(p, "acs_median_home_value")) },
    { label: "Renter households", ring: (m) => share(v(m, "acs_renter_share")?.value), place: (p) => share(placeLast(p, "acs_renter_share")) },
    { label: "Bachelor's degree or higher", hint: "adults 25+", ring: (m) => share(v(m, "acs_bachelors_plus_pct")?.value), place: (p) => share(placeLast(p, "acs_bachelors_plus_pct")) },
    { label: "Median age", ring: (m) => fmtValue(v(m, "acs_median_age")?.value, "years"), place: (p) => fmtValue(placeLast(p, "acs_median_age"), "years") },
    { label: "Jobs located here", hint: "by workplace", ring: (m) => num(v(m, "lodes_jobs")?.value), place: (p) => num(placeLast(p, "lodes_jobs")) },
    { label: "Jobs change", hint: span("lodes_jobs") + ", same tracts, total", ring: (m) => pct(change(m, "lodes_jobs")) },
    { label: "Office-sector jobs", hint: "information, finance, real estate, professional, management", ring: (m) => num(v(m, "lodes_office_jobs")?.value), place: (p) => num(placeLast(p, "lodes_office_jobs")) },
    { label: "Jobs per resident", ring: (m) => fmtValue(ratio(v(m, "lodes_jobs")?.value ?? null, v(m, "acs_pop")?.value ?? null), "ratio") },
  ];
  const cols: [string, Place | null][] = [["County", d.county], ["Metro", d.cbsa], ["US", d.us]];
  // some states post a LODES year late; their tracts then show their latest earlier year
  const jobsEnd = per.lodes_jobs?.end ? year(per.lodes_jobs.end) : null;
  const jobsOldest = site.rings.map((r) => r.values.lodes_jobs?.oldest).filter((x): x is string => !!x).sort()[0];
  const lag = jobsEnd && jobsOldest && year(jobsOldest) !== jobsEnd ? year(jobsOldest) : null;
  return (
    <>
    <table className="ts-table">
      <thead><tr><th />{RINGS.map((m) => <th key={m} className="num">{m} mi</th>)}{cols.map(([k]) => <th key={k} className="num cmp">{k}</th>)}</tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.label}>
            <td>{r.label}{r.hint && <div className="muted tiny">{r.hint}</div>}</td>
            {RINGS.map((m) => <td key={m} className="num">{r.ring(m)}</td>)}
            {cols.map(([k, p]) => <td key={k} className="num cmp">{r.place ? r.place(p) : ""}</td>)}
          </tr>
        ))}
        <tr className="muted tiny-row"><td>Census tracts counted</td>{RINGS.map((m) => <td key={m} className="num">{site.rings.find((r) => r.miles === m)?.tracts ?? 0}</td>)}<td colSpan={3} /></tr>
      </tbody>
    </table>
    {lag && <div className="muted small ts-note">Jobs for some tracts here are from {lag}: their state has not posted {jobsEnd} yet.</div>}
    </>
  );
}

// ---- points of interest ----
function PoiTable({ site, cnt }: { site: Site; cnt: (k: string, i: number) => number }) {
  const near = (cat: string, n = 2, f?: (p: PoiNear) => boolean) => site.poi_near.filter((p) => p.cat === cat && (!f || f(p))).slice(0, n);
  const bigNames = Array.from(new Set(site.poi_near.filter((p) => p.cat === "bigbox").sort((a, b) => a.mi - b.mi).map((p) => p.flag)));
  const rows: { label: string; key: string; near?: PoiNear[]; sub?: boolean; color: string }[] = [];
  for (const c of POI_CATS) {
    if (c.id === "school") continue;
    const nearList = c.countOnly ? undefined : c.id === "grocery" ? near("grocery", 2, (p) => p.flag != null)
      : c.id === "bigbox" ? site.poi_near.filter((p) => p.cat === "bigbox").sort((a, b) => a.mi - b.mi).slice(0, 3) : near(c.id);
    rows.push({ label: c.label, key: c.id, near: nearList, color: c.color });
    if (c.id === "grocery") {
      rows.push({ label: "chain supermarkets", key: "grocery:any-chain", sub: true, color: c.color });
      rows.push({ label: "specialty and premium", key: "grocery:premium", sub: true, color: c.color, near: near("grocery", 2, (p) => p.flag === "premium") });
    }
  }
  return (
    <>
      <table className="ts-table">
        <thead><tr><th />{RINGS.map((m) => <th key={m} className="num">{m} mi</th>)}<th>Nearest</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} className={r.sub ? "sub" : ""}>
              <td>{!r.sub && <i className="dot" style={{ background: r.color }} />}{r.label}</td>
              {RINGS.map((m, i) => <td key={m} className="num">{cnt(r.key, i).toLocaleString()}</td>)}
              <td className="near">{r.near && r.near.length ? r.near.map((p, i) => <span key={i}>{p.name} <span className="muted">{mi(p.mi)}</span></span>) : <span className="muted">{r.sub || CAT[r.key]?.countOnly ? "" : "none within 10 mi"}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {bigNames.length > 0 && <div className="muted small ts-note">Big-box brands within 10 miles: {bigNames.join(", ")}.</div>}
    </>
  );
}

function Schools({ near }: { near: PoiNear[] }) {
  const lv = ["elementary", "middle", "high"];
  return (
    <table className="ts-table">
      <tbody>
        {lv.map((l) => {
          const s = near.filter((p) => p.cat === "school" && p.flag === l).slice(0, 2);
          return <tr key={l}><td className="cap">{l}</td><td className="near">{s.length ? s.map((p, i) => <span key={i}>{p.name} <span className="muted">{mi(p.mi)}</span></span>) : <span className="muted">none within 10 mi</span>}</td></tr>;
        })}
      </tbody>
    </table>
  );
}

// ---- market: metro, county, state, US ----
function MarketTable({ d }: { d: Loaded }) {
  const cols: [string, Place | null][] = [["Metro", d.cbsa], ["County", d.county], ["State", d.state], ["US", d.us]];
  const byId = new Map(d.metrics.map((m) => [m.metric_id, m]));
  /** percentile among metros (250k+ residents) on the layer's usual statistic */
  const metroPct = (id: string, x: number | null) => {
    const ds = d.metroPeers?.layers[id];
    const m = byId.get(id);
    if (!ds || !m || x == null) return null;
    const st = ds.find((s) => s.stat === primaryStat(m)) ?? ds[0];
    return st ? pctOf(x, st.q) : null;
  };
  type Row = { label: string; cell: (p: Place | null) => string; pct?: () => number | null; note?: string };
  const jobsOf = (p: Place | null) => firstSeries(p, ["ces_payroll_jobs", "ces_nonfarm", "qcew_employment"]);
  const permits = (p: Place | null) => {
    const a = last(p?.series.permits_units_5plus), pop = last(p?.series.pop_total);
    return a && pop ? (1000 * a[1]) / pop[1] : null;
  };
  const rows: Row[] = [
    { label: "Population", cell: (p) => num(last(p?.series.pop_total)?.[1]) },
    { label: "Population growth, 5-yr", cell: (p) => (cagr(p?.series.pop_total, 5) == null ? "–" : `${pct(cagr(p?.series.pop_total, 5), 2)}/yr`),
      pct: () => metroPct("pop_total", cagr(d.cbsa?.series.pop_total, 5)) },
    { label: "Payroll jobs", cell: (p) => num(last(jobsOf(p)?.[1])?.[1]) },
    { label: "Job growth, 1-yr", cell: (p) => pct(cagr(jobsOf(p)?.[1], 1)) },
    { label: "Job growth, 5-yr", cell: (p) => (cagr(jobsOf(p)?.[1], 5) == null ? "–" : `${pct(cagr(jobsOf(p)?.[1], 5), 2)}/yr`) },
    { label: "Unemployment rate", cell: (p) => share(last(p?.series.laus_unemployment_rate)?.[1]) },
    { label: "Asking rent (Zillow ZORI)", cell: (p) => usd(last(p?.series.zori)?.[1]) },
    { label: "Asking rent growth, 1-yr", cell: (p) => pct(cagr(p?.series.zori, 1)) },
    { label: "Home value (Zillow ZHVI)", cell: (p) => usd(last(p?.series.zhvi)?.[1]) },
    { label: "Home value growth, 1-yr", cell: (p) => pct(cagr(p?.series.zhvi, 1)) },
    { label: "5+ unit permits, latest year", cell: (p) => num(last(p?.series.permits_units_5plus)?.[1]) },
    { label: "per 1,000 residents", cell: (p) => fmtValue(permits(p), "ratio") },
  ];
  const jobsSeries = jobsOf(d.cbsa);
  const asOf = (id: string, p: Place | null) => { const x = last(p?.series[id]); const m = byId.get(id); return x ? (m ? fmtPeriod(x[0], m.frequency) : year(x[0])) : null; };
  return (
    <>
      <table className="ts-table">
        <thead><tr><th />{cols.map(([k]) => <th key={k} className="num">{k}</th>)}<th className="num">Metro rank</th></tr></thead>
        <tbody>
          {rows.map((r) => {
            const p = r.pct?.();
            return (
              <tr key={r.label} className={r.label.startsWith("per ") ? "sub" : ""}>
                <td>{r.label}</td>
                {cols.map(([k, place]) => <td key={k} className="num">{place ? r.cell(place) : ""}</td>)}
                <td className="num muted">{p == null ? "" : `${ordinal(Math.round(p))} pct`}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="muted small ts-note">
        Latest: population {asOf("pop_total", d.cbsa ?? d.county) ?? "–"}, jobs {jobsSeries ? asOf(jobsSeries[0], d.cbsa) : "–"},
        rent {asOf("zori", d.cbsa ?? d.county) ?? "–"}. Metro rank is the percentile among metros with 250,000+ residents.
      </div>
    </>
  );
}

function Cmbs({ list }: { list: CmbsLoanList | null }) {
  if (!list) return <div className="muted small">No CMBS data for this county.</div>;
  if (!list.rows.length) return <div className="muted small">No multifamily loans in public CMBS deals here.</div>;
  const s = list.summary;
  const occ = (v: number | null) => (v == null ? "–" : `${Math.round(v <= 1.5 ? v * 100 : v)}%`);
  return (
    <>
      <div className="small">{s.properties.toLocaleString()} properties, {fmtValue(s.balance, "usd", true)} outstanding,
        {" "}{fmtValue(s.maturing_12m, "usd", true)} maturing within 12 months, {fmtValue(s.dq, "usd", true)} 30+ days delinquent.</div>
      <table className="ts-table">
        <thead><tr><th>Property</th><th className="num">Balance</th><th className="num">Matures</th><th className="num">DSCR</th><th className="num">Occ.</th></tr></thead>
        <tbody>
          {list.rows.slice(0, 6).map((r, i) => (
            <tr key={i}><td>{r.property_name ?? "Unnamed"}<div className="muted tiny">{[r.city, r.state].filter(Boolean).join(", ")}</div></td>
              <td className="num">{fmtValue(r.balance, "usd", true)}</td><td className="num">{r.maturity ? r.maturity.slice(0, 7) : "–"}</td>
              <td className="num">{r.dscr == null ? "–" : r.dscr.toFixed(2)}</td><td className="num">{occ(r.occupancy)}</td></tr>
          ))}
        </tbody>
      </table>
      <div className="muted small ts-note">Public CMBS deals only (SEC Form ABS-EE), as of {list.as_of ?? "–"}.</div>
    </>
  );
}

function Sources({ d }: { d: Loaded }) {
  const p = d.site.ring_periods;
  const acs = p.acs_pop?.end ? `${Number(year(p.acs_pop.end)) - 4} to ${year(p.acs_pop.end)}` : "not loaded";
  return (
    <footer className="ts-foot muted small">
      <b>How this is built.</b> Rings count every census tract whose center lies within 3, 5 or 10 miles (straight line). Counts are
      summed; medians and shares are averaged across tracts weighted by population, which approximates but is not the ring's true median.
      Change rows compare the same tracts in both years. <b>Sources:</b> Census ACS 5-year {acs}; Census LODES jobs by workplace
      {p.lodes_jobs?.end ? ` ${year(p.lodes_jobs.end)}` : " (not loaded yet)"}; Overture Maps places release {d.site.poi_release ?? "(not loaded yet)"};
      OurAirports; Census population estimates; BLS; Zillow; SEC ABS-EE. Address lookup: Census Geocoder, then OpenStreetMap.
    </footer>
  );
}

// ---- map ----
function SiteMap({ site, onMove }: { site: Site; onMove: (lat: number, lon: number) => void }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const [sat, setSat] = useState(false);
  const move = useRef(onMove);
  move.current = onMove;

  const geo = useMemo(() => {
    const rings = { type: "FeatureCollection" as const, features: RINGS.map((m) => ({ type: "Feature" as const, properties: { miles: m, label: `${m} mi` },
      geometry: { type: "LineString" as const, coordinates: circle(site.lat, site.lon, m) } })) };
    const labels = { type: "FeatureCollection" as const, features: RINGS.map((m) => ({ type: "Feature" as const, properties: { label: `${m} mi` },
      geometry: { type: "Point" as const, coordinates: [site.lon, site.lat + m / 69.0] } })) };
    const pois = { type: "FeatureCollection" as const, features: site.poi_near.filter((p) => CAT[p.cat]).map((p) => ({ type: "Feature" as const,
      properties: { name: p.name, cat: p.cat, color: CAT[p.cat].color, label: CAT[p.cat].label, mi: mi(p.mi) },
      geometry: { type: "Point" as const, coordinates: [p.lon, p.lat] } })) };
    const pin = { type: "FeatureCollection" as const, features: [{ type: "Feature" as const, properties: {}, geometry: { type: "Point" as const, coordinates: [site.lon, site.lat] } }] };
    return { rings, labels, pois, pin };
  }, [site]);

  useEffect(() => {
    if (!el.current) return;
    const m = new maplibregl.Map({ container: el.current, style: LIGHT, center: [site.lon, site.lat], zoom: 10, attributionControl: { compact: true } });
    map.current = m;
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.on("load", () => {
      m.addSource("sat", { type: "raster", tiles: [SATELLITE], tileSize: 256, attribution: "Imagery: Esri, Maxar, Earthstar Geographics" });
      m.addLayer({ id: "sat", type: "raster", source: "sat", layout: { visibility: "none" } });
      m.addSource("rings", { type: "geojson", data: geo.rings });
      m.addLayer({ id: "rings", type: "line", source: "rings", paint: { "line-color": "#14171f", "line-width": 1.4, "line-dasharray": [3, 2], "line-opacity": 0.7 } });
      m.addSource("ring-labels", { type: "geojson", data: geo.labels });
      m.addLayer({ id: "ring-labels", type: "symbol", source: "ring-labels", layout: { "text-field": ["get", "label"], "text-size": 11, "text-font": ["Noto Sans Bold"] },
        paint: { "text-color": "#14171f", "text-halo-color": "#fff", "text-halo-width": 1.5 } });
      m.addSource("pois", { type: "geojson", data: geo.pois });
      m.addLayer({ id: "pois", type: "circle", source: "pois", paint: { "circle-radius": 5, "circle-color": ["get", "color"], "circle-stroke-color": "#fff", "circle-stroke-width": 1.5 } });
      m.addSource("pin", { type: "geojson", data: geo.pin });
      m.addLayer({ id: "pin", type: "circle", source: "pin", paint: { "circle-radius": 8, "circle-color": "#f59e0b", "circle-stroke-color": "#14171f", "circle-stroke-width": 2.5 } });
      fit(m);
    });
    const tip = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 8 });
    m.on("mousemove", "pois", (e) => {
      const f = e.features?.[0];
      if (!f) return;
      m.getCanvas().style.cursor = "pointer";
      const p = f.properties as Record<string, string>;
      const div = document.createElement("div");
      const b = document.createElement("b"); b.textContent = p.name;
      div.append(b, document.createElement("br"), `${p.label} · ${p.mi}`);
      tip.setLngLat(e.lngLat).setDOMContent(div).addTo(m);
    });
    m.on("mouseleave", "pois", () => { m.getCanvas().style.cursor = ""; tip.remove(); });
    m.on("click", (e) => {
      if (m.queryRenderedFeatures(e.point, { layers: ["pois"] }).length) return;
      move.current(Math.round(e.lngLat.lat * 1e5) / 1e5, Math.round(e.lngLat.lng * 1e5) / 1e5);
    });
    return () => { m.remove(); map.current = null; };
    // the map is created once; data changes are pushed below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function fit(m: maplibregl.Map) {
    const dLat = 10.5 / 69, dLon = 10.5 / (69 * Math.cos((site.lat * Math.PI) / 180));
    m.fitBounds([[site.lon - dLon, site.lat - dLat], [site.lon + dLon, site.lat + dLat]], { padding: 16, duration: 0 });
  }

  useEffect(() => {
    const m = map.current;
    if (!m || !m.isStyleLoaded() || !m.getSource("rings")) return;
    (m.getSource("rings") as maplibregl.GeoJSONSource).setData(geo.rings);
    (m.getSource("ring-labels") as maplibregl.GeoJSONSource).setData(geo.labels);
    (m.getSource("pois") as maplibregl.GeoJSONSource).setData(geo.pois);
    (m.getSource("pin") as maplibregl.GeoJSONSource).setData(geo.pin);
    fit(m);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [geo]);

  useEffect(() => {
    const m = map.current;
    if (m?.getLayer("sat")) m.setLayoutProperty("sat", "visibility", sat ? "visible" : "none");
  }, [sat]);

  const present = POI_CATS.filter((c) => !c.countOnly && site.poi_near.some((p) => p.cat === c.id));
  return (
    <div className="ts-map-wrap">
      <div ref={el} className="ts-map" />
      <div className="ts-map-bar noprint">
        <div className="seg"><button className={!sat ? "on" : ""} onClick={() => setSat(false)}>Map</button><button className={sat ? "on" : ""} onClick={() => setSat(true)}>Satellite</button></div>
      </div>
      <div className="ts-legend">
        <span><i className="dot pin" />Site</span>
        {present.map((c) => <span key={c.id}><i className="dot" style={{ background: c.color }} />{c.label}</span>)}
      </div>
    </div>
  );
}
