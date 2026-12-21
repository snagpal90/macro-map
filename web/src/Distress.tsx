import { useEffect, useMemo, useState } from "react";
import CmbsLoans from "./CmbsLoans";
import type { Api, BankruptcyList } from "./types";

const CATS = ["Real estate owner", "Multifamily", "Office & coworking", "Retail", "Restaurant", "Hotel",
  "Senior living & healthcare", "Industrial & storage", "Other"];
const WINDOWS = [30, 90, 180, 365];

function fmtDate(s: string | null) {
  return s ? new Date(s + "T00:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }) : "–";
}

/** Chapter 11 watchlist: new cases whose debtor names point to real estate owners, operators and big tenants. */
export type DistressView = "ch11" | "cmbs";

interface Props {
  api: Api;
  onShowLayer: (metricId: string) => void;
  view: DistressView;
  onView: (v: DistressView) => void;
  place: { geo_id: string; name: string } | null;
  onPlace: (geoId: string | null) => void;
}

function ViewSwitch({ view, onView }: { view: DistressView; onView: (v: DistressView) => void }) {
  return (
    <div className="seg distress-switch">
      <button className={view === "ch11" ? "on" : ""} onClick={() => onView("ch11")}>Chapter 11 cases</button>
      <button className={view === "cmbs" ? "on" : ""} onClick={() => onView("cmbs")}>CMBS loans</button>
    </div>
  );
}

export default function Distress(props: Props) {
  if (props.view === "cmbs") {
    return (
      <div className="rankings distress">
        <ViewSwitch view={props.view} onView={props.onView} />
        <CmbsLoans api={props.api} place={props.place} onPlace={props.onPlace} />
      </div>
    );
  }
  return <Chapter11 {...props} />;
}

function Chapter11({ api, onShowLayer, view, onView }: Props) {
  const [days, setDays] = useState(90);
  const [all, setAll] = useState(false);
  const [cat, setCat] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [data, setData] = useState<BankruptcyList | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    setData(null);
    api.bankruptcies(days, all).then(setData).catch((e) => setErr(String(e.message ?? e)));
  }, [api, days, all]);

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const r of data?.cases ?? []) c[r.category] = (c[r.category] ?? 0) + 1;
    return c;
  }, [data]);
  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return (data?.cases ?? []).filter((r) => (!cat || r.category === cat)
      && (!ql || `${r.case_name} ${r.state ?? ""} ${r.court_id}`.toLowerCase().includes(ql)));
  }, [data, cat, q]);

  return (
    <div className="rankings distress">
      <ViewSwitch view={view} onView={onView} />
      <div className="rank-toolbar">
        <div>
          <h2>Chapter 11 cases</h2>
          <div className="muted small">
            New Chapter 11 cases whose names point to property owners, operators and big tenants. Source: CourtListener's
            free copy of court dockets, which catches large cases well and misses some small ones. County filing counts are
            on the map: <button className="linkish" onClick={() => onShowLayer("bk_business_12m")}>business</button>,{" "}
            <button className="linkish" onClick={() => onShowLayer("bk_ch11_12m")}>Chapter 11</button>,{" "}
            <button className="linkish" onClick={() => onShowLayer("bk_consumer_12m")}>consumer</button>.
          </div>
        </div>
        <div className="row gap">
          <div className="seg">
            {WINDOWS.map((d) => <button key={d} className={days === d ? "on" : ""} onClick={() => setDays(d)}>{d < 365 ? `${d}d` : "1y"}</button>)}
          </div>
          <input className="input" placeholder="Search names or states" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      <div className="chips">
        <button className={"chip-btn" + (!cat ? " on" : "")} onClick={() => setCat(null)}>All {data ? `· ${data.cases.length}` : ""}</button>
        {CATS.filter((c) => counts[c] || (c === "Other" && all)).map((c) => (
          <button key={c} className={"chip-btn" + (cat === c ? " on" : "")} onClick={() => setCat(cat === c ? null : c)}>{c} · {counts[c] ?? 0}</button>
        ))}
        <label className="muted small toggle">
          <input type="checkbox" checked={all} onChange={(e) => { setAll(e.target.checked); if (!e.target.checked && cat === "Other") setCat(null); }} />
          Include everything else{!all && data ? ` (${data.total_other.toLocaleString()} more)` : ""}
        </label>
      </div>
      {err && <div className="error">{err}</div>}
      {!data && !err && <div className="muted pad">Loading…</div>}
      {data && rows.length === 0 && (
        <div className="muted pad">{data.cases.length === 0 && !data.checked_at
          ? "The scanner hasn't run yet. Cases appear after the next nightly update."
          : "No cases match."}</div>
      )}
      {rows.length > 0 && (
        <div className="table-wrap">
          <table className="rank-table distress-table">
            <thead><tr><th>Filed</th><th>Debtor</th><th>Type</th><th>Court</th><th>Case no.</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.docket_id}>
                  <td>{fmtDate(r.date_filed)}</td>
                  <td className="name">{r.url ? <a href={r.url} target="_blank" rel="noreferrer">{r.case_name} ↗</a> : r.case_name}</td>
                  <td><span className="tag" title={r.matched ? `Matched “${r.matched}” in the name` : undefined}>{r.category}</span></td>
                  <td>{r.state ?? "–"} <span className="muted">· {r.court_id.toUpperCase()}</span></td>
                  <td className="muted">{r.docket_number ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data?.checked_at && <div className="muted small pad">Scanner last found a new case {new Date(data.checked_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })}. Types are guessed from the debtor's name, so check the docket.</div>}
    </div>
  );
}
