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
    case "tons":
      return `${short || Math.abs(v) >= 1e6 ? compact.format(v) : whole.format(v)} t`;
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
  if (/^(freight|trade|air_cargo)_/.test(m.metric_id)) return "Freight & logistics";
  if (/^(hc|nh|ma)_|^medicare_|^acs_(65plus_)?(uninsured|private_ins|medicare|medicaid)_pct$/.test(m.metric_id)) return "Healthcare & senior housing";
  if (/^(towers|mobile)_/.test(m.metric_id)) return "Towers & wireless";
  if (/(_to_income|^acs_median_(hh_income|gross_rent|home_value)|_per_permit_)/.test(m.metric_id)) return "Affordability & supply";
  if (/^acs_/.test(m.metric_id)) return "People & households";
  if (/^irs_|^pop_net/.test(m.metric_id)) return "Migration";
  if (/^nri_/.test(m.metric_id)) return "Climate & hazard risk";
  return m.role === "driver" ? "Drivers" : m.role === "outcome" ? "Housing outcomes" : "Context";
}

/** How each layer Overlay calculates itself is built, in plain English: inputs, their sources and the formula. */
export const CALC: Record<string, string> = {
  residents_per_permit_5y: "Population change over 5 years to July (Census population estimates) ÷ housing units permitted over the 5 calendar years ending that year (Census building permits). Places with under 50 permits are left blank.",
  jobs_per_permit_5y: "Change in jobs over 5 years, annual average (BLS QCEW) ÷ housing units permitted over the same 5 years (Census building permits). Places with under 50 permits are left blank.",
  hc_operating_margin_pct: "(Net patient revenue − total operating expense) ÷ net patient revenue, summed over the area's acute care hospitals from Medicare cost reports (CMS HCRIS), by fiscal year end.",
  nh_occupancy_pct: "Average daily nursing home residents ÷ certified beds, both from CMS Care Compare, averaged over the year, as a percent.",
  rent_to_income_pct: "Median gross rent × 12 ÷ median household income, both from the same Census ACS 5-year estimate, as a percent.",
  value_to_income: "Median home value ÷ median household income, both from the same Census ACS 5-year estimate.",
  zhvi_to_income: "Zillow Home Value Index (ZHVI) ÷ median household income (Census ACS 5-year) for the same year.",
  grid_hv_sub_km: "Straight-line distance from each county's center to the nearest 230 kV+ substation. Substations = points where 230 kV+ transmission lines end (HIFLD, Dec 2021), merged within ~500 m, plus ORNL's substation list.",
  grid_ehv_sub_km: "Same as distance to a 230 kV+ substation, counting only 345 kV+ lines and substations (HIFLD, Dec 2021).",
  grid_hv_subs: "Count of 230 kV+ substation points (line end points from HIFLD Dec 2021, merged within ~500 m, plus ORNL's list) inside each county; metros and states add up their counties.",
  bk_business_12m: "Business bankruptcy cases filed in the 12 months to each quarter, read from the US Courts F-5A tables (by the debtor's county); metros and states add up their counties.",
  bk_ch11_12m: "Chapter 11 cases filed in the 12 months to each quarter, read from the US Courts F-5A tables (by the debtor's county); metros and states add up their counties.",
  bk_consumer_12m: "Non-business bankruptcy cases filed in the 12 months to each quarter, read from the US Courts F-5A tables (by the debtor's county); metros and states add up their counties.",
  freight_ramp_km: "Straight-line distance from each county's center to the nearest rail intermodal terminal (BTS NTAD TOFC/COFC facilities).",
  freight_port_km: "Straight-line distance from each county's center to the nearest USACE principal port with 1 million+ tons of foreign trade a year (BTS NTAD principal ports).",
  freight_airport_km: "Straight-line distance from each county's center to the nearest FAA Part 139 Class I airport (BTS NTAD aviation facilities).",
  cmbs_balance_usd: "Sum of current loan balances from public CMBS loan-level filings (SEC Form ABS-EE, newest report per deal), placed by property address; a multi-property loan's balance is split evenly across its properties.",
  cmbs_dq_pct: "Balance of loans 30+ days delinquent or past maturity and not paying off (CREFC status 1, 2, 3, 5, 6) ÷ total CMBS balance in the area, from SEC Form ABS-EE loan-level filings. Blank with fewer than 3 loans.",
  cmbs_late_pct: "Balance of loans delinquent, in grace, under 30 days late, or matured and still paying (CREFC status 1-6, A, B) ÷ total CMBS balance in the area (SEC Form ABS-EE). Blank with fewer than 3 loans.",
  cmbs_maturing_12m_pct: "Balance of loans with a maturity date in the next 12 months ÷ total CMBS balance in the area (SEC Form ABS-EE). Blank with fewer than 3 loans.",
  cmbs_dscr: "Balance-weighted average of each loan's most recently reported NOI debt service coverage (SEC Form ABS-EE). Blank with fewer than 3 loans.",
};
export const isOverlayCalc = (metricId: string) => metricId in CALC;
export const CALC_TIP = "Calculated by Overlay from public sources";
