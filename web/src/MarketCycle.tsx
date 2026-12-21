import { useEffect, useMemo, useState } from "react";
import type { Api, CycleRow, MarketCycleData } from "./types";

/** Labels from the rent growth study's findings: momentum predicts, heavy supply breaks it. Thresholds in one place. */
export const RULES = {
  waitPipeline: 1.5,      // 5+ permits in the last 2 years, % of housing units
  waitRent6m: 0,          // multifamily rent still falling (6 months, annualised)
  contrarianBelowPeak: -3, contrarianRent6m: 1, contrarianPermitsVsPeak: -40,
  fading: -1.5,           // 6-month annualised minus 12-month, percentage points
  accelerating: 1,
};
export type Label = "core" | "contrarian" | "watch" | "wait" | "neutral";
const LABEL_NAME: Record<Label, string> = { core: "Core", contrarian: "Contrarian", watch: "Watch: fading", wait: "Wait", neutral: "–" };
const LABEL_WHY: Record<Label, string> = {
  core: "Rent growth above the median, supply at or below the median, gross yield at or above the median, and momentum not fading.",
  contrarian: `Rents at least ${-RULES.contrarianBelowPeak}% below their 5-year peak but turning up (6-month pace ${RULES.contrarianRent6m}%+), with apartment permits ${-RULES.contrarianPermitsVsPeak}%+ below the 2021-23 peak.`,
  watch: `Rent growth above the median, but the last 6 months are running ${-RULES.fading}+ points slower than the last 12.`,
  wait: `New supply is heavy (pipeline ${RULES.waitPipeline}%+ of the housing stock) or rents are still falling.`,
  neutral: "None of the above.",
};
const ORDER: Label[] = ["core", "contrarian", "watch", "neutral", "wait"];

function median(xs: (number | null)[]): number | null {
  const v = xs.filter((x): x is number => x != null && Number.isFinite(x)).sort((a, b) => a - b);
  if (!v.length) return null;
  const m = Math.floor(v.length / 2);
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

export function trend(r: CycleRow): string {
  const a = r.mf_rent_6m, b = r.mf_rent_12m;
  if (a == null || b == null) return "–";
  if (b < 0 && a > 0) return "Turning up";
  if (b > 0 && a < 0) return "Rolling over";
  if (a - b >= RULES.accelerating) return "Accelerating";
  if (a - b <= RULES.fading) return "Fading";
  return "Steady";
}

export function labelOf(r: CycleRow, med: { rent: number | null; pipe: number | null; yld: number | null }): Label {
  const p = r.pipeline_pct, r6 = r.mf_rent_6m, r12 = r.mf_rent_12m;
  if ((p != null && p >= RULES.waitPipeline) || (r6 != null && r6 < RULES.waitRent6m)) return "wait";
  if (r.rent_vs_peak != null && r.rent_vs_peak <= RULES.contrarianBelowPeak && r6 != null && r6 >= RULES.contrarianRent6m
      && r.permits_vs_peak != null && r.permits_vs_peak <= RULES.contrarianPermitsVsPeak) return "contrarian";
  const strong = r12 != null && med.rent != null && r12 >= med.rent;
  const fading = r6 != null && r12 != null && r6 - r12 <= RULES.fading;
  if (strong && fading) return "watch";
  if (strong && p != null && med.pipe != null && p <= med.pipe && r.gross_yield != null && med.yld != null && r.gross_yield >= med.yld) return "core";
  return "neutral";
}

type Key = "label" | "name" | "pop" | keyof Omit<CycleRow, "geo_id" | "code" | "name" | "pop">;
const pct = (v: number | null, d = 1, sign = true) => (v == null ? "–" : `${sign && v > 0 ? "+" : ""}${v.toFixed(d)}%`);
const popFmt = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : `${Math.round(n / 1e3)}k`);
const FLOORS = [250000, 500000, 1000000, 2000000];

/** Every metro's place in the multifamily cycle: momentum, the turn, supply, yield, and a label. */
export default function MarketCycle({ api, onOpenPlace }: { api: Api; onOpenPlace: (geoId: string) => void }) {
  const [d, setD] = useState<MarketCycleData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [floor, setFloor] = useState(1000000);
  const [only, setOnly] = useState<Label | null>(null);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ k: Key; desc: boolean }>({ k: "label", desc: false });
  useEffect(() => { api.marketCycle().then(setD).catch((e) => setErr(String(e.message ?? e))); }, [api]);

  const base = useMemo(() => (d?.rows ?? []).filter((r) => r.pop >= floor && r.mf_rent_12m != null), [d, floor]);
  const med = useMemo(() => ({ rent: median(base.map((r) => r.mf_rent_12m)), pipe: median(base.map((r) => r.pipeline_pct)),
    yld: median(base.map((r) => r.gross_yield)), r6: median(base.map((r) => r.mf_rent_6m)) }), [base]);
  const labelled = useMemo(() => base.map((r) => ({ r, label: labelOf(r, med) })), [base, med]);
  const counts = useMemo(() => Object.fromEntries(ORDER.map((l) => [l, labelled.filter((x) => x.label === l).length])), [labelled]);
  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const val = (x: { r: CycleRow; label: Label }): number | string | null =>
      sort.k === "label" ? ORDER.indexOf(x.label) * 1000 - (x.r.mf_rent_6m ?? -999) : sort.k === "name" ? x.r.name : (x.r[sort.k] as number | null);
    return labelled.filter((x) => (!only || x.label === only) && (!ql || x.r.name.toLowerCase().includes(ql)))
      .sort((a, b) => {
        const x = val(a), y = val(b);
        if (x == null) return 1;
        if (y == null) return -1;
        return (x < y ? -1 : x > y ? 1 : 0) * (sort.desc ? -1 : 1);
      });
  }, [labelled, only, q, sort]);

  const th = (k: Key, label: string, tip?: string, cls = "num") => (
    <th className={cls} title={tip} onClick={() => setSort((s) => ({ k, desc: s.k === k ? !s.desc : k !== "name" && k !== "label" }))}>
      {label}{sort.k === k ? (sort.desc ? " ↓" : " ↑") : ""}
    </th>
  );
  const a = d?.asof;

  return (
    <>
      <div className="screen-presets">
        <label className="chip"><select value={floor} onChange={(e) => setFloor(+e.target.value)} aria-label="Population floor">
          {FLOORS.map((f) => <option key={f} value={f}>{popFmt(f)}+ residents</option>)}
        </select></label>
        <div className="chips">
          <button className={"chip-btn" + (!only ? " on" : "")} onClick={() => setOnly(null)}>All {base.length}</button>
          {ORDER.filter((l) => l !== "neutral").map((l) => (
            <button key={l} className={"chip-btn" + (only === l ? " on" : "")} title={LABEL_WHY[l]} onClick={() => setOnly(only === l ? null : l)}>{LABEL_NAME[l]} {counts[l]}</button>
          ))}
        </div>
        <input className="input cycle-q" placeholder="Find a metro" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="muted small screen-why">
        From the rent growth study: recent rent momentum was the best predictor of the next 3 years, and heavy new supply is what broke it in 2021-23.
        Medians are across the {base.length} metros shown: 12-month rent {pct(med.rent)}, pipeline {pct(med.pipe, 2, false)} of stock, gross yield {pct(med.yld, 1, false)}.
        {only && <> <b>{LABEL_NAME[only]}:</b> {LABEL_WHY[only]}</>}
      </div>
      {err && <div className="error">{err}</div>}
      {!d && !err && <div className="muted pad">Loading…</div>}
      {d && d.rows.length === 0 && <div className="muted pad">The market cycle table fills in after the next data update.</div>}
      {rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr>
              {th("label", "Label", "Core, contrarian, watch or wait: hover the chips above for the rules", "")}
              {th("name", "Metro", undefined, "")}
              {th("mf_rent_3m", "3 mo", "Multifamily asking rent (Zillow), last 3 months, annualized")}
              {th("mf_rent_6m", "6 mo", "Multifamily asking rent (Zillow), last 6 months, annualized")}
              {th("mf_rent_12m", "12 mo", "Multifamily asking rent (Zillow), last 12 months")}
              <th title="6-month pace vs 12-month: accelerating, steady, fading, turning up or rolling over">Turn</th>
              {th("rent_vs_peak", "Vs peak", "Multifamily rent vs its highest month in the last 5 years")}
              {th("pipeline_pct", "Pipeline", "5+ unit permits in the last 2 years as % of all housing units: roughly what delivers next")}
              {th("permits_vs_peak", "Permits vs peak", "Latest year's 5+ unit permits vs the 2021-23 peak year")}
              {th("gross_yield", "Gross yield", "Zillow rent × 12 ÷ Zillow home value. Gross, single-family based, not a cap rate")}
              {th("jobs_12m", "Jobs 12 mo", "Payroll jobs, last 12 months (BLS CES)")}
              {th("pop", "Pop.")}
            </tr></thead>
            <tbody>{rows.map(({ r, label }) => (
              <tr key={r.geo_id} onClick={() => onOpenPlace(r.geo_id)}>
                <td><span className={`cycle-tag ${label}`} title={LABEL_WHY[label]}>{LABEL_NAME[label]}</span></td>
                <td className="place">{r.name}</td>
                <td className="num">{pct(r.mf_rent_3m)}</td>
                <td className="num">{pct(r.mf_rent_6m)}</td>
                <td className="num">{pct(r.mf_rent_12m)}</td>
                <td className="muted">{trend(r)}</td>
                <td className="num">{pct(r.rent_vs_peak)}</td>
                <td className="num">{pct(r.pipeline_pct, 2, false)}</td>
                <td className="num">{pct(r.permits_vs_peak, 0)}</td>
                <td className="num">{pct(r.gross_yield, 1, false)}</td>
                <td className="num">{pct(r.jobs_12m)}</td>
                <td className="num muted">{popFmt(r.pop)}</td>
              </tr>
            ))}</tbody>
          </table>
          {a && <div className="muted small pad">Data: Zillow multifamily rents to {a.mf_rent?.slice(0, 7) ?? "–"}; Census 5+ unit permits through {a.permits ?? "–"}; ACS housing units {a.housing_units ?? "–"}; BLS payroll jobs to {a.jobs?.slice(0, 7) ?? "–"}. Labels are rules, not forecasts; the study's edge was avoiding supply waves, not picking winners.</div>}
        </div>
      )}
    </>
  );
}
