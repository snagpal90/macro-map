import { Fragment, useEffect, useMemo, useState } from "react";
import { BANK_SEG_FIELDS, type Api, type Bank, type BankData, type BankSeg, type BankSegField, type BankWarn } from "./types";
import { fmtValue } from "./format";

type SortKey = "name" | "assets" | "lev" | "warn" | BankSegField;
type View = "flagged" | "all" | "nyc" | "warn";

/** Early warnings: things that tend to come before CRE losses. Thresholds in pipeline/loaders/fdic_banks.py (WARN). */
const WARNS: Record<BankWarn, { short: string; long: string }> = {
  cre_conc: { short: "CRE 3x + fast growth", long: "All CRE at 3x+ capital and up 50%+ in 3 years (the regulators' 2006 concentration test)" },
  cons_conc: { short: "Construction 1x", long: "Construction loans at 1x+ capital (the regulators' construction threshold)" },
  unreal: { short: "Securities losses", long: "Unrealized losses on AFS and HTM securities at 35%+ of Tier 1 capital" },
  wholesale: { short: "Wholesale funded", long: "FHLB advances plus brokered deposits at 25%+ of liabilities" },
  pd_rising: { short: "Past dues rising", long: "CRE 30-89 day past dues up 1pp+ in a quarter, to 1%+ of CRE loans" },
};
const warnsOf = (b: Bank) => b.warn ?? [];

const SEGS: { k: BankSeg; label: string; long: string; conc: string }[] = [
  { k: "mf", label: "Multifamily", long: "multifamily (5+ unit) loans", conc: "Multifamily loans" },
  { k: "cre", label: "Investor CRE", long: "loans on non-owner-occupied commercial property (office, retail, industrial, hotel and similar)", conc: "Investor CRE loans" },
  { k: "cons", label: "Construction", long: "construction and land development loans", conc: "Construction loans" },
  { k: "all", label: "All CRE", long: "commercial real estate loans in total: multifamily, investor CRE and construction (the regulators' concentration measure)", conc: "All CRE loans" },
];
const TIERS: Record<number, string> = {
  1: "Active distress, concentrated", 2: "Active distress, small book", 3: "Early warning, concentrated",
  4: "Concentrated, clean so far", 5: "Low concern", 0: "Not scored (small book)",
};
const IDX = Object.fromEntries(BANK_SEG_FIELDS.map((f, i) => [f, i])) as Record<BankSegField, number>;
const sv = (b: Bank, s: BankSeg, f: BankSegField): number | null => b.seg?.[s]?.[IDX[f]] ?? null;
const tierOf = (b: Bank, s: BankSeg) => sv(b, s, "tier") ?? 0;

const money = (v: number | null | undefined) => (v == null ? "–" : fmtValue(v, "usd", true));
const pct = (v: number | null | undefined, d = 1) => (v == null || !Number.isFinite(v) ? "–" : `${(v * 100).toFixed(d)}%`);
const pp = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "–" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}pp`);
const mult = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? "–" : `${v.toFixed(1)}x`);
const qOf = (d: string) => `Q${Math.floor((+d.slice(5, 7) - 1) / 3) + 1}-${d.slice(2, 4)}`;
const shortName = (n: string) => n.replace(/(\s+(Bank|National|Assn|Association|Na|N A|Usa|Fsb|Savings|&Trust|Trust|Co))+$/i, "").trim();

/** Every FDIC-insured bank's commercial real estate loans from call reports, scored for distress by loan type. */
export default function Banks({ api }: { api: Api }) {
  const [d, setD] = useState<BankData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [seg, setSeg] = useState<BankSeg>("mf");
  const [view, setView] = useState<View>("flagged");
  const [tier, setTier] = useState<number | null>(null);
  const [st, setSt] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: "nc", desc: true });
  const [open, setOpen] = useState<number | null>(null);
  const [limit, setLimit] = useState(200);

  useEffect(() => { api.banks().then(setD).catch((e) => setErr(String(e.message ?? e))); }, [api]);

  const segInfo = SEGS.find((s) => s.k === seg)!;
  const states = useMemo(() => [...new Set((d?.banks ?? []).map((b) => b.state))].filter(Boolean).sort(), [d]);
  const withBook = useMemo(() => (d?.banks ?? []).filter((b) => (sv(b, seg, "bal") ?? 0) > 0), [d, seg]);
  const flagged = useMemo(() => withBook.filter((b) => tierOf(b, seg) >= 1 && tierOf(b, seg) <= 3).length, [withBook, seg]);
  const warned = useMemo(() => withBook.filter((b) => warnsOf(b).length > 0).length, [withBook]);
  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const val = (b: Bank): string | number | null => sort.k === "name" ? b.name.toLowerCase() : sort.k === "assets" ? b.assets
      : sort.k === "lev" ? b.lev : sort.k === "warn" ? warnsOf(b).length : sv(b, seg, sort.k);
    return withBook.filter((b) => (view !== "flagged" || (tierOf(b, seg) >= 1 && tierOf(b, seg) <= 3)) && (view !== "nyc" || b.nyc) && (view !== "warn" || warnsOf(b).length > 0)
      && (tier == null || tierOf(b, seg) === tier) && (!st || b.state === st)
      && (!ql || `${b.name} ${b.city ?? ""} ${b.metro ?? ""} ${b.holding_co ?? ""}`.toLowerCase().includes(ql)))
      .sort((a, b) => {
        const x = val(a), y = val(b);
        if (x == null) return 1;
        if (y == null) return -1;
        return (x < y ? -1 : x > y ? 1 : 0) * (sort.desc ? -1 : 1);
      });
  }, [withBook, seg, view, tier, st, q, sort]);
  useEffect(() => setLimit(200), [seg, view, tier, st, q, sort]);

  const tr = (d?.trend ?? []).filter((t) => t.segment === seg);
  const last = tr[tr.length - 1];
  const yr = tr.length >= 5 ? tr[tr.length - 5] : null;
  const maxRate = Math.max(0.0001, ...tr.map((t) => t.nc / t.bal)) * 1.15;
  const exShort = (d?.meta?.ex_names?.[seg] ?? []).map(shortName).join(" and ");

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
            Every FDIC-insured bank's {segInfo.long}, from its call report{d?.meta ? ` (${d.meta.quarter})` : ""}: how big the book is against
            capital, how much is past due or not accruing, and the trend. These are loans the bank still holds. New quarters load on their own
            about 8 weeks after quarter-end.
          </div>
        </div>
        <div className="row gap">
          <div className="seg" role="tablist" aria-label="Loan type">
            {SEGS.map((s) => <button key={s.k} className={seg === s.k ? "on" : ""} onClick={() => setSeg(s.k)}>{s.label}</button>)}
          </div>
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
              <div><span className="muted small">{segInfo.label} loans at banks</span><b>{money(last.bal)}</b><span className="muted small">{withBook.length.toLocaleString()} banks hold some</span></div>
              <div><span className="muted small">Noncurrent (90+ days or nonaccrual)</span><b>{pct(last.nc / last.bal, 2)}</b>
                <span className="muted small">{money(last.nc)}{yr ? ` · ${pct(yr.nc / yr.bal, 2)} a year earlier` : ""}</span></div>
              <div><span className="muted small">Excluding {exShort || "the two largest"}</span><b>{pct(last.nc_ex / last.bal_ex, 2)}</b>
                <span className="muted small">{yr ? `${pct(yr.nc_ex / yr.bal_ex, 2)} a year earlier` : ""}</span></div>
              <div><span className="muted small">Banks flagged (tiers 1 to 3)</span><b>{flagged.toLocaleString()}</b><span className="muted small">on {segInfo.label} loans</span></div>
            </div>
            <div className="bank-trend" role="img" aria-label={`${segInfo.label} noncurrent rate by quarter, all banks and excluding the two largest problem books`}>
              <div className="muted small">Noncurrent rate by quarter · <i className="sw all" />all banks · <i className="sw ex" />excluding {exShort || "top two"}</div>
              {tr.map((t) => (
                <div key={t.repdte} className="bt-row">
                  <span className="muted small">{qOf(t.repdte)}</span>
                  <div>
                    <div className="bt-bar all" style={{ width: `${(t.nc / t.bal / maxRate) * 100}%` }}><span>{pct(t.nc / t.bal, 2)}</span></div>
                    <div className="bt-bar ex" style={{ width: `${(t.nc_ex / t.bal_ex / maxRate) * 100}%` }}><span>{pct(t.nc_ex / t.bal_ex, 2)}</span></div>
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div className="chips">
            <button className={"chip-btn" + (view === "flagged" ? " on" : "")} onClick={() => { setView("flagged"); setTier(null); }}>Distress candidates · {flagged}</button>
            <button className={"chip-btn" + (view === "warn" ? " on" : "")} onClick={() => { setView("warn"); setTier(null); setSort({ k: "warn", desc: true }); }}
              title="Banks tripping at least one forward-looking warning: fast CRE growth at high concentration, heavy construction, securities losses, wholesale funding, rising past dues">Early warnings · {warned}</button>
            <button className={"chip-btn" + (view === "nyc" ? " on" : "")} onClick={() => setView("nyc")} title="Headquartered in the New York metro with multifamily at least 15% of loans and $50M. A proxy: call reports don't identify rent-stabilized loans.">NYC metro multifamily lenders</button>
            <button className={"chip-btn" + (view === "all" ? " on" : "")} onClick={() => setView("all")}>All banks · {withBook.length.toLocaleString()}</button>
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
                {th("bal", "Loans")}{th("pct_cap", "/ capital", true, `${segInfo.conc} over Tier 1 capital plus loss allowance`)}
                {th("nc", "Noncurrent")}{th("nc_rate", "Noncurr. %")}{th("pd_rate", "30-89 days", true, "Early-stage delinquency, % of these loans")}
                {th("nc_chg_yoy", "Chg YoY", true, "Change in the noncurrent rate over four quarters")}
                {th("nco_rate", "Charge-offs", true, "Year-to-date net charge-offs, annualized, % of these loans")}
                {th("lev", "T1 leverage")}{th("warn", "Warnings", true, "Forward-looking warnings this bank trips (bank-wide, not per loan type). Open a row for detail.")}{th("assets", "Assets")}
              </tr></thead>
              <tbody>
                {rows.slice(0, limit).map((b) => {
                  const t = tierOf(b, seg);
                  const chg = sv(b, seg, "bal_chg_yoy");
                  const sc = sv(b, seg, "score");
                  return (
                    <Fragment key={b.cert}>
                      <tr className={open === b.cert ? "open" : ""} onClick={() => setOpen(open === b.cert ? null : b.cert)} style={{ cursor: "pointer" }}>
                        <td className="name">{b.name}<span className="muted small"> · {b.city ? `${b.city}, ` : ""}{b.state}</span>
                          {b.status !== "Active" && <span className="tag failed" title={b.status}>{b.status.split(";")[0]}</span>}{b.note && <span className="muted small"> · note</span>}</td>
                        <td className={`num tier t${t}`} title={TIERS[t]}>{t || "–"}</td>
                        <td className="num">{sc == null ? "–" : sc.toFixed(0)}</td>
                        <td className="num">{money(sv(b, seg, "bal"))}</td>
                        <td className="num">{mult(sv(b, seg, "pct_cap"))}</td>
                        <td className="num">{money(sv(b, seg, "nc"))}</td>
                        <td className="num">{pct(sv(b, seg, "nc_rate"))}</td>
                        <td className="num">{pct(sv(b, seg, "pd_rate"))}</td>
                        <td className="num">{pp(sv(b, seg, "nc_chg_yoy"))}</td>
                        <td className="num">{pct(sv(b, seg, "nco_rate"))}</td>
                        <td className="num">{pct(b.lev)}</td>
                        <td className="num" title={warnsOf(b).map((w) => WARNS[w].long).join("\n")}>{warnsOf(b).length ? <span className="tag warn">{warnsOf(b).length}</span> : "–"}</td>
                        <td className="num">{money(b.assets)}</td>
                      </tr>
                      {open === b.cert && (
                        <tr className="bank-detail"><td colSpan={13}>
                          <div><b>{TIERS[t]} on {segInfo.label}.</b> {b.status !== "Active" ? `${b.status}. ` : ""}
                            {b.holding_co ? `Holding company: ${b.holding_co}. ` : ""}{b.metro ? `${b.metro}. ` : ""}
                            {segInfo.label} is {pct(sv(b, seg, "pct_loans"))} of loans. Noncurrent rate a year ago {pct(sv(b, seg, "nc_rate_yr"))};
                            last quarter's change {pp(sv(b, seg, "nc_chg_q"))}. Book {chg == null ? "–" : `${chg >= 0 ? "up" : "down"} ${pct(Math.abs(chg), 0)}`} over the year.
                            {" "}Other loan types: {SEGS.filter((s) => s.k !== seg && sv(b, s.k, "bal")).map((s) =>
                              `${s.label} ${money(sv(b, s.k, "bal"))} (${pct(sv(b, s.k, "nc_rate"))} noncurrent, tier ${tierOf(b, s.k) || "n/a"})`).join("; ") || "none"}.
                            {" "}<a href={`https://banks.data.fdic.gov/bankfind-suite/bankfind/details/${b.cert}`} target="_blank" rel="noreferrer">FDIC record</a>
                            {b.website ? <> · <a href={b.website.startsWith("http") ? b.website : `https://${b.website}`} target="_blank" rel="noreferrer">website</a></> : null}</div>
                          <div className="bank-fwd"><span className="muted small">Forward signals (whole bank):</span>{" "}
                            All CRE {b.cre_growth_3y == null ? "growth n/a" : `${b.cre_growth_3y >= 0 ? "up" : "down"} ${pct(Math.abs(b.cre_growth_3y), 0)} in 3 years`} at {mult(sv(b, "all", "pct_cap"))} capital;
                            {" "}construction {mult(sv(b, "cons", "pct_cap"))} capital; unrealized securities losses {money(b.unreal_loss)} ({pct(b.unreal_pct_t1, 0)} of Tier 1);
                            {" "}FHLB plus brokered {pct(b.wholesale_pct, 0)} of liabilities; CRE 30-89 day rate {pp(sv(b, "all", "pd_chg_q"))} last quarter.
                            {warnsOf(b).length > 0 && <div className="chips">{warnsOf(b).map((w) => <span key={w} className="tag warn" title={WARNS[w].long}>{WARNS[w].short}</span>)}</div>}
                          </div>
                          {b.note && <div className="bank-note"><span className="muted small">Note on multifamily{b.note_as_of ? ` (written on ${b.note_as_of} data${b.note_as_of !== d.meta!.quarter ? ", may be out of date" : ""})` : ""}:</span> {b.note}</div>}
                        </td></tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
            {rows.length > limit && <div className="pad"><button className="chip-btn" onClick={() => setLimit(limit + 300)}>Show more ({(rows.length - limit).toLocaleString()} left)</button></div>}
            {rows.length === 0 && <div className="muted pad">No banks match.</div>}
            <div className="muted small pad">
              Source: FDIC BankFind (call reports), quarter ended {d.meta.repdte}; status checked {new Date(d.meta.updated_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })}.
              Investor CRE means loans on non-owner-occupied nonfarm nonresidential property; call reports don't split it by property type.
              Noncurrent means 90+ days past due or nonaccrual, which is not the same as a loss. Small books are lumpy.
              Score and tiers are Overlay Calc (construction counts as concentrated from 0.5x capital, all CRE from 3x, the regulators' guideline); notes are written by hand.
              Early warnings: the CRE and construction tests follow the regulators' 2006 guidance; the securities-loss, wholesale-funding and past-due thresholds are ours.
              Unrealized losses compare amortized cost to fair value; most banks under $700B don't count AFS losses against regulatory capital, and none count HTM.
            </div>
          </div>
        </>
      )}
    </div>
  );
}
