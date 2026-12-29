// Made-up data for trying the app without a database. Every number here is synthetic.
import type { MarketNote, ChangeDetail, DataChange, DataChanges, Swing, Deal, Api, Boundaries, CmbsLoan, Frame, Idea, Level, Metric, PeerStat, Place, PoiCount, PoiNear, Site } from "./types";

const years = Array.from({ length: 16 }, (_, i) => `${2010 + i}-07-01`);
const levelsOf = (lv: Level[]) => Object.fromEntries(lv.map((l) => [l, years])) as Metric["levels"];

const METRICS: Metric[] = [
  { metric_id: "pop_total", name: "Population", description: "Resident population, July 1", unit: "people", role: "driver",
    frequency: "annual", growth: "pct", is_flow: false, source: "Demo data", source_url: null, levels: levelsOf(["state", "county"]) },
  { metric_id: "pop_net_domestic_mig", name: "Net domestic migration", description: null, unit: "people", role: "driver",
    frequency: "annual", growth: "none", is_flow: true, source: "Demo data", source_url: null, levels: levelsOf(["state", "county"]) },
  { metric_id: "laus_unemployment_rate", name: "Unemployment rate", description: null, unit: "percent", role: "driver",
    frequency: "annual", growth: "diff", is_flow: false, source: "Demo data", source_url: null, levels: levelsOf(["state", "county"]) },
  { metric_id: "zhvi", name: "Home value (Zillow ZHVI)", description: null, unit: "usd", role: "outcome",
    frequency: "annual", growth: "pct", is_flow: false, source: "Demo data", source_url: null, levels: levelsOf(["state", "county"]) },
];

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return ((h >>> 0) % 100000) / 100000;
}

function value(metric: string, code: string, period: string): number {
  const t = years.indexOf(period);
  const r = hash(code + metric);
  const south = ["12", "48", "16", "45", "37", "49", "04", "13", "47", "32"].includes(code.slice(0, 2)) ? 0.012 : 0;
  switch (metric) {
    case "pop_total": {
      const base = code.length === 2 ? 2e6 + r * 2e7 : 5e3 + Math.pow(r, 4) * 2e6;
      return Math.round(base * Math.pow(1 + (r - 0.45) * 0.02 + south, t));
    }
    case "pop_net_domestic_mig": {
      const pop = value("pop_total", code, period);
      return Math.round(pop * ((r - 0.5) * 0.01 + south * 0.6) + (hash(code + period) - 0.5) * pop * 0.002);
    }
    case "laus_unemployment_rate":
      return Math.round((3 + r * 4 + (t === 10 ? 4 : 0) + Math.max(0, 6 - t) * 0.6) * 10) / 10;
    case "zhvi":
      return Math.round((120000 + r * 300000) * Math.pow(1.03 + south + (r - 0.5) * 0.02 + (t >= 10 && t <= 12 ? 0.08 : 0), t));
  }
  return 0;
}

const names = new Map<string, string>();
async function loadNames(level: Level) {
  if (level !== "state" && level !== "county") return;   // demo boundaries exist for these two only
  if ([...names.keys()].some((k) => k.startsWith(level + ":"))) return;
  const fc = await (await fetch(`/demo/${level}.geojson`)).json();
  for (const f of fc.features) names.set(`${level}:${f.properties.GEOID}`, f.properties.NAME);
}
async function codes(level: Level) {
  await loadNames(level);
  return [...names.keys()].filter((k) => k.startsWith(level + ":")).map((k) => k.split(":")[1]);
}

const delay = <T,>(v: T) => new Promise<T>((r) => setTimeout(() => r(v), 60));

function blankDeal(): Deal {
  const n = null;
  return { deal_id: 0, slug: n, name: "", address: n, city: n, state: n, lat: n, lon: n, tract: n, asset_type: "retail", subtype: n,
    status: "screening", asking_price: n, our_price: n, size: n, size_unit: "sf", year_built: n, occupancy: n, noi_inplace: n,
    our_noi: n, broker_cap: n, our_cap: n, exit_cap: n, levered_irr: n, unlevered_irr: n, equity_multiple: n, dscr_year1: n,
    walt_years: n, anchors: n, broker: n, received: n, reviewed_on: n, decision: n, decision_reason: n, memo_url: n, model_url: n,
    notes: n, data: {}, files: [], created_at: "2026-12-21T20:00:00Z", updated_at: "2026-12-21T20:00:00Z", updated_by: "demo" };
}
const demoDeals: Deal[] = [
  { ...blankDeal(), deal_id: 2, slug: "demo-garden-apartments", name: "Demo Garden Apartments", city: "Chesapeake", state: "VA",
    asset_type: "multifamily", subtype: "garden", status: "pass", asking_price: 18500000, size: 120, size_unit: "units",
    occupancy: 0.94, broker_cap: 0.055, our_cap: 0.051, levered_irr: 0.083, reviewed_on: "2026-12-10", decision: "pass",
    decision_reason: "Negative leverage at ask", updated_at: "2026-12-10T15:00:00Z" },
  { ...blankDeal(), deal_id: 1, slug: "demo-neighborhood-center", name: "Demo Neighborhood Center", address: "100 Demo Pkwy, Virginia Beach, VA 23453",
    city: "Virginia Beach", state: "VA", lat: 33.9235, lon: -84.3411, subtype: "grocery-anchored", status: "underwritten",
    asking_price: 5750000, size: 50838, occupancy: 1, noi_inplace: 486144, our_noi: 471898, broker_cap: 0.0845, our_cap: 0.0821,
    exit_cap: 0.0895, levered_irr: 0.12, unlevered_irr: 0.094, equity_multiple: 2.77, dscr_year1: 1.55, walt_years: 2.8,
    anchors: "Demo grocer (34k SF, 2029)", files: [{ name: "Demo_UW.xlsx", key: "deals/1/demo-Demo_UW.xlsx", size: 41112, added: "2026-12-21T20:15:00Z" }],
    updated_at: "2026-12-21T20:15:00Z", versions: 1 },
];

const demoDay = (ago: number) => new Date(Date.now() - ago * 864e5).toISOString().slice(0, 10);
const swing = (geo_id: string, name: string, value: number, chg: number, prev_chg: number): Swing =>
  ({ geo_id, name, value, prev: value / (1 + chg / 1200), chg, prev_chg, swing: chg - prev_chg });
const demoUp = [swing("state:48", "Texas", 312400, 4.1, 2.9), swing("state:39", "Ohio", 228900, 5.6, 4.8)];
const demoDown = [swing("state:12", "Florida", 384100, -2.2, -0.9), swing("state:04", "Arizona", 421700, 0.4, 1.2)];
function demoChanges(): DataChanges {
  const base = { frequency: "monthly" as const, is_flow: false, source: "Demo data", level: "state" as const, new_periods: 1, new_values: 51, revised_places: 0, revised_values: 0 };
  const rows: DataChange[] = [
    { ...base, day: demoDay(0), metric_id: "zhvi", name: "Home value (Zillow ZHVI)", unit: "usd", growth: "pct", kind: "new_period", latest_period: "2026-11-01", prev_period: "2026-10-01",
      revised_values: 214, revised_places: 48, summary: { method: "swing", compared: 51, typical_revision: 0.2, up: demoUp[0], down: demoDown[0] } },
    { ...base, day: demoDay(0), level: "nation", metric_id: "zhvi", name: "Home value (Zillow ZHVI)", unit: "usd", growth: "pct", kind: "new_period", latest_period: "2026-11-01", prev_period: "2026-10-01",
      new_values: 1, summary: { us: { value: 366100, prev: 365400, chg: 1.4, prev_chg: 1.2, swing: 0.2 } } },
    { ...base, day: demoDay(0), metric_id: "laus_unemployment_rate", name: "Unemployment rate", unit: "percent", growth: "diff", kind: "revised", latest_period: "2026-10-01", prev_period: "2026-10-01",
      new_periods: 0, new_values: 0, revised_values: 37, revised_places: 22, summary: { typical_revision: 0.1 } },
    { ...base, day: demoDay(6), metric_id: "pop_total", name: "Population", unit: "people", frequency: "annual", growth: "pct", kind: "new_layer", latest_period: "2025-07-01", prev_period: null,
      new_periods: 16, new_values: 816, summary: { first_period: "2010-07-01", places: 51 } },
  ];
  return { last_checked: new Date().toISOString(), days: [{ day: demoDay(0), updated_at: new Date().toISOString() }, { day: demoDay(6), updated_at: demoDay(6) + "T10:00:00Z" }],
    changes: rows, held: [{ source: "Demo data", dataset: "demo-quarterly", fetched_at: new Date().toISOString(), reason: "cbsa: 373 places, expected at least 380" }] };
}
function demoChangeDetail(m: string): { level: Level; detail: ChangeDetail }[] {
  const rev = m === "laus_unemployment_rate" ? { old: 4.2, new: 4.4, chg: 0.2 } : { old: 311200, new: 312100, chg: 0.3 };
  return [{ level: "state", detail: { ...(m === "zhvi" ? { method: "swing", up: demoUp, down: demoDown } : {}),
    revisions: [{ geo_id: "state:48", name: "Texas", period: "2026-10-01", ...rev }] } }];
}

export const demoApi: Api = {
  demo: true,
  metrics: () => delay(METRICS),
  async layer(m, level, p) {
    const out: Frame = {};
    for (const c of await codes(level)) out[c] = value(m, c, p);
    return out;
  },
  async growth(m, level, s, e) {
    const diff = METRICS.find((x) => x.metric_id === m)?.growth === "diff";
    const yrs = (Date.parse(e) - Date.parse(s)) / (365.25 * 864e5);
    const rows = (await codes(level)).map((c) => {
      const v0 = value(m, c, s), v1 = value(m, c, e);
      return { code: c, geo_id: `${level}:${c}`, name: names.get(`${level}:${c}`) ?? c, start_value: v0, end_value: v1,
        total_change_pct: diff ? v1 - v0 : 100 * (v1 / v0 - 1),
        annual_rate_pct: diff ? (v1 - v0) / yrs : 100 * (Math.pow(v1 / v0, 1 / yrs) - 1) };
    });
    return rank(rows, (r) => r.annual_rate_pct);
  },
  async flowRank(m, level, s, e) {
    const ps = years.filter((p) => p > s && p <= e);
    const rows = (await codes(level)).map((c) => {
      const total = ps.reduce((a, p) => a + value(m, c, p), 0);
      const pop0 = value("pop_total", c, s);
      return { code: c, geo_id: `${level}:${c}`, name: names.get(`${level}:${c}`) ?? c, total, periods: ps.length,
        start_population: pop0, per_1k: (1000 * total) / pop0 };
    });
    return rank(rows, (r) => r.per_1k ?? r.total);
  },
  async place(geoId) {
    const [level, code] = geoId.split(":") as [Level, string];
    await loadNames(level);
    const series: Place["series"] = {};
    for (const m of METRICS) series[m.metric_id] = years.map((p) => [p, value(m.metric_id, code, p)]);
    Object.assign(series, siteSeries(level, code));
    const state = level === "county" ? names.get(`state:${code.slice(0, 2)}`) : undefined;
    return { geo_id: geoId, name: names.get(geoId) ?? code, level, code, bbox: null,
      metros: state ? [{ geo_id: `state:${code.slice(0, 2)}`, name: state }] : [], series };
  },
  async search(q) {
    await loadNames("state");
    await loadNames("county");
    const ql = q.toLowerCase();
    return [...names.entries()].filter(([, n]) => n.toLowerCase().includes(ql)).slice(0, 20)
      .map(([g, n]) => ({ geo_id: g, name: n, level: g.split(":")[0] as Level, bbox: null }));
  },
  releases: () => delay([
    { fetched_at: new Date().toISOString(), source: "Demo data", dataset: "demo", status: "loaded", rows: 0 },
  ]),
  lastDataChange: () => delay(demoDay(0)),
  dataChanges: () => delay(demoChanges()),
  dataChange: (_day, m) => delay(demoChangeDetail(m)),
  ideas: () => delay([...demoIdeas]),
  async saveIdea(d) {
    const now = new Date().toISOString();
    const i = demoIdeas.findIndex((x) => x.id === d.id);
    const row: Idea = { id: d.id ?? Date.now(), key: null, status: "idea", category: null, notes: null, link: null,
      ...(i >= 0 ? demoIdeas[i] : {}), ...d, updated_at: now, updated_by: "demo" } as Idea;
    if (i >= 0) demoIdeas[i] = row; else demoIdeas.push(row);
    return delay(row);
  },
  async deleteIdea(id) {
    const i = demoIdeas.findIndex((x) => x.id === id);
    if (i >= 0) demoIdeas.splice(i, 1);
  },
  async flows(g) {
    await loadNames("county");
    const counties = [...names.entries()].filter(([k]) => k.startsWith("county:"));
    const net: Record<string, number> = {};
    const seed = Number(g.replace(/\D/g, "")) || 1;
    counties.forEach(([k], i) => {
      const r = Math.sin(seed * 9.1 + i * 12.9898) * 43758.5453;
      const x = r - Math.floor(r);
      if (x < 0.35) net[k.split(":")[1]] = Math.round((x - 0.17) * 3000);
    });
    const top = (sign: number) => Object.entries(net).filter(([, v]) => v * sign > 0).sort((a, b) => sign * (b[1] - a[1])).slice(0, 8)
      .map(([c, v]) => ({ geo_id: `county:${c}`, name: names.get(`county:${c}`) ?? c, people: Math.abs(v) * 3, agi: null }));
    return delay({ geo_id: g, year: 2023, years: [2021, 2022, 2023], from: top(1), to: top(-1), net,
      total_in: 52000, total_out: 47000 });
  },
  health: (g) => delay({
    geo_id: g, period: "2025-06-01", systems_year: 2023, hospitals: 62, beds: 21400,
    systems: [{ name: "Cedars-Sinai Health System", hospitals: 3, beds: 1300, independent: false },
              { name: "Kaiser Foundation Hospitals", hospitals: 12, beds: 3900, independent: false },
              { name: "Independent / not in a system", hospitals: 14, beds: 2100, independent: true }].sort((a, b) => b.beds - a.beds),
    largest: [{ name: "Cedars-Sinai Medical Center", beds: 886, system: "Cedars-Sinai Health System" }],
  }),
  trade: (g) => delay({
    geo_id: g, period: "2026-09-01", total: 3.1e11,
    ports: [{ name: "Los Angeles, CA", value: 1.6e11, container: 1.4e11, air: 0 }, { name: "Long Beach, CA", value: 1.1e11, container: 1.0e11, air: 0 },
            { name: "Los Angeles International Airport, CA", value: 4.0e10, container: 0, air: 4.0e10 }],
    countries: [["China", 1.1e11], ["Vietnam", 3.4e10], ["Japan", 2.9e10], ["South Korea", 2.4e10], ["Taiwan", 2.0e10]].map(([name, value]) => ({ name: name as string, value: value as number })),
    products: [["Electrical machinery", 7.5e10], ["Machinery", 5.9e10], ["Vehicles", 2.8e10], ["Furniture", 1.5e10], ["Toys and games", 1.3e10]].map(([name, value]) => ({ name: name as string, value: value as number })),
  }),
  reits: () => delay([{ ticker: "DEMO", name: "Demo Industrial REIT", sector: "Industrial", filed: "2026-02-10", properties: 2, located: 2 }]),
  reit: () => delay({
    ticker: "DEMO", name: "Demo Industrial REIT", sector: "Industrial", filed: "2026-02-10", properties: 2, located: 2, cik: 0,
    accession: "", url: "https://www.sec.gov/", reported_total: 26.5e6, parsed_total: 26.5e6,
    totals: { encumbrances: 4.5e6, gross_total: 26.5e6, accum_depr: 3.5e6, initial: 25e6 },
    by_state: [{ state: "CA", n: 1, gross_total: 16e6 }, { state: "WA", n: 1, gross_total: 10.5e6 }],
    rows: [
      { i: 0, name: "Main St Warehouse", group: "Los Angeles", location: "Carson, CA", type: null, city: "Carson", state: "CA", lat: 33.83, lon: -118.26, precision: "city", county: "county:06037", encumbrances: null, initial_land: 10e6, initial_bldg: 5e6, gross_land: 10e6, gross_bldg: 6e6, gross_total: 16e6, accum_depr: 2e6, year_built: 1985, year_acquired: 2014 },
      { i: 1, name: "Harbor Distribution", group: "Seattle", location: "Seattle, WA", type: null, city: "Seattle", state: "WA", lat: 47.6, lon: -122.33, precision: "city", county: "county:53033", encumbrances: 4.5e6, initial_land: 3e6, initial_bldg: 7e6, gross_land: 3e6, gross_bldg: 7.5e6, gross_total: 10.5e6, accum_depr: 1.5e6, year_built: 2001, year_acquired: 2019 },
    ],
  }),
  banks: () => {
    const segs = ["mf", "cre", "cons", "all"] as const;
    const q = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"];
    const base = { mf: [6.5e11, 0.011], cre: [1.2e12, 0.012], cons: [4.6e11, 0.009], all: [2.3e12, 0.012] };
    const trend = segs.flatMap((s) => q.map((repdte, i) => {
      const [bal, r] = base[s];
      return { repdte, segment: s, banks: 4300, bal, nc: bal * r * (1 + i * 0.08), pd30: bal * 0.003, bal_ex: bal * 0.95, nc_ex: bal * 0.95 * r * 0.7 * (1 + i * 0.04) };
    }));
    // [bal, pct_loans, pct_cap, pd30, nc, pd_rate, nc_rate, nc_rate_yr, nc_chg_q, nc_chg_yoy, nco_rate, bal_chg_yoy, score, tier]
    const row = (bal: number, capx: number, rate: number, tier: number, score: number) =>
      [bal, 0.25, capx, bal * 0.01, bal * rate, 0.01, rate, rate * 0.5, 0.002, rate * 0.5, 0.004, -0.05, score, tier, 0.004];
    return delay({
      meta: { repdte: "2026-09-30", quarter: "Q3-26", updated_at: "2026-12-15T10:00:00Z",
        ex_names: { mf: ["Demo Savings Bank", "Sample Federal"], cre: ["Big National Bank", "Demo Savings Bank"], cons: ["Big National Bank", "Sample Federal"], all: ["Demo Savings Bank", "Big National Bank"] } },
      trend,
      banks: [
        { cert: 1, name: "Demo Savings Bank", city: "New York", state: "NY", metro: "New York-Newark-Jersey City, NY-NJ", holding_co: "Demo Bancorp", website: "",
          status: "Active", assets: 8.7e10, lev: 0.093, nyc: true, note: "Sample note.", note_as_of: "Q3-26",
          cre_growth_3y: 0.12, unreal_loss: 2.1e9, unreal_pct_t1: 0.27, wholesale_pct: 0.31, warn: ["cre_conc", "wholesale"],
          seg: { mf: row(2.6e10, 2.9, 0.084, 1, 77), cre: row(4.3e9, 0.5, 0.07, 1, 55), cons: row(1.3e9, 0.15, 0.09, 1, 52), all: row(3.2e10, 3.5, 0.082, 1, 80) } },
        { cert: 2, name: "Sample Community Bank", city: "Austin", state: "TX", metro: "Austin-Round Rock-San Marcos, TX", holding_co: "", website: "",
          status: "Active", assets: 2.1e9, lev: 0.11, nyc: false, note: null, note_as_of: null,
          cre_growth_3y: 0.64, unreal_loss: 4e7, unreal_pct_t1: 0.18, wholesale_pct: 0.08, warn: ["cre_conc"],
          seg: { mf: row(3.1e8, 1.4, 0.023, 3, 52), cre: row(6e8, 2.6, 0.004, 4, 30), cons: null, all: row(9.1e8, 4.0, 0.011, 4, 41) } },
      ],
    });
  },
  async marketCycle() {
    const st = await codes("state");
    const rows = st.slice(0, 45).map((c, i) => {
      const r = hash(c + "cycle"), r2 = hash(c + "cycle2"), r3 = hash(c + "cycle3");
      const m12 = -3 + r * 9, m6 = m12 + (r2 - 0.5) * 6;
      return { geo_id: `cbsa:9${c}00`, code: `9${c}00`, name: `Demo metro, ${names.get(`state:${c}`) ?? c}`, pop: 2.5e5 + Math.pow(r3, 2) * 8e6,
        mf_rent_3m: m6 + (r3 - 0.5) * 3, mf_rent_6m: m6, mf_rent_12m: m12, rent_vs_peak: Math.min(0, m12 - 4 - r2 * 10),
        pipeline_pct: 0.1 + Math.pow(r2, 2) * 2.8, permits_vs_peak: -80 + r3 * 110, permits_latest: Math.round(500 + r * 9000),
        gross_yield: 4 + r3 * 4, jobs_12m: -1 + r2 * 3, pop_1y: -0.5 + r * 2 };
    });
    return delay({ asof: { mf_rent: "2026-11-01", permits: "2025", housing_units: "2024", jobs: "2026-10-01", pop: "2025-07-01" }, updated_at: null, rows });
  },
  async screen(level, floor, filters, limit) {
    const all = await codes(level);
    const end = years[years.length - 1];
    const pop = (c: string) => value("pop_total", c, end);
    const base = all.filter((c) => level === "state" || pop(c) >= floor);
    const stat = (f: (typeof filters)[number], c: string): number | null => {
      const m = METRICS.find((x) => x.metric_id === f.metric_id);
      if (!m || !m.levels[level]) return null;
      if (f.stat === "per1k") return (1000 * value(m.metric_id, c, end)) / pop(c);
      if (f.stat === "level") return value(m.metric_id, c, end);
      const w = Math.max(1, Math.round(f.years)), a = value(m.metric_id, c, years[years.length - 1 - w]), b = value(m.metric_id, c, end);
      return m.growth === "diff" ? b - a : a > 0 && b > 0 ? 100 * (Math.pow(b / a, 1 / w) - 1) : null;
    };
    const cols = filters.map((f) => {
      const v = new Map(base.map((c) => [c, stat(f, c)] as const).filter((x): x is readonly [string, number] => x[1] != null));
      const sorted = [...v.values()].sort((x, y) => x - y);
      const pct = (x: number) => (sorted.length > 1 ? (100 * sorted.indexOf(x)) / (sorted.length - 1) : 0);
      return { f, v, pct };
    });
    const hits = base.filter((c) => cols.every(({ f, v, pct }) => {
      const x = v.get(c);
      return x != null && pct(x) >= (f.pct_min ?? 0) && pct(x) <= (f.pct_max ?? 100) && x >= (f.val_min ?? -Infinity) && x <= (f.val_max ?? Infinity);
    })).sort((a, b) => pop(b) - pop(a));
    return delay({
      level, floor: level === "state" ? null : floor, universe: base.length, matched: hits.length,
      filters: cols.map(({ f, v }, i) => ({ i: i + 1, metric_id: f.metric_id, stat: f.stat, years: f.stat === "growth" ? Math.max(1, Math.round(f.years)) : 0,
        places: v.size, end, start: f.stat === "growth" ? years[years.length - 1 - Math.max(1, Math.round(f.years))] : null })),
      rows: hits.slice(0, limit ?? 500).map((c) => ({ geo_id: `${level}:${c}`, code: c, name: names.get(`${level}:${c}`) ?? c, pop: pop(c),
        vals: cols.map(({ v, pct }) => [v.get(c)!, Math.round(pct(v.get(c)!) * 10) / 10] as [number, number]) })),
    });
  },
  study: async (n) => (await fetch(`/demo/${n}.json`)).json(),
  async peerDist(level, yrs) {
    const all = await codes(level);
    const peers = level === "state" ? all : all.filter((c) => value("pop_total", c, years[years.length - 1]) >= 250000);
    const qs = (v: number[]) => { const s = v.filter(Number.isFinite).sort((a, b) => a - b);
      return s.length < 10 ? null : Array.from({ length: 101 }, (_, i) => { const x = (i / 100) * (s.length - 1), lo = Math.floor(x);
        return s[lo] + (s[Math.min(lo + 1, s.length - 1)] - s[lo]) * (x - lo); }); };
    const end = years[years.length - 1];
    const w = [1, 3, 5, 10].reduce((b, x) => (Math.abs(Math.log(x / yrs)) < Math.abs(Math.log(b / yrs)) ? x : b), 5);
    const start = years[years.length - 1 - w];
    const layers: Record<string, PeerStat[]> = {};
    for (const m of METRICS) {
      if (!m.levels[level]) continue;
      const out: PeerStat[] = [];
      const push = (stat: PeerStat["stat"], v: number[], y = 0, st: string | null = null) => { const q = qs(v); if (q) out.push({ stat, years: y, end, start: st, peers: v.length, q }); };
      if (m.growth === "none") push("per1k", peers.map((c) => (1000 * value(m.metric_id, c, end)) / value("pop_total", c, end)));
      else {
        if (m.growth === "diff" || ["zhvi", "zori", "acs_median_gross_rent", "acs_median_home_value", "acs_median_hh_income"].includes(m.metric_id))
          push("level", peers.map((c) => value(m.metric_id, c, end)));
        const yrsBetween = (Date.parse(end) - Date.parse(start)) / (365.25 * 864e5);
        push("growth", peers.map((c) => { const a = value(m.metric_id, c, start), b = value(m.metric_id, c, end);
          return m.growth === "diff" ? b - a : a > 0 && b > 0 ? 100 * (Math.pow(b / a, 1 / yrsBetween) - 1) : NaN; }), w, start);
      }
      if (out.length) layers[m.metric_id] = out;
    }
    return delay({ level, floor: level === "state" ? null : 250000, layers });
  },
  geocode: (q) => delay([{ label: `Demo match for "${q}"`, lat: 33.9235, lon: -84.3411, tract: null, source: "census" as const }]),
  site: (lat, lon) => delay(demoSite(lat, lon)),
  whoami: () => delay({ owner: true }),
  metroCounties: () => delay([]),
  marketOverview: () => delay({ private: false, story: null, versions: [], notes: [...demoNotes] }),
  saveOverview: () => delay({ id: 1 }),
  saveNote: (_g, body) => { const n = { id: Date.now(), body, created_at: new Date().toISOString() }; demoNotes.unshift(n); return delay(n); },
  deleteNote: async (id) => { const i = demoNotes.findIndex((n) => n.id === id); if (i >= 0) demoNotes.splice(i, 1); },
  deals: () => delay(demoDeals.map(({ data: _d, ...r }) => ({ ...r, files: [...r.files] }))),
  deal: (id) => delay(demoDeals.find((d) => d.deal_id === id) ?? null),
  saveDeal: (p) => {
    const i = demoDeals.findIndex((d) => d.deal_id === p.deal_id || (p.slug && d.slug === p.slug));
    const base = i >= 0 ? demoDeals[i] : { ...blankDeal(), deal_id: demoDeals.length + 1, created_at: new Date().toISOString() };
    const d = { ...base, ...p, deal_id: base.deal_id, updated_at: new Date().toISOString() } as Deal;
    if (i >= 0) demoDeals[i] = d; else demoDeals.unshift(d);
    return delay(d);
  },
  deleteDeal: (id) => { const i = demoDeals.findIndex((d) => d.deal_id === id); const k = i >= 0 ? demoDeals[i].files.map((f) => f.key) : []; if (i >= 0) demoDeals.splice(i, 1); return delay(k); },
  dealFile: ((op: string, d: { deal?: number; key?: string; file?: File }) => {
    if (op === "get") return delay(new Blob(["demo file"]));
    const deal = demoDeals.find((x) => x.deal_id === d.deal)!;
    if (op === "put") deal.files = [...deal.files, { name: d.file!.name, key: `deals/${deal.deal_id}/demo-${d.file!.name}`, size: d.file!.size, added: new Date().toISOString() }];
    else deal.files = deal.files.filter((f) => f.key !== d.key);
    return delay(deal.files);
  }) as Api["dealFile"],
  cmbsLoans: (f) => {
    const horizon = (m: number) => { const d = new Date(); d.setMonth(d.getMonth() + m); return d.toISOString().slice(0, 10); };
    const geoOk = (l: CmbsLoan) => !f.geo || f.geo === "nation:US" || l.geo_id === f.geo
      || (f.geo.startsWith("state:") && (l.geo_id ?? "").startsWith("county:" + f.geo.slice(6)));
    const DQ = ["1", "2", "3", "5", "6"], LATE = [...DQ, "4", "A", "B"];
    const base = DEMO_LOANS.filter((l) => geoOk(l)
      && (f.months == null || (l.maturity ?? "9999") <= horizon(f.months))
      && (f.maxDscr == null || (l.dscr != null && l.dscr < f.maxDscr))
      && (f.maxDy == null || (l.debt_yield != null && l.debt_yield < f.maxDy))
      && (!f.special || l.ss_since != null)
      && (!f.status || (f.status === "dq" ? DQ : LATE).includes(l.status ?? "")));
    const rows = base.filter((l) => !f.ptype || l.ptype === f.ptype).sort((a, b) => b.balance - a.balance);
    const sum = (xs: CmbsLoan[]) => xs.reduce((a, l) => a + l.balance, 0);
    const types = new Map<string, CmbsLoan[]>();
    for (const l of base) types.set(l.ptype ?? "ZZ", [...(types.get(l.ptype ?? "ZZ") ?? []), l]);
    return delay({
      as_of: "2026-11-30",
      summary: { properties: rows.length, loans: rows.length, balance: sum(rows),
        maturing_12m: sum(rows.filter((l) => (l.maturity ?? "9999") <= horizon(12))), dq: sum(rows.filter((l) => DQ.includes(l.status ?? ""))),
        dscr_reported: sum(rows.filter((l) => l.dscr != null)), dscr_below_115: sum(rows.filter((l) => l.dscr != null && l.dscr < 1.15)),
        dy_reported: sum(rows), debt_yield: rows.length ? rows.reduce((a, l) => a + l.balance * (l.debt_yield ?? 0), 0) / sum(rows) : null,
        refi_gap: sum(rows.filter((l) => (l.maturity ?? "9999") <= horizon(12) && (l.debt_yield ?? 1) < 0.08)),
        special: sum(rows.filter((l) => l.ss_since != null)) },
      by_type: [...types.entries()].map(([ptype, xs]) => ({ ptype, properties: xs.length, balance: sum(xs) })).sort((a, b) => b.balance - a.balance),
      rows: rows.slice(0, f.limit ?? 500),
    });
  },
  reitPoints: () => delay([["DEMO", "Main St Warehouse", 33.83, -118.26, 16e6, "Industrial", "Carson", "CA"], ["DEMO", "Harbor Distribution", 47.6, -122.33, 10.5e6, "Industrial", "Seattle", "WA"]]),
  bankruptcies: (days, all) => {
    const today = new Date();
    const d = (n: number) => new Date(today.getTime() - n * 864e5).toISOString().slice(0, 10);
    const rows = [
      ["Riverside Plaza Owner LLC", "nysb", "Real estate owner", "plaza", 2],
      ["Harborview Hotel Partners LP", "flsb", "Hotel", "hotel", 5],
      ["Northline Stores, Inc.", "deb", "Retail", "stores", 9],
      ["Crestwood Senior Living LLC", "txnb", "Senior living & healthcare", "senior living", 14],
      ["Elm Street Apartments LP", "ilnb", "Multifamily", "apartments", 21],
      ["Midtown Office Tower LLC", "njb", "Office & coworking", "office", 33],
      ["J. Doe", "cacb", "Other", null, 3],
    ] as const;
    const cases = rows.filter((r) => all || r[2] !== "Other").filter((r) => r[4] <= days).map((r, i) => ({
      docket_id: i + 1, case_name: r[0], court_id: r[1], state: r[1].slice(0, 2).toUpperCase(), date_filed: d(r[4]),
      chapter: "11", category: r[2], matched: r[3], docket_number: `26-1${i}00${i}`, url: null, first_seen: today.toISOString(),
    }));
    return delay({ cases, checked_at: today.toISOString(), total_other: all ? 0 : 1 });
  },
  directory: () => delay(METRICS.map((m) => ({
    metric_id: m.metric_id, name: m.name, description: m.description ?? null, unit: m.unit, role: m.role,
    frequency: m.frequency, growth: m.growth, is_flow: m.is_flow ?? false, source: m.source, agency: "Demo",
    source_url: m.source_url ?? null, lag: "Demo data", last_loaded: new Date().toISOString(),
    coverage: Object.fromEntries(Object.entries(m.levels).map(([l, ps]) => [l, { first: ps![0], last: ps![ps!.length - 1], periods: ps!.length, places: 3000 }])),
  }))),
};

const demoNotes: MarketNote[] = [];

const demoIdeas: Idea[] = [
  { id: 1, key: "ios_aerial", title: "Industrial outdoor storage (IOS) sites from aerial imagery", status: "parked", category: "New layer",
    notes: "Detect industrial outdoor storage yards from free USDA aerial imagery, join to parcels and owners. First metro: Dallas-Fort Worth. On hold for now.", link: null,
    updated_at: new Date().toISOString(), updated_by: "registry" },
  { id: 2, key: "lidar", title: "Lidar-derived land layers", status: "idea", category: "New layer",
    notes: "Flat land outside flood zones, building heights, change detection (USGS 3DEP).", link: null,
    updated_at: new Date().toISOString(), updated_by: "registry" },
  { id: 3, key: "defense_layer", title: "Defense-industrial layer", status: "live", category: "Defense industrial",
    notes: "DoD contract dollars by place of performance; defense plants and jobs.", link: null,
    updated_at: new Date().toISOString(), updated_by: "registry" },
];

function rank<T>(rows: T[], key: (r: T) => number) {
  const sorted = [...rows].sort((a, b) => key(b) - key(a));
  const n = sorted.length;
  return sorted.map((r, i) => ({ ...r, rank: i + 1, percentile: n > 1 ? Math.round((1000 * (n - 1 - i)) / (n - 1)) / 10 : 100, places_ranked: n }));
}

// ---- Sites tab demo: one made-up address with rings and points of interest around it ----
const months = Array.from({ length: 72 }, (_, i) => { const d = new Date(Date.UTC(2021, i, 1)); return d.toISOString().slice(0, 10); });
function siteSeries(level: Level, code: string): Place["series"] {
  const r = hash(code + "site"), big = level === "nation" ? 1000 : level === "state" ? 40 : level === "cbsa" ? 6 : 1;
  const annual = (base: number, g: number) => years.map((p, t) => [p, Math.round(base * Math.pow(1 + g, t))] as [string, number]);
  const monthly = (base: number, g: number) => months.map((p, t) => [p, Math.round(base * Math.pow(1 + g, t / 12))] as [string, number]);
  const acs = (v: number) => [["2022-01-01", v * 0.95], ["2024-01-01", v]] as [string, number][];
  return {
    ces_payroll_jobs: monthly(450000 * big * (0.6 + r), 0.012 + r * 0.01),
    qcew_employment: annual(400000 * big * (0.6 + r), 0.015),
    zori: monthly(1450 + r * 700, 0.02 + r * 0.02),
    permits_units_5plus: annual(2500 * big * (0.5 + r), 0.03),
    acs_pop: acs(1.1e6 * big * (0.6 + r)), acs_median_hh_income: acs(72000 + r * 30000), acs_median_gross_rent: acs(1350 + r * 500),
    acs_median_home_value: acs(310000 + r * 200000), acs_renter_share: acs(33 + r * 15), acs_bachelors_plus_pct: acs(30 + r * 20),
    acs_median_age: acs(36 + r * 4), acs_hh_income_100k_plus_pct: acs(30 + r * 15), lodes_jobs: acs(500000 * big * (0.6 + r)),
    lodes_office_jobs: acs(150000 * big * (0.6 + r)),
  };
}

const DEMO_CATS: [string, string | null, string[], number][] = [
  ["grocery", "chain", ["Grocer A", "Grocer B", "Grocer C"], 18], ["grocery", "premium", ["Specialty Grocer A", "Specialty Grocer B"], 4],
  ["grocery", null, [], 30], ["bigbox", "Target", ["Target"], 3], ["bigbox", "Costco", ["Costco"], 1], ["bigbox", "Home Depot", ["Home Depot"], 2],
  ["mall", null, ["Demo Town Center", "Demo Plaza"], 9], ["dining", null, [], 900], ["coffee", null, [], 120],
  ["hospital", null, ["Demo Regional Hospital", "Demo Medical Center"], 4], ["college", null, ["Demo State University", "Demo Community College"], 3],
  ["school", "elementary", ["Demo Elementary", "Oak Elementary"], 40], ["school", "middle", ["Demo Middle School"], 14], ["school", "high", ["Demo High School"], 9],
  ["rail", null, ["Demo Station", "Center Station"], 5], ["airport", "large", ["Demo International Airport (DMO)"], 1], ["park", null, ["Demo Park", "River Park"], 60],
];

function demoSite(lat: number, lon: number): Site {
  const rnd = (k: string) => hash(`${lat.toFixed(3)}:${lon.toFixed(3)}:${k}`);
  const counts: PoiCount[] = [];
  const near: PoiNear[] = [];
  for (const [cat, flag, nm, n] of DEMO_CATS) {
    const n10 = Math.max(nm.length, Math.round(n * (0.6 + rnd(cat + flag))));
    counts.push([cat, flag, Math.round(n10 * 0.12), Math.round(n10 * 0.3), n10]);
    nm.forEach((name, i) => {
      const d = 0.6 + i * 1.7 + rnd(name) * 3, a = rnd(name + "a") * 2 * Math.PI;
      near.push({ cat, flag, name, mi: Math.round(d * 100) / 100, lat: lat + (d / 69) * Math.sin(a), lon: lon + (d / (69 * Math.cos((lat * Math.PI) / 180))) * Math.cos(a) });
    });
  }
  const ringVals = (k: number) => {
    const pop = [95000, 240000, 820000][k], jobs = [130000, 310000, 760000][k];
    const v = (value: number, s0?: number) => ({ value, tracts: [24, 61, 190][k], same_start: s0 ?? null, same_end: s0 != null ? value : null });
    return { acs_pop: v(pop, pop * 0.96), lodes_jobs: v(jobs, jobs * 0.91), lodes_office_jobs: v(jobs * 0.34), acs_median_hh_income: v([118000, 104000, 88000][k]),
      acs_median_gross_rent: v([1720, 1610, 1480][k]), acs_median_home_value: v([560000, 490000, 410000][k]), acs_renter_share: v([52, 46, 41][k]),
      acs_bachelors_plus_pct: v([63, 57, 47][k]), acs_median_age: v([35.1, 36.0, 36.8][k]), acs_hh_income_100k_plus_pct: v([56, 51, 44][k]) };
  };
  return {
    lat, lon, tract: "tract:13089021201", county: "county:13089", cbsa: "cbsa:12060", state: "state:13",
    names: { "county:13089": "Demo County", "cbsa:12060": "Demo Metro", "state:13": "Demo State", "tract:13089021201": "Census Tract 212.01" },
    rings: [3, 5, 10].map((miles, k) => ({ miles, tracts: [24, 61, 190][k], values: ringVals(k) })),
    ring_periods: { acs_pop: { start: "2022-01-01", end: "2024-01-01" }, lodes_jobs: { start: "2019-01-01", end: "2024-01-01" } },
    poi_counts: counts, poi_near: near.sort((a, b) => a.mi - b.mi), poi_release: "demo",
  };
}

export const demoBoundaries: Boundaries = {
  kind: "geojson",
  urls: { state: "/demo/state.geojson", county: "/demo/county.geojson" },
  levels: ["state", "county"],
};

// Synthetic CMBS property rows for demo mode
const DEMO_LOANS: CmbsLoan[] = Array.from({ length: 60 }, (_, i) => {
  const places = [["county:48453", "Austin", "TX"], ["county:36061", "New York", "NY"], ["county:06037", "Los Angeles", "CA"],
    ["county:17031", "Chicago", "IL"], ["county:12086", "Miami", "FL"], ["county:04013", "Phoenix", "AZ"]];
  const types = ["OF", "MF", "RT", "IN", "LO", "MU", "SS", "HC"];
  const names = ["Plaza", "Tower", "Commons", "Apartments", "Center", "Business Park", "Marketplace", "Lofts", "Logistics Center", "Hotel"];
  const r = (k: number) => hash(`loan${i}:${k}`);
  const [geo, city, st] = places[Math.floor(r(1) * places.length)];
  const y = 2025 + Math.floor(r(3) * 8), m = 1 + Math.floor(r(4) * 12);
  const status = r(5) < 0.1 ? "3" : r(5) < 0.15 ? "5" : r(5) < 0.2 ? "B" : "0";
  return { property_name: `Demo ${names[Math.floor(r(2) * names.length)]} ${i + 1}`, city, state: st, geo_id: geo,
    ptype: types[Math.floor(r(6) * types.length)], balance: Math.round(5e6 + Math.pow(r(7), 2) * 2.5e8),
    maturity: `${y}-${String(m).padStart(2, "0")}-01`, status, dscr: Math.round((0.6 + r(8) * 2.2) * 100) / 100,
    occupancy: Math.round(60 + r(9) * 40), modified: r(10) < 0.08, report_end: "2026-11-30", trust_cik: "1000",
    asset_number: String(i + 1), deal: `DEMO 20${17 + Math.floor(r(11) * 8)}-C${Math.floor(r(12) * 30)}`,
    address: `${100 + i * 7} Main St`, zip: "00000", units: null, sqft: null, debt_yield: Math.round((0.04 + r(13) * 0.1) * 1000) / 1000,
    noi: null, value: Math.round(8e6 + Math.pow(r(7), 2) * 3.5e8), originator: "Demo Lender", servicer: "Demo Servicing",
    ss_since: status === "3" || status === "5" ? "2026-06-15" : null, workout: null, accession: null,
    ltv: Math.round((0.35 + r(14) * 0.8) * 100) / 100, split: r(15) < 0.3 };
});
