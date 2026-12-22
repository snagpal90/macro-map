// Market overview: the figures shown for a metro, the facts a written story may quote, and the story's own shape.
// Every figure in a story is a reference ({f:id}) to a fact saved with it, so the writer can't mistype a number;
// every outside claim is a reference ([s:id]) to a source that the writer really opened or was shown.
import { fmtGrowth, fmtPeriod, fmtValue, ordinal } from "./format";
import { primaryStat, scorePlace, type Score, type Stat } from "./scorecard";
import type { CycleRow, MarketCycleData, MetroCounty, Metric, PeerDist, Place } from "./types";

export interface Fact { label: string; text: string; source: string; period: string }
export interface StorySource { id: string; title: string; publisher: string; url: string | null; date: string }
export interface StoryBlock { kind: "evidence" | "judgment"; text: string }
export interface StoryNews { date: string; category: string; title: string; text: string; effect: "helps" | "hurts" | "mixed"; source: string }
/** What the writer returns */
export interface StoryDraft {
  headline: string;
  summary: string;
  sections: { title: string; blocks: StoryBlock[] }[];
  news: StoryNews[];
  bear: StoryBlock[];
  change_view: StoryBlock[];
  sources: StorySource[];
}
/** What is saved: the draft, the figures it quotes as they stood that day, and how it was written */
export interface OverviewDoc extends StoryDraft {
  version: 1;
  geo_id: string;
  written_at: string;
  written_by: string;
  facts: Record<string, Fact>;
  cost_usd: number | null;
  searches: number | null;
}

/** Metros where the written story is switched on. Virginia Beach-Norfolk is the pilot; add ids here to extend it. */
export const STORY_METROS = new Set(["cbsa:47260"]);

// ---- The numbers ----
export const GROUPS: { title: string; metrics: string[]; cycle?: (keyof typeof CYCLE)[] }[] = [
  { title: "Rents and home prices", metrics: ["zori_mf", "zori", "zhvi", "rdc_active_listings", "rdc_days_on_market", "rdc_price_cut_share"], cycle: ["mf_rent_6m", "rent_vs_peak", "gross_yield"] },
  { title: "Supply", metrics: ["permits_units_5plus", "permits_units", "residents_per_permit_5y"], cycle: ["pipeline_pct", "permits_vs_peak"] },
  { title: "Jobs and income", metrics: ["ces_payroll_jobs", "qcew_employment", "qcew_avg_weekly_wage", "indeed_postings_index", "bea_real_gdp", "bea_personal_income"] },
  { title: "People", metrics: ["pop_total", "pop_net_domestic_mig", "pop_net_intl_mig"] },
  { title: "Affordability", metrics: ["acs_median_hh_income", "acs_median_gross_rent", "rent_to_income_pct", "value_to_income", "acs_renter_share"] },
  { title: "Defense", metrics: ["dod_contracts", "dod_subcontracts", "defense_mfg_jobs"] },
  { title: "Distress", metrics: ["bk_business_12m", "bk_ch11_12m", "bk_consumer_12m"] },
];

/** Market cycle figures (pipeline/market_cycle.py): name, how it reads, source, and which date it is as of */
export const CYCLE = {
  mf_rent_6m: { name: "Apartment rent, last 6 months, annualized", source: "Zillow ZORI, multifamily", asof: "mf_rent" },
  mf_rent_12m: { name: "Apartment rent, last 12 months", source: "Zillow ZORI, multifamily", asof: "mf_rent" },
  rent_vs_peak: { name: "Apartment rent vs its 5-year peak", source: "Zillow ZORI, multifamily", asof: "mf_rent" },
  gross_yield: { name: "Gross rental yield (rent × 12 ÷ home value, not a cap rate)", source: "Overlay, from Zillow ZORI and ZHVI", asof: "mf_rent" },
  pipeline_pct: { name: "Apartment pipeline: last 2 years of 5+ unit permits, % of all homes", source: "Overlay, from Census permits and ACS", asof: "permits" },
  permits_vs_peak: { name: "Apartment permits vs their 2021-23 peak", source: "Census Building Permits Survey", asof: "permits" },
} as const;
const SIGNED = new Set(["mf_rent_6m", "mf_rent_12m", "rent_vs_peak", "permits_vs_peak"]);

export interface Row {
  id: string; name: string; metric: Metric | null; value: string; period: string;
  change: string | null; changeLabel: string; sign: number; us: string | null; usChange: string | null;
  score: Score | null; points: [string, number][]; source: string; url: string | null;
}

/** Migration, births and deaths run July to June and are stored at the July they start, so name the year they end */
export function periodOf(m: Metric, p: string): string {
  if (/^pop_net_|^pop_(births|deaths)$/.test(m.metric_id)) return `12 months to Jun ${Number(p.slice(0, 4)) + 1}`;
  if (/^acs_|_to_income/.test(m.metric_id)) return `${Number(p.slice(0, 4)) - 4}-${p.slice(2, 4)}`;
  return fmtPeriod(p, m.frequency);
}

/** The value one year before the last point: the nearest reading within 20 days */
export function yearAgo(pts: [string, number][]): number | null {
  const last = pts[pts.length - 1];
  if (!last) return null;
  const t = new Date(last[0] + "T00:00:00Z");
  t.setUTCFullYear(t.getUTCFullYear() - 1);
  let best: [string, number] | null = null;
  for (const p of pts) if (!best || Math.abs(Date.parse(p[0]) - t.getTime()) < Math.abs(Date.parse(best[0]) - t.getTime())) best = p;
  return best && Math.abs(Date.parse(best[0]) - t.getTime()) <= 20 * 864e5 ? best[1] : null;
}

function yearChange(pts: [string, number][] | undefined, m: Metric): [string, number] | null {
  if (!pts?.length || m.growth === "none") return null;
  const now = pts[pts.length - 1][1], then = yearAgo(pts);
  if (then == null) return null;
  if (m.growth === "diff") {
    const d = now - then;
    return [m.unit === "percent" ? fmtGrowth(d, m, false) : `${d > 0 ? "+" : ""}${fmtValue(d, m.unit)}`, Math.sign(d)];
  }
  if (then <= 0) return null;
  const g = 100 * (now / then - 1);
  return [`${signed(g)}%`, Math.sign(Number(g.toFixed(1)))];
}
export const signed = (v: number) => { const r = Number(v.toFixed(1)); return `${r > 0 ? "+" : ""}${(r || 0).toFixed(1)}`; };

export interface OverviewData {
  place: Place; us: Place | null; metrics: Metric[];
  /** Peer percentiles over 1 year and over 5 years */
  peers1: PeerDist | null; peers5: PeerDist | null;
  cycle: MarketCycleData | null; counties: MetroCounty[];
}

const isAnnual = (m: Metric) => m.frequency === "annual";

export function buildRows(d: OverviewData): { title: string; rows: Row[]; cycle: { id: string; name: string; value: string; period: string; source: string; rank: string | null }[] }[] {
  const byId = new Map(d.metrics.map((m) => [m.metric_id, m]));
  const s1 = scorePlace(d.place, d.metrics, d.peers1), s5 = scorePlace(d.place, d.metrics, d.peers5);
  const c = d.cycle?.rows.find((r) => r.geo_id === d.place.geo_id) ?? null;
  return GROUPS.map((g) => ({
    title: g.title,
    rows: g.metrics.flatMap((id): Row[] => {
      const m = byId.get(id), pts = d.place.series[id];
      if (!m || !pts?.length) return [];
      const last = pts[pts.length - 1];
      const usPts = d.us?.series[id], usLast = usPts?.[usPts.length - 1];
      const stat: Stat = primaryStat(m);
      // Annual counts jump around, so their trend and rank use 5 years; everything faster uses 1 year
      const long = isAnnual(m) && stat === "growth";
      const score = (long ? s5 : s1).get(id)?.[stat] ?? null;
      const yr = long && score ? ([`${signed(score.x)}% a year`, Math.sign(score.x)] as [string, number]) : yearChange(pts, m);
      const usCh = long ? null : yearChange(usPts, m);
      const price = m.growth === "diff" || /^(zori|zhvi|acs_median|qcew_avg)/.test(id);
      return [{
        id, name: m.name, metric: m, value: id === "pop_total" ? last[1].toLocaleString("en-US") : fmtValue(last[1], m.unit), period: periodOf(m, last[0]),
        change: yr?.[0] ?? null, changeLabel: long ? "5 years" : "1 year", sign: yr?.[1] ?? 0,
        us: usLast && price ? fmtValue(usLast[1], m.unit) : null, usChange: usCh?.[0] ?? null,
        score, points: pts, source: m.source, url: m.source_url,
      }];
    }),
    cycle: c ? (g.cycle ?? []).flatMap((k) => {
      const v = c[k as keyof CycleRow] as number | null;
      return v == null ? [] : [{ id: `cycle.${k}`, name: CYCLE[k].name, value: cyclePct(k, v), period: cycleDate(d.cycle, k), source: CYCLE[k].source, rank: k === "rent_vs_peak" ? null : cycleRank(d.cycle!, k, c.geo_id) }];
    }) : [],
  })).filter((g) => g.rows.length || g.cycle.length);
}

const cyclePct = (k: string, v: number) => `${SIGNED.has(k) && v > 0 ? "+" : ""}${v.toFixed(k === "pipeline_pct" ? 2 : 1)}%`;
function cycleDate(c: MarketCycleData | null, k: keyof typeof CYCLE): string {
  const p = c?.asof?.[CYCLE[k].asof];
  return !p ? "" : p.length === 4 ? p : fmtPeriod(p, "monthly");
}
/** "4th highest of 199" among metros with 250,000+ residents */
function cycleRank(c: MarketCycleData, k: string, geo: string): string | null {
  const v = c.rows.filter((r) => r.pop >= 250000 && r[k as keyof CycleRow] != null)
    .sort((a, b) => (b[k as keyof CycleRow] as number) - (a[k as keyof CycleRow] as number));
  const i = v.findIndex((r) => r.geo_id === geo);
  if (i < 0) return null;
  const low = i >= v.length / 2, n = low ? v.length - i : i + 1;
  return `${n === 1 ? "" : ordinal(n) + " "}${low ? "lowest" : "highest"} of ${v.length} metros`;
}

export const COUNTY_METRICS = ["pop_total", "zori", "zhvi", "permits_units_5plus", "qcew_employment", "laus_unemployment_rate", "acs_renter_share", "acs_median_hh_income"];
export const shortPlace = (n: string) => n.replace(/,.*$/, "").replace(/ city$/, "");
export const slug = (n: string) => shortPlace(n).toLowerCase().replace(/[^a-z0-9]+/g, "_");
export function countyChange(v: [string, number, number | null] | undefined): number | null {
  return v && v[2] != null && v[2] > 0 ? 100 * (v[1] / v[2] - 1) : null;
}

/** Everything a story may quote, by id: figure.what. The writer gets this list; the page prints the text. */
export function buildFacts(d: OverviewData): Record<string, Fact> {
  const f: Record<string, Fact> = {};
  const c = d.cycle?.rows.find((r) => r.geo_id === d.place.geo_id);
  for (const g of buildRows(d)) for (const r of g.rows) {
    const base = { source: r.source, period: r.period };
    f[r.id] = { ...base, label: r.name, text: r.value };
    if (r.change) f[`${r.id}.chg`] = { ...base, label: `${r.name}, change over ${r.changeLabel}`, text: r.change };
    if (r.us) f[`${r.id}.us`] = { ...base, label: `${r.name}, United States`, text: r.us };
    if (r.usChange) f[`${r.id}.us_chg`] = { ...base, label: `${r.name}, United States, change over 1 year`, text: r.usChange };
    if (r.score) f[`${r.id}.pct`] = { ...base, label: `${r.name}, rank among metros with 250,000+ residents`, text: `${ordinal(Math.round(r.score.pct))} percentile of ${r.score.peers} metros` };
  }
  if (c) for (const k of Object.keys(CYCLE) as (keyof typeof CYCLE)[]) {
    const v = c[k as keyof CycleRow] as number | null;
    if (v == null) continue;
    const base = { source: CYCLE[k].source, period: cycleDate(d.cycle, k) };
    f[`cycle.${k}`] = { ...base, label: CYCLE[k].name, text: cyclePct(k, v) };
    const rank = k === "rent_vs_peak" ? null : cycleRank(d.cycle!, k, c.geo_id);
    if (rank) f[`cycle.${k}.rank`] = { ...base, label: `${CYCLE[k].name}, rank`, text: rank };
  }
  // The low and high points that explain the cycle: peak apartment permits, and jobs a year ago at their recent low
  const permits = d.place.series["permits_units_5plus"] ?? [];
  const peak = permits.filter((p) => p[0] >= "2021" && p[0] < "2024").sort((a, b) => b[1] - a[1])[0];
  if (peak) f["permits_units_5plus.peak"] = { label: "Apartment units permitted, 2021-23 peak year", text: fmtValue(peak[1], "units"), source: "Census Building Permits Survey", period: peak[0].slice(0, 4) };
  const jobs = (d.place.series["ces_payroll_jobs"] ?? []).slice(-13);
  const low = [...jobs].sort((a, b) => a[1] - b[1])[0];
  if (low) f["ces_payroll_jobs.low"] = { label: "Payroll jobs, low point of the last 12 months", text: fmtValue(low[1], "jobs"), source: "BLS CES", period: fmtPeriod(low[0], "monthly") };
  const mig = d.place.series["pop_net_domestic_mig"] ?? [];
  const m = d.metrics.find((x) => x.metric_id === "pop_net_domestic_mig");
  if (m) for (const p of mig.slice(-5, -1)) f[`pop_net_domestic_mig.${Number(p[0].slice(0, 4)) + 1}`] = { label: m.name, text: fmtValue(p[1], m.unit), source: m.source, period: periodOf(m, p[0]) };
  // Cities and counties in the metro with 90,000+ residents
  for (const p of d.counties) {
    if ((p.vals["pop_total"]?.[1] ?? 0) < 90000) continue;
    for (const id of COUNTY_METRICS) {
      const v = p.vals[id], cm = d.metrics.find((x) => x.metric_id === id);
      if (!v || !cm) continue;
      const base = { source: cm.source, period: periodOf(cm, v[0]) };
      f[`${slug(p.name)}.${id}`] = { ...base, label: `${shortPlace(p.name)}: ${cm.name}`, text: fmtValue(v[1], cm.unit) };
      const ch = countyChange(v);
      if (ch != null && ["zori", "zhvi", "qcew_employment"].includes(id)) f[`${slug(p.name)}.${id}.chg`] = { ...base, label: `${shortPlace(p.name)}: ${cm.name}, change over 1 year`, text: `${signed(ch)}%` };
    }
  }
  // The same figure without its sign, for sentences that already say "up", "fell" or "left"
  for (const [id, x] of Object.entries(f)) if (/^[+-]\d/.test(x.text)) f[`${id}.size`] = { ...x, text: x.text.slice(1) };
  return f;
}

// ---- Checking a story ----
const TOKEN = /\{f:([^}\s]+)\}|\[s:([^\]\s]+)\]/g;
export const refs = (text: string) => {
  const facts: string[] = [], sources: string[] = [];
  for (const m of text.matchAll(TOKEN)) (m[1] ? facts : sources).push(m[1] ?? m[2]);
  return { facts, sources };
};
export const storyTexts = (d: StoryDraft) => [d.headline, d.summary, ...d.sections.flatMap((s) => s.blocks.map((b) => b.text)),
  ...d.news.map((n) => n.text), ...d.bear.map((b) => b.text), ...d.change_view.map((b) => b.text)];

const cleanUrl = (u: string) => { try { const x = new URL(u); x.hash = ""; return x.href.replace(/\/$/, ""); } catch { return ""; } };

/** Keeps only sources the writer was really shown (seen), only news with one of them, and only the facts quoted. */
export function checkDraft(raw: unknown, facts: Record<string, Fact>, seen: Set<string>, notes: StorySource[]): { draft: StoryDraft; facts: Record<string, Fact>; dropped: number } {
  const r = raw as StoryDraft;
  const str = (x: unknown): x is string => typeof x === "string";
  const block = (b: StoryBlock) => b && str(b.text) && (b.kind === "evidence" || b.kind === "judgment");
  if (!r || !str(r.headline) || !str(r.summary) || !Array.isArray(r.sections) || !Array.isArray(r.news) || !Array.isArray(r.sources)
    || !Array.isArray(r.bear) || !Array.isArray(r.change_view) || !r.sections.every((s) => str(s.title) && Array.isArray(s.blocks) && s.blocks.every(block))
    || ![...r.bear, ...r.change_view].every(block)) throw new Error("The story came back incomplete, so nothing was saved. Try again.");
  const known = new Set([...seen].map(cleanUrl));
  const good = r.sources.filter((s) => s && str(s.id) && str(s.url) && /^https?:/.test(s.url!) && known.has(cleanUrl(s.url!)));
  const ids = new Set([...good, ...notes].map((s) => s.id));
  const used: Record<string, Fact> = {};
  const fix = (t: string) => t.replace(TOKEN, (tok, f: string | undefined, s: string | undefined) => {
    if (f) { if (facts[f]) { used[f] = facts[f]; return tok; } return "(figure not available)"; }
    return ids.has(s!) ? tok : "";
  });
  const fixB = (bs: StoryBlock[]) => bs.map((b) => ({ kind: b.kind, text: fix(b.text) }));
  const news = r.news.filter((n) => str(n.title) && str(n.text) && ids.has(n.source)).map((n) => ({ ...n, text: fix(n.text) }));
  const draft: StoryDraft = { headline: fix(r.headline), summary: fix(r.summary), sections: r.sections.map((s) => ({ title: s.title, blocks: fixB(s.blocks) })),
    news, bear: fixB(r.bear), change_view: fixB(r.change_view), sources: [] };
  const cited = new Set([...storyTexts(draft).flatMap((t) => refs(t).sources), ...news.map((n) => n.source)]);
  draft.sources = [...good, ...notes].filter((s) => cited.has(s.id));
  return { draft, facts: used, dropped: r.sources.length - good.length };
}

/** Evidence that points at neither a source nor an Overlay figure gets flagged on the page */
export const unsourced = (b: StoryBlock) => b.kind === "evidence" && !/\{f:|\[s:/.test(b.text);
