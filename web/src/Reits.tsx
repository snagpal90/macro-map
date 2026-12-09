import { useEffect, useMemo, useState } from "react";
import type { Api, ReitDetail, ReitRow, ReitSummary } from "./types";
import { fmtValue } from "./format";

type SortKey = "name" | "location" | "gross_total" | "initial" | "encumbrances" | "accum_depr" | "year_built" | "year_acquired";

const money = (v: number | null | undefined) => (v == null ? "–" : fmtValue(v, "usd", true));
const initial = (r: ReitRow) => (r.initial_land == null && r.initial_bldg == null ? null : (r.initial_land ?? 0) + (r.initial_bldg ?? 0));
const where = (r: ReitRow) => r.location || (r.city && r.state ? `${r.city}, ${r.state}` : r.group || r.state || "");
function fmtDate(s: string | null) {
  return s ? new Date(s + "T00:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }) : "–";
}

/** Pick a REIT and see every property in its 10-K Schedule III: cost, debt, depreciation and year built or acquired. */
export default function Reits({ api, onShowOnMap }: { api: Api; onShowOnMap: (ticker: string) => void }) {
  const [list, setList] = useState<ReitSummary[] | null>(null);
  const [ticker, setTicker] = useState<string | null>(null);
  const [d, setD] = useState<ReitDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: "gross_total", desc: true });

  useEffect(() => {
    api.reits().then((l) => { setList(l); if (l.length && !ticker) setTicker(l[0].ticker); }).catch((e) => setErr(String(e.message ?? e)));
  }, [api]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!ticker) return;
    setD(null);
    api.reit(ticker).then(setD).catch((e) => setErr(String(e.message ?? e)));
  }, [api, ticker]);

  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const val = (r: ReitRow): string | number | null => sort.k === "name" ? r.name.toLowerCase() : sort.k === "location" ? where(r).toLowerCase()
      : sort.k === "initial" ? initial(r) : r[sort.k];
    return (d?.rows ?? []).filter((r) => !ql || `${r.name} ${where(r)} ${r.group ?? ""} ${r.type ?? ""}`.toLowerCase().includes(ql))
      .sort((a, b) => {
        const x = val(a), y = val(b);
        if (x == null) return 1;
        if (y == null) return -1;
        return (x < y ? -1 : x > y ? 1 : 0) * (sort.desc ? -1 : 1);
      });
  }, [d, q, sort]);

  const th = (k: SortKey, label: string, num = false) => (
    <th className={num ? "num" : ""} onClick={() => setSort((s) => ({ k, desc: s.k === k ? !s.desc : num }))}>
      {label}{sort.k === k ? (sort.desc ? " ↓" : " ↑") : ""}
    </th>
  );
  const check = d?.reported_total && d.parsed_total ? d.parsed_total / d.reported_total : null;

  return (
    <div className="rankings distress reits">
      <div className="rank-toolbar">
        <div>
          <h2>REITs</h2>
          <div className="muted small">
            Each REIT's property list from Schedule III of its latest 10-K: what it paid (historical cost, not today's value),
            property debt, depreciation, and the year built or acquired. Pilot: {list ? list.length : "…"} REITs so far.
          </div>
        </div>
        <div className="row gap">
          <select className="input" value={ticker ?? ""} onChange={(e) => setTicker(e.target.value)}>
            {(list ?? []).map((r) => <option key={r.ticker} value={r.ticker}>{r.ticker} · {r.name} ({r.sector})</option>)}
          </select>
          <input className="input" placeholder="Search properties or places" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      {err && <div className="error">{err}</div>}
      {list && list.length === 0 && <div className="muted pad">No REITs loaded yet. They appear after the next data update.</div>}
      {ticker && !d && !err && <div className="muted pad">Loading…</div>}
      {d && (
        <>
          <div className="reit-cards">
            <div><span className="muted small">Properties (rows)</span><b>{d.properties.toLocaleString()}</b>
              <span className="muted small">{d.located.toLocaleString()} placed on the map</span></div>
            <div><span className="muted small">Gross cost at year-end</span><b>{money(d.totals.gross_total)}</b>
              <span className="muted small">{check ? (Math.abs(check - 1) < 0.005 ? "matches the filing's total" : `${(check * 100).toFixed(1)}% of the filing's total`) : "filing total not found"}</span></div>
            <div><span className="muted small">Initial cost</span><b>{money(d.totals.initial)}</b><span className="muted small">land + buildings</span></div>
            <div><span className="muted small">Property debt</span><b>{money(d.totals.encumbrances)}</b><span className="muted small">encumbrances</span></div>
            <div><span className="muted small">Accumulated depreciation</span><b>{money(d.totals.accum_depr == null ? null : Math.abs(d.totals.accum_depr))}</b>
              <span className="muted small">10-K filed {fmtDate(d.filed)} · <a href={d.url} target="_blank" rel="noreferrer">filing</a></span></div>
          </div>
          <div className="chips">
            <button className="chip-btn" onClick={() => onShowOnMap(d.ticker)}>Show on map</button>
            {d.by_state.slice(0, 12).map((s) => (
              <button key={s.state} className="chip-btn" onClick={() => setQ(s.state)}>{s.state} · {s.n} · {money(s.gross_total)}</button>
            ))}
          </div>
          <div className="table-wrap">
            <table className="rank-table distress-table">
              <thead><tr>
                {th("name", "Property")}{th("location", "Location")}{th("gross_total", "Gross cost", true)}{th("initial", "Initial cost", true)}
                {th("encumbrances", "Debt", true)}{th("accum_depr", "Accum. depr.", true)}{th("year_built", "Built", true)}{th("year_acquired", "Acquired", true)}
              </tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.i}>
                    <td className="name">{r.name}{r.type ? <span className="muted small"> · {r.type}</span> : null}</td>
                    <td>{where(r)}{r.precision === "metro" ? <span className="muted small" title="The filing groups this market's properties, so the dot sits at the metro's center"> · metro dot</span>
                      : r.precision !== "city" ? <span className="muted small" title="No city in the filing, so this row has no dot on the map"> · no dot</span> : null}</td>
                    <td className="num">{money(r.gross_total)}</td>
                    <td className="num">{money(initial(r))}</td>
                    <td className="num">{money(r.encumbrances)}</td>
                    <td className="num">{money(r.accum_depr == null ? null : Math.abs(r.accum_depr))}</td>
                    <td className="num">{r.year_built ?? "–"}</td>
                    <td className="num">{r.year_acquired ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
