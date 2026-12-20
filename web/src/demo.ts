// Made-up data for trying the app without a database. Every number here is synthetic.
import type { Api, Boundaries, CmbsLoan, Frame, Idea, Level, Metric, PeerStat, Place } from "./types";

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
  if ([...names.keys()].some((k) => k.startsWith(level + ":"))) return;
  const fc = await (await fetch(`/demo/${level}.geojson`)).json();
  for (const f of fc.features) names.set(`${level}:${f.properties.GEOID}`, f.properties.NAME);
}
async function codes(level: Level) {
  await loadNames(level);
  return [...names.keys()].filter((k) => k.startsWith(level + ":")).map((k) => k.split(":")[1]);
}

const delay = <T,>(v: T) => new Promise<T>((r) => setTimeout(() => r(v), 60));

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
  cmbsLoans: (f) => {
    const horizon = (m: number) => { const d = new Date(); d.setMonth(d.getMonth() + m); return d.toISOString().slice(0, 10); };
    const geoOk = (l: CmbsLoan) => !f.geo || f.geo === "nation:US" || l.geo_id === f.geo
      || (f.geo.startsWith("state:") && (l.geo_id ?? "").startsWith("county:" + f.geo.slice(6)));
    const DQ = ["1", "2", "3", "5", "6"], LATE = [...DQ, "4", "A", "B"];
    const base = DEMO_LOANS.filter((l) => geoOk(l)
      && (f.months == null || (l.maturity ?? "9999") <= horizon(f.months))
      && (f.maxDscr == null || (l.dscr != null && l.dscr < f.maxDscr))
      && (!f.status || (f.status === "dq" ? DQ : LATE).includes(l.status ?? "")));
    const rows = base.filter((l) => !f.ptype || l.ptype === f.ptype).sort((a, b) => b.balance - a.balance);
    const sum = (xs: CmbsLoan[]) => xs.reduce((a, l) => a + l.balance, 0);
    const types = new Map<string, CmbsLoan[]>();
    for (const l of base) types.set(l.ptype ?? "ZZ", [...(types.get(l.ptype ?? "ZZ") ?? []), l]);
    return delay({
      as_of: "2026-11-30",
      summary: { properties: rows.length, loans: rows.length, balance: sum(rows),
        maturing_12m: sum(rows.filter((l) => (l.maturity ?? "9999") <= horizon(12))), dq: sum(rows.filter((l) => DQ.includes(l.status ?? ""))) },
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
    asset_number: String(i + 1), deal: `DEMO 20${17 + Math.floor(r(11) * 8)}-C${Math.floor(r(12) * 30)}` };
});
