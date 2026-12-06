import { CALC_TIP, isOverlayCalc } from "./format";
import type { Level, Metric } from "./types";

/** Curated starting points. Each one only sets up a view of the data: a layer, a window and a geography. No conclusions. */
export interface StartView { id: string; title: string; sub: string; metric: string; mode: "level" | "growth"; years?: number; geo: Level }
export const START_VIEWS: StartView[] = [
  { id: "jobs", title: "Fastest payroll job growth, last 12 months", sub: "Metros · BLS monthly payrolls", metric: "ces_payroll_jobs", mode: "growth", years: 1, geo: "cbsa" },
  { id: "supply", title: "New residents per permitted home, last 5 years", sub: "Metros · Census population and permits", metric: "residents_per_permit_5y", mode: "level", geo: "cbsa" },
  { id: "listings", title: "Change in active listings, last 3 months", sub: "Metros · Realtor.com monthly", metric: "rdc_active_listings", mode: "growth", years: 0.25, geo: "cbsa" },
  { id: "ch11", title: "Chapter 11 filings, last 12 months", sub: "Metros · US Courts", metric: "bk_ch11_12m", mode: "level", geo: "cbsa" },
  { id: "cmbs", title: "CMBS loans 30+ days late", sub: "Metros · SEC loan-level filings", metric: "cmbs_dq_pct", mode: "level", geo: "cbsa" },
  { id: "power", title: "Planned power capacity", sub: "Counties · EIA generator survey", metric: "power_planned_mw", mode: "level", geo: "county" },
];

interface Props { metrics: Metric[]; active: string | null; open: boolean; onToggle: () => void; onPick: (v: StartView) => void }

export default function StartHere({ metrics, active, open, onToggle, onPick }: Props) {
  const have = new Set(metrics.map((m) => m.metric_id));
  const views = START_VIEWS.filter((v) => have.has(v.metric));
  if (!views.length) return null;
  return (
    <section className="bar starthere">
      <button className="sh-head" onClick={onToggle} aria-expanded={open}>
        <span className="eyebrow">Start here · facts, no forecasts</span>
        <svg className={"chev" + (open ? " open" : "")} viewBox="0 0 12 12" aria-hidden="true"><path d="M3 4.5 L6 7.5 L9 4.5" /></svg>
      </button>
      {open && (
        <ul>
          {views.map((v) => (
            <li key={v.id}>
              <button className={"sh-view" + (active === v.id ? " on" : "")} onClick={() => onPick(v)}>
                <span className="sh-title">{v.title}{isOverlayCalc(v.metric) && <> <span className="excl" title={CALC_TIP}>Overlay Calc</span></>}</span>
                <span className="sh-sub">{v.sub}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
