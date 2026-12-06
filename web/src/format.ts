import type { Metric } from "./types";

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

export function fmtValue(v: number | null | undefined, unit: string, short = false): string {
  if (v == null || !Number.isFinite(v)) return "–";
  const big = Math.abs(v) >= 10000;
  switch (unit) {
    case "usd":
    case "usd_chained":
      return (v < 0 ? "-$" : "$") + (short || Math.abs(v) >= 1e6 ? compact.format(Math.abs(v)) : whole.format(Math.abs(v)));
    case "percent":
      return `${v.toFixed(1)}%`;
    case "index":
      return v.toFixed(1);
    case "score":
      return v.toFixed(1);
    case "ratio":
      return v.toFixed(2);
    case "days":
      return `${Math.round(v)} days`;
    case "km":
      return `${v.toFixed(Math.abs(v) < 10 ? 1 : 0)} km`;
    case "mw":
      return `${short || Math.abs(v) >= 1e5 ? compact.format(v) : whole.format(v)} MW`;
    default:
      return short || Math.abs(v) >= 1e6 ? compact.format(v) : big ? whole.format(v) : v.toLocaleString("en-US", { maximumFractionDigits: 1 });
  }
}

export function fmtGrowth(v: number | null | undefined, m: Metric, annual: boolean): string {
  if (v == null || !Number.isFinite(v)) return "–";
  const sign = v > 0 ? "+" : "";
  if (m.growth === "diff") return `${sign}${v.toFixed(2)} pts${annual ? "/yr" : ""}`;
  return `${sign}${v.toFixed(annual ? 2 : 1)}%${annual ? "/yr" : ""}`;
}

export function fmtPeriod(p: string, freq: Metric["frequency"]): string {
  const d = new Date(p + "T00:00:00Z");
  const y = d.getUTCFullYear();
  if (freq === "annual") return String(y);
  if (freq === "quarterly") return `Q${Math.floor(d.getUTCMonth() / 3) + 1} ${y}`;
  if (freq === "monthly") return d.toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" });
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

export const LEVEL_NAMES: Record<string, string> = {
  nation: "United States", state: "States", cbsa: "Metros", county: "Counties", tract: "Census tracts",
};
export const LEVEL_SINGULAR: Record<string, string> = {
  nation: "Nation", state: "State", cbsa: "Metro", county: "County", tract: "Tract",
};

export function ordinal(n: number): string {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return n + (s[(v - 20) % 10] || s[v] || s[0]);
}

/** Period nearest to `years` before `end` among `periods` (sorted ascending). */
export function periodYearsBefore(periods: string[], end: string, years: number): string {
  const target = Date.parse(end) - years * 365.25 * 864e5;
  let best = periods[0];
  for (const p of periods) if (Math.abs(Date.parse(p) - target) < Math.abs(Date.parse(best) - target)) best = p;
  return best;
}

/** Flow layers rank the window total per 1,000 residents; dollars read better per resident. */
export const perResident = (m: Metric) => m.unit === "usd" || m.unit === "usd_chained";
export function fmtPerCap(per1k: number | null | undefined, m: Metric): string {
  if (per1k == null || !Number.isFinite(per1k)) return "–";
  return perResident(m) ? `${fmtValue(per1k / 1000, "usd")} per resident` : `${per1k.toFixed(1)} per 1k`;
}
export const perCapLabel = (m: Metric) => (perResident(m) ? "Per resident" : "Per 1,000 residents");
/** Thematic group for the layer picker */
export function groupOf(m: Metric): string {
  if (/^(rdc_|indeed_|ces_)/.test(m.metric_id)) return "Momentum (monthly & weekly)";
  if (/^(cmbs_|bk_)/.test(m.metric_id)) return "Credit & distress";
  if (/^(defense_|dod_)/.test(m.metric_id)) return "Defense industrial";
  if (/^(power_|dc_|ix_|isoq_|grid_)/.test(m.metric_id)) return "Power & data centers";
  if (/(_to_income|^acs_|_per_permit_)/.test(m.metric_id)) return "Affordability & supply";
  if (/^irs_|^pop_net/.test(m.metric_id)) return "Migration";
  if (/^nri_/.test(m.metric_id)) return "Climate & hazard risk";
  return m.role === "driver" ? "Drivers" : m.role === "outcome" ? "Housing outcomes" : "Context";
}

/** Layers built by Overlay itself (combined or parsed from raw filings), not available as a ready-made series elsewhere. */
export const isExclusive = (metricId: string) => /^(bk_|cmbs_|grid_|residents_per_permit|jobs_per_permit)/.test(metricId);
