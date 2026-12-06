import { useEffect, useMemo, useState } from "react";
import type { Api, DirEntry, Level, Metric, Release } from "./types";
import { CALC, CALC_TIP, fmtPeriod, groupOf, isOverlayCalc, LEVEL_NAMES } from "./format";
import WhatsNew from "./WhatsNew";

const GROUPS = ["Momentum (monthly & weekly)", "Credit & distress", "Drivers", "Housing outcomes", "Migration", "Affordability & supply", "Defense industrial", "Power & data centers", "Climate & hazard risk", "Context"];
const LEVEL_ORDER: Level[] = ["nation", "state", "cbsa", "county", "tract"];
const FREQ: Record<string, string> = { annual: "Yearly", quarterly: "Quarterly", monthly: "Monthly", weekly: "Weekly", daily: "Daily" };
const UNIT: Record<string, string> = {
  usd: "US dollars", usd_chained: "Inflation-adjusted dollars", percent: "Percent", index: "Index", jobs: "Jobs",
  people: "People", units: "Housing units", count: "Count", mw: "Megawatts", ratio: "Ratio", score: "Score (0-100)",
};

function howRanked(e: DirEntry) {
  if (e.growth === "none") return "Growth mode ranks the total over your window per resident.";
  if (e.growth === "diff") return "Growth mode ranks the change in points over your window.";
  return "Growth mode ranks the annual growth rate over your window.";
}

export default function Directory({ api, onShow }: { api: Api; onShow: (metricId: string) => void }) {
  const [rows, setRows] = useState<DirEntry[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [view, setView] = useState<"layers" | "updates">("layers");
  const [releases, setReleases] = useState<Release[] | null>(null);

  useEffect(() => { api.directory().then(setRows).catch((e) => setErr(String(e.message ?? e))); }, [api]);
  useEffect(() => {
    if (view === "updates" && !releases) api.releases().then(setReleases).catch((e) => setErr(String(e.message ?? e)));
  }, [view, releases, api]);

  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return (rows ?? []).filter((r) => !ql || `${r.name} ${r.description ?? ""} ${r.source} ${r.agency}`.toLowerCase().includes(ql));
  }, [rows, q]);

  if (view === "updates") {
    return (
      <div className="dir-wrap">
        <div className="dir-switch seg"><button onClick={() => setView("layers")}>Layers</button><button className="on">Recent updates</button></div>
        <WhatsNew rows={releases} error={err} />
      </div>
    );
  }

  return (
    <div className="rankings directory">
      <div className="rank-toolbar">
        <div>
          <h2>Data directory</h2>
          <div className="muted small">Every layer on the map: what it measures, where it comes from, how fresh it is and what to watch out for.</div>
        </div>
        <div className="row gap">
          <div className="seg"><button className="on">Layers</button><button onClick={() => setView("updates")}>Recent updates</button></div>
          <input className="input" placeholder="Filter layers" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      {err && <div className="error">{err}</div>}
      {!rows && !err && <div className="muted pad">Loading…</div>}
      <div className="ideas-body">
        {GROUPS.map((g) => {
          const items = filtered.filter((r) => groupOf(r as unknown as Metric) === g);
          if (!items.length) return null;
          return (
            <section key={g}>
              <h3>{g} <span className="muted">· {items.length}</span></h3>
              <div className="dir-list">
                {items.map((r) => {
                  const cov = r.coverage ?? {};
                  const levels = LEVEL_ORDER.filter((l) => cov[l]);
                  const all = levels.map((l) => cov[l]!);
                  const first = all.length ? all.map((c) => c.first).sort()[0] : null;
                  const last = all.length ? all.map((c) => c.last).sort().reverse()[0] : null;
                  const finest = levels[levels.length - 1];
                  return (
                    <article key={r.metric_id} className="dir-card">
                      <div className="dir-head">
                        <div>
                          <div className="dir-name">{r.name}{isOverlayCalc(r.metric_id) && <span className="excl" title={CALC_TIP}>Overlay Calc</span>}{r.check_needed && <span className="tag failed check" title={`Newest data is older than expected (${r.stale_after_days} days). The source may have moved its files; the nightly job flags this.`}>Check needed</span>}</div>
                          <div className="dir-src">
                            {r.source_url ? <a href={r.source_url} target="_blank" rel="noreferrer">{r.source} ↗</a> : r.source}
                            {r.agency && r.agency !== r.source ? <span className="muted"> · {r.agency}</span> : null}
                          </div>
                        </div>
                        {levels.length > 0 && <button className="btn small-btn" onClick={() => onShow(r.metric_id)}>Show on map</button>}
                      </div>
                      {r.description && <p className="dir-desc">{r.description}</p>}
                      {CALC[r.metric_id] && <p className="dir-desc dir-calc"><b>How it's calculated:</b> {CALC[r.metric_id]}</p>}
                      <dl className="dir-facts">
                        <div><dt>Geography</dt><dd>{levels.length ? levels.map((l) => LEVEL_NAMES[l]).join(", ") : "Not loaded yet"}
                          {finest && cov[finest] ? <span className="muted"> ({cov[finest]!.places.toLocaleString()} {LEVEL_NAMES[finest].toLowerCase()})</span> : null}</dd></div>
                        <div><dt>History</dt><dd>{first && last ? `${fmtPeriod(first, r.frequency)} to ${fmtPeriod(last, r.frequency)}` : "–"}</dd></div>
                        <div><dt>Frequency</dt><dd>{FREQ[r.frequency] ?? r.frequency} · {UNIT[r.unit] ?? r.unit}</dd></div>
                        <div><dt>Release lag</dt><dd>{r.lag ?? "–"}</dd></div>
                        <div><dt>Updates</dt><dd>{r.check_needed ? "Overdue: newest data is older than expected" : "Automatic (nightly check)"}</dd></div>
                        <div><dt>Last checked</dt><dd>{r.last_loaded ? new Date(r.last_loaded).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "–"}</dd></div>
                        <div><dt>Ranking</dt><dd>{howRanked(r)}</dd></div>
                      </dl>
                    </article>
                  );
                })}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}
