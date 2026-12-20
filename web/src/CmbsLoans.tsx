import { useEffect, useMemo, useState } from "react";
import { fmtValue, LEVEL_SINGULAR } from "./format";
import type { Api, CmbsFilter, CmbsLoan, CmbsLoanList, Level, SearchHit } from "./types";

export const PTYPES: Record<string, string> = {
  MF: "Multifamily", OF: "Office", RT: "Retail", IN: "Industrial", WH: "Warehouse", LO: "Hotel", MU: "Mixed use",
  HC: "Healthcare", SS: "Self storage", MH: "Manufactured housing", CH: "Co-op housing", OT: "Other", SE: "Securities", ZZ: "Not reported",
};
const STATUS: Record<string, string> = {
  "0": "Current", A: "In grace period", B: "Under 30 days late", "1": "30-59 days late", "2": "60-89 days late",
  "3": "90+ days late", "4": "Matured, still paying", "5": "Matured, not paying", "6": "120+ days late",
};
const DQ = new Set(["1", "2", "3", "5", "6"]);
const LATE = new Set([...DQ, "4", "A", "B"]);
const MATURITY: [string, number | null][] = [["Any", null], ["Past due", 0], ["6M", 6], ["12M", 12], ["24M", 24]];
const DSCR: [string, number | null][] = [["Any", null], ["Under 1.25", 1.25], ["Under 1.0", 1.0]];
const STATUSES: [string, CmbsFilter["status"]][] = [["Any", null], ["Any lateness", "late"], ["30+ days", "dq"]];

const fmtDate = (s: string | null) => (s ? new Date(s + "T00:00:00Z").toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" }) : "–");
const occ = (v: number | null) => (v == null ? "–" : `${Math.round(v <= 1.5 ? v * 100 : v)}%`);
const money = (v: number) => fmtValue(v, "usd", true);

type SortKey = "balance" | "maturity" | "dscr" | "occupancy";

interface Props {
  api: Api;
  /** The place picked on the map (state, metro or county), or null for the whole US */
  place: { geo_id: string; name: string } | null;
  onPlace: (geoId: string | null) => void;
}

/** Property-level CMBS loans from the trusts' monthly SEC filings, filterable by place, type, maturity, DSCR and status. */
export default function CmbsLoans({ api, place, onPlace }: Props) {
  const [ptype, setPtype] = useState<string | null>(null);
  const [months, setMonths] = useState<number | null>(12);
  const [maxDscr, setMaxDscr] = useState<number | null>(null);
  const [status, setStatus] = useState<CmbsFilter["status"]>(null);
  const [q, setQ] = useState("");
  const [placeQ, setPlaceQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "balance", desc: true });
  const [data, setData] = useState<CmbsLoanList | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const geo = place && /^(state|cbsa|county):/.test(place.geo_id) ? place.geo_id : null;

  useEffect(() => {
    let live = true;
    setData(null);
    setErr(null);
    api.cmbsLoans({ geo, ptype, months, maxDscr, status })
      .then((d) => live && setData(d)).catch((e) => live && setErr(String(e.message ?? e)));
    return () => { live = false; };
  }, [api, geo, ptype, months, maxDscr, status]);

  useEffect(() => {
    if (placeQ.trim().length < 2) { setHits([]); return; }
    const t = setTimeout(() => api.search(placeQ.trim()).then(setHits).catch(() => setHits([])), 200);
    return () => clearTimeout(t);
  }, [api, placeQ]);

  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const out = (data?.rows ?? []).filter((r) => !ql || `${r.property_name ?? ""} ${r.city ?? ""} ${r.state ?? ""} ${r.deal ?? ""}`.toLowerCase().includes(ql));
    const val = (r: CmbsLoan) => (sort.key === "maturity" ? (r.maturity ? Date.parse(r.maturity) : null) : r[sort.key]);
    return out.slice().sort((a, b) => {
      const va = val(a), vb = val(b);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return sort.desc ? vb - va : va - vb;
    });
  }, [data, q, sort]);

  function head(key: SortKey, label: string) {
    const on = sort.key === key;
    return (
      <th className={"num sortable" + (on ? " on" : "")} onClick={() => setSort({ key, desc: on ? !sort.desc : key !== "maturity" })}>
        {label}{on ? (sort.desc ? " ↓" : " ↑") : ""}
      </th>
    );
  }

  function csv() {
    const cols = ["Property", "City", "State", "Type", "Allocated balance", "Maturity", "Status", "DSCR", "Occupancy", "Deal", "Loan no.", "Reported"];
    const esc = (v: unknown) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
    const lines = rows.map((r) => [r.property_name, r.city, r.state, PTYPES[r.ptype ?? "ZZ"] ?? r.ptype, Math.round(r.balance), r.maturity,
      STATUS[r.status ?? ""] ?? r.status, r.dscr, r.occupancy == null ? null : Math.round(r.occupancy <= 1.5 ? r.occupancy * 100 : r.occupancy),
      r.deal, r.asset_number, r.report_end].map(esc).join(","));
    const blob = new Blob([[cols.join(","), ...lines].join("\n")], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `cmbs-loans${place ? "-" + place.name.split(",")[0].toLowerCase().replace(/\W+/g, "-") : ""}.csv`;
    a.click();
  }

  const s = data?.summary;
  return (
    <>
      <div className="rank-toolbar">
        <div>
          <h2>CMBS loans{place && geo ? ` in ${place.name.split(",")[0]}` : ", whole US"}</h2>
          <div className="muted small">
            Every property in public CMBS deals, from each trust's latest monthly SEC filing (ABS-EE). Excludes private
            single-borrower deals, CRE CLOs and deals issued before 2016. A loan on several properties is split across them by count.
          </div>
        </div>
        <div className="row gap">
          <div className="search cmbs-place">
            {place && geo ? (
              <button className="chip-btn on" onClick={() => onPlace(null)} title="Show the whole US">{place.name.split(",")[0]} · {LEVEL_SINGULAR[geo.split(":")[0] as Level]} ✕</button>
            ) : (
              <>
                <input className="input" placeholder="Metro, county or state" value={placeQ} onChange={(e) => setPlaceQ(e.target.value)} />
                {hits.length > 0 && (
                  <ul className="hits">
                    {hits.map((h) => (
                      <li key={h.geo_id}><button onClick={() => { setPlaceQ(""); setHits([]); onPlace(h.geo_id); }}>
                        <span>{h.name}</span><span className="muted small">{LEVEL_SINGULAR[h.level]}</span></button></li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
          <input className="input" placeholder="Filter names, cities, deals" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn" onClick={csv} disabled={!rows.length}>↓ CSV</button>
        </div>
      </div>
      <div className="chips cmbs-filters">
        <span className="muted small">Matures</span>
        <div className="seg">{MATURITY.map(([l, v]) => <button key={l} className={months === v ? "on" : ""} onClick={() => setMonths(v)}
          title={v === 0 ? "Maturity date already passed" : v ? `Matures within ${v} months, past due included` : undefined}>{l}</button>)}</div>
        <span className="muted small">DSCR</span>
        <div className="seg">{DSCR.map(([l, v]) => <button key={l} className={maxDscr === v ? "on" : ""} onClick={() => setMaxDscr(v)}>{l}</button>)}</div>
        <span className="muted small">Payments</span>
        <div className="seg">{STATUSES.map(([l, v]) => <button key={l} className={status === v ? "on" : ""} onClick={() => setStatus(v)}>{l}</button>)}</div>
      </div>
      <div className="chips">
        <button className={"chip-btn" + (!ptype ? " on" : "")} onClick={() => setPtype(null)}>All types</button>
        {(data?.by_type ?? []).map((t) => (
          <button key={t.ptype} className={"chip-btn" + (ptype === t.ptype ? " on" : "")} onClick={() => setPtype(ptype === t.ptype ? null : t.ptype)}>
            {PTYPES[t.ptype] ?? t.ptype} · {t.properties.toLocaleString()}
          </button>
        ))}
      </div>
      {s && (
        <div className="cmbs-summary">
          <div><span className="muted small">Properties</span><b>{s.properties.toLocaleString()}</b><span className="muted small">{s.loans.toLocaleString()} loans</span></div>
          <div><span className="muted small">Balance</span><b>{money(s.balance)}</b><span className="muted small">allocated to these properties</span></div>
          <div><span className="muted small">Matures in 12 months</span><b>{money(s.maturing_12m)}</b><span className="muted small">past due included</span></div>
          <div><span className="muted small">30+ days late</span><b>{money(s.dq)}</b><span className="muted small">or matured and not paying</span></div>
        </div>
      )}
      {err && <div className="error">{err}</div>}
      {!data && !err && <div className="muted pad">Loading…</div>}
      {data && rows.length === 0 && <div className="muted pad">No loans match these filters.</div>}
      {rows.length > 0 && (
        <div className="table-wrap">
          <table className="rank-table cmbs-table">
            <thead>
              <tr>
                <th>Property</th><th>Location</th><th>Type</th>{head("balance", "Balance")}{head("maturity", "Maturity")}
                <th>Payments</th>{head("dscr", "DSCR")}{head("occupancy", "Occupancy")}<th>Deal</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const past = r.maturity != null && r.maturity < new Date().toISOString().slice(0, 10);
                return (
                  <tr key={`${r.trust_cik}|${r.asset_number}|${r.property_name}`}>
                    <td className="name">{r.property_name || <span className="muted">Unnamed</span>}{r.modified ? <span className="tag" title="The loan has been modified">Modified</span> : null}</td>
                    <td>{[r.city, r.state].filter(Boolean).join(", ") || "–"}</td>
                    <td>{PTYPES[r.ptype ?? "ZZ"] ?? r.ptype}</td>
                    <td className="num">{money(r.balance)}</td>
                    <td className={"num" + (past ? " down" : "")} title={past ? "Maturity date has passed" : undefined}>{fmtDate(r.maturity)}</td>
                    <td><span className={"tag" + (DQ.has(r.status ?? "") ? " bad" : LATE.has(r.status ?? "") ? " warn" : "")}>{STATUS[r.status ?? ""] ?? (r.status || "–")}</span></td>
                    <td className={"num" + (r.dscr != null && r.dscr < 1 ? " down" : "")}>{r.dscr == null ? "–" : r.dscr.toFixed(2)}</td>
                    <td className="num">{occ(r.occupancy)}</td>
                    <td className="muted small">
                      <a href={`https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${r.trust_cik}&type=ABS-EE`} target="_blank" rel="noreferrer">{r.deal ?? `CIK ${r.trust_cik}`} ↗</a>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {data && (
        <div className="muted small pad">
          {s && s.properties > (data.rows.length) ? `Showing the ${data.rows.length.toLocaleString()} largest of ${s.properties.toLocaleString()} properties; narrow the filters to see the rest. ` : ""}
          {data.as_of ? `Latest servicer report ${fmtDate(data.as_of)}. ` : ""}DSCR is the servicer's most recent figure on an NOI basis. Balances and statuses are as reported, not checked.
        </div>
      )}
    </>
  );
}
