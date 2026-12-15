import { Fragment, useEffect, useMemo, useState } from "react";
import type { Api, Bank, BankData } from "./types";
import { fmtValue } from "./format";

type SortKey = "name" | "state" | "score" | "tier" | "assets" | "mf" | "mf_pct_cap" | "nc" | "nc_rate" | "pd_rate" | "nc_chg_yoy" | "nco_rate" | "lev";
type View = "flagged" | "all" | "nyc";

const TIERS: Record<number, string> = {
  1: "Active distress, concentrated", 2: "Active distress, small book", 3: "Early warning, concentrated",
  4: "Concentrated, clean so far", 5: "Low concern", 0: "Not scored (small book)",
};
const money = (v: number | null | undefined) => (v == null ? "–" : fmtValue(v, "usd", true));
const pct = (v: number | null | undefined, d = 1) => (v == null || !Number.isFinite(v) ? "–" : `${(v * 100).toFixed(d)}%`);
const pp = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "–" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}pp`);
const mult = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "–" : `${v.toFixed(1)}x`);
const qOf = (d: string) => `Q${Math.floor((+d.slice(5, 7) - 1) / 3) + 1}-${d.slice(2, 4)}`;

/** Every FDIC-insured bank's multifamily loan book from call reports, scored for distress. */
export default function Banks({ api }: { api: Api }) {
  const [d, setD] = useState<BankData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [view, setView] = useState<View>("flagged");
  const [tier, setTier] = useState<number | null>(null);
  const [st, setSt] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: "nc", desc: true });
  const [open, setOpen] = useState<number | null>(null);
  const [limit, setLimit] = useState(200);

  useEffect(() => { api.banks().then(setD).catch((e) => setErr(String(e.message ?? e))); }, [api]);

  const states = useMemo(() => [...new Set((d?.banks ?? []).map((b) => b.state))].filter(Boolean).sort(), [d]);
  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const val = (b: Bank): string | number | null => sort.k === "name" ? b.name.toLowerCase() : sort.k === "state" ? b.state : b[sort.k];
    return (d?.banks ?? []).filter((b) => (view !== "flagged" || (b.tier >= 1 && b.tier <= 3)) && (view !== "nyc" || b.nyc)
      && (tier == null || b.tier === tier) && (!st || b.state === st)
      && (!ql || `${b.name} ${b.city ?? ""} ${b.metro ?? ""} ${b.holding_co ?? ""}`.toLowerCase().includes(ql)))
      .sort((a, b) => {
        const x = val(a), y = val(b);
        if (x == null) return 1;
        if (y == null) return -1;
        return (x < y ? -1 : x > y ? 1 : 0) * (sort.desc ? -1 : 1);
      });
  }, [d, view, tier, st, q, sort]);
  useEffect(() => setLimit(200), [view, tier, st, q, sort]);

  const tr = d?.trend ?? [];
  const last = tr[tr.length - 1];
  const yr = tr.length >= 5 ? tr[tr.length - 5] : null;
  const flagged = (d?.banks ?? []).filter((b) => b.tier >= 1 && b.tier <= 3).length;
  const maxRate = Math.max(0.0001, ...tr.map((t) => t.nc / t.mf)) * 1.15;
  const exNames = d?.meta?.ex_names ?? [];
  const exShort = exNames.map((n) => n.replace(/\b(Bank|National|Assn|Association|Na|N A|Fsb|Savings|&Trust|Trust|Co)\b/gi, "").replace(/\s+/g, " ").trim()).join(" and ");

  const th = (k: SortKey, label: string, num = true, title?: string) => (
    <th className={num ? "num" : ""} title={title} onClick={() => setSort((s) => ({ k, desc: s.k === k ? !s.desc : num }))}>
      {label}{sort.k === k ? (sort.desc ? " ↓" : " ↑") : ""}
    </th>
  );

  return (
    <div className="rankings distress banks">
      <div className="rank-toolbar">
        <div>
          <h2>Banks</h2>
          <div className="muted small">
            Every FDIC-insured bank's multifamily (5+ unit) loans from its call report{d?.meta ? `, ${d.meta.quarter}` : ""}: how big the book is
            against capital, how much is past due or not accruing, and the trend. New quarters load on their own about 8 weeks after quarter-end.
          </div>
        </div>
        <div className="row gap">
          <select className="input" value={st} onChange={(e) => setSt(e.target.value)} aria-label="State">
            <option value="">All states</option>
            {states.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <input className="input" placeholder="Search banks, cities or metros" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      {err && <div className="error">{err}</div>}
      {!d && !err && <div className="muted pad">Loading…</div>}
      {d && !d.meta && <div className="muted pad">No bank data yet. It appears after the next data update.</div>}
      {d?.meta && last && (
        <>
          <div className="bank-top">
            <div className="bank-cards">
              <div><span className="muted small">Bank multifamily loans</span><b>{money(last.mf)}</b><span className="muted small">{last.banks.toLocaleString()} banks filed</span></div>
              <div><span className="muted small">Noncurrent (90+ days or nonaccrual)</span><b>{pct(last.nc / last.mf, 2)}</b>
                <span className="muted small">{money(last.nc)}{yr ? ` · ${pct(yr.nc / yr.mf, 2)} a year earlier` : ""}</span></div>
              <div><span className="muted small">Excluding {exShort || "the two largest"}</span><b>{pct(last.nc_ex / last.mf_ex, 2)}</b>
                <span className="muted small">{yr ? `${pct(yr.nc_ex / yr.mf_ex, 2)} a year earlier` : ""}</span></div>
              <div><span className="muted small">Banks flagged (tiers 1 to 3)</span><b>{flagged.toLocaleString()}</b><span className="muted small">of those with a meaningful multifamily book</span></div>
            </div>
            <div className="bank-trend" role="img" aria-label="Noncurrent multifamily rate by quarter, all banks and excluding the two largest problem books">
              <div className="muted small">Noncurrent rate by quarter · <i className="sw all" />all banks · <i className="sw ex" />excluding {exShort || "top two"}</div>
              {tr.map((t) => (
                <div key={t.repdte} className="bt-row">
                  <span className="muted small">{qOf(t.repdte)}</span>
                  <div>
                    <div className="bt-bar all" style={{ width: `${(t.nc / t.mf / maxRate) * 100}%` }}><span>{pct(t.nc / t.mf, 2)}</span></div>
                    <div className="bt-bar ex" style={{ width: `${(t.nc_ex / t.mf_ex / maxRate) * 100}%` }}><span>{pct(t.nc_ex / t.mf_ex, 2)}</span></div>
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div className="chips">
            <button className={"chip-btn" + (view === "flagged" ? " on" : "")} onClick={() => { setView("flagged"); setTier(null); }}>Distress candidates · {flagged}</button>
            <button className={"chip-btn" + (view === "nyc" ? " on" : "")} onClick={() => setView("nyc")} title="Headquartered in the New York metro with multifamily at least 15% of loans and $50M. A proxy: call reports don't identify rent-stabilized loans.">NYC metro multifamily lenders</button>
            <button className={"chip-btn" + (view === "all" ? " on" : "")} onClick={() => setView("all")}>All banks · {d.banks.length.toLocaleString()}</button>
            <span className="muted small chip-sep">Tier</span>
            {[1, 2, 3, 4, 5, 0].map((t) => (
              <button key={t} className={"chip-btn" + (tier === t ? " on" : "")} title={TIERS[t]}
                onClick={() => { setTier(tier === t ? null : t); if (t > 3 || t === 0) setView("all"); }}>{t === 0 ? "n/a" : t}</button>
            ))}
          </div>
          <div className="table-wrap">
            <table className="rank-table distress-table bank-table">
              <thead><tr>
                {th("name", "Bank", false)}{th("tier", "Tier", true, "1 and 2: noncurrent 3%+; 3: early warning; 4: concentrated but clean; 5: low concern")}
                {th("score", "Score", true, "0 to 100: severity 50, concentration 25, trend 15, thin capital 10")}
                {th("mf", "MF loans")}{th("mf_pct_cap", "MF / capital", true, "Multifamily loans over Tier 1 capital plus loss allowance")}
                {th("nc", "Noncurrent")}{th("nc_rate", "Noncurr. %")}{th("pd_rate", "30-89 days", true, "Early-stage delinquency, % of multifamily loans")}
                {th("nc_chg_yoy", "Chg YoY", true, "Change in the noncurrent rate over four quarters")}
                {th("nco_rate", "Charge-offs", true, "Year-to-date net charge-offs, annualized, % of multifamily loans")}
                {th("lev", "T1 leverage")}{th("assets", "Assets")}
              </tr></thead>
              <tbody>
                {rows.slice(0, limit).map((b) => (
                  <Fragment key={b.cert}>
                    <tr className={open === b.cert ? "open" : ""} onClick={() => setOpen(open === b.cert ? null : b.cert)} style={{ cursor: "pointer" }}>
                      <td className="name">{b.name}<span className="muted small"> · {b.city ? `${b.city}, ` : ""}{b.state}</span>
                        {b.status !== "Active" && <span className="tag failed" title={b.status}>{b.status.split(";")[0]}</span>}{b.note && <span className="muted small"> · note</span>}</td>
                      <td className={`num tier t${b.tier}`} title={TIERS[b.tier]}>{b.tier || "–"}</td>
                      <td className="num">{b.score == null ? "–" : b.score.toFixed(0)}</td>
                      <td className="num">{money(b.mf)}</td>
                      <td className="num">{mult(b.mf_pct_cap)}</td>
                      <td className="num">{money(b.nc)}</td>
                      <td className="num">{pct(b.nc_rate)}</td>
                      <td className="num">{pct(b.pd_rate)}</td>
                      <td className="num">{pp(b.nc_chg_yoy)}</td>
                      <td className="num">{pct(b.nco_rate)}</td>
                      <td className="num">{pct(b.lev)}</td>
                      <td className="num">{money(b.assets)}</td>
                    </tr>
                    {open === b.cert && (
                      <tr className="bank-detail"><td colSpan={12}>
                        <div><b>{TIERS[b.tier]}.</b> {b.holding_co ? `Holding company: ${b.holding_co}. ` : ""}{b.metro ? `${b.metro}. ` : ""}
                          {b.status !== "Active" ? `${b.status}. ` : ""}Multifamily is {pct(b.mf_pct_loans)} of loans; all CRE is {mult(b.cre_pct_cap)} capital. Noncurrent rate a year ago {pct(b.nc_rate_yr)};
                          last quarter's change {pp(b.nc_chg_q)}. Multifamily book {b.mf_chg_yoy == null ? "–" : `${b.mf_chg_yoy >= 0 ? "up" : "down"} ${pct(Math.abs(b.mf_chg_yoy), 0)}`} over the year.
                          {" "}<a href={`https://banks.data.fdic.gov/bankfind-suite/bankfind/details/${b.cert}`} target="_blank" rel="noreferrer">FDIC record</a>
                          {b.website ? <> · <a href={b.website.startsWith("http") ? b.website : `https://${b.website}`} target="_blank" rel="noreferrer">website</a></> : null}</div>
                        {b.note && <div className="bank-note"><span className="muted small">Note{b.note_as_of ? ` (written on ${b.note_as_of} data${b.note_as_of !== d.meta!.quarter ? ", may be out of date" : ""})` : ""}:</span> {b.note}</div>}
                      </td></tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
            {rows.length > limit && <div className="pad"><button className="chip-btn" onClick={() => setLimit(limit + 300)}>Show more ({(rows.length - limit).toLocaleString()} left)</button></div>}
            {rows.length === 0 && <div className="muted pad">No banks match.</div>}
            <div className="muted small pad">
              Source: FDIC BankFind (call reports), quarter ended {d.meta.repdte}; status checked {new Date(d.meta.updated_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })}.
              Noncurrent means 90+ days past due or nonaccrual, which is not the same as a loss. Small books are lumpy: one loan can be a third of a $30M book.
              Score and tiers are Overlay Calc; notes are written by hand.
            </div>
          </div>
        </>
      )}
    </div>
  );
}
