import { useEffect, useMemo, useState } from "react";
import type { Api, DirEntry } from "./types";

const REPO = "https://github.com/snagpal90/macro-map";

interface Box { title: string; sub: string; points: string[]; link?: [string, string]; tone: string }

const FLOW: { label: string; boxes: Box[] }[] = [
  { label: "1 · Sources", boxes: [
    { title: "Public data", sub: "Government agencies and research teams", tone: "src",
      points: ["Census, BLS, BEA, IRS, FHFA, FRED", "Zillow, Realtor.com, Indeed", "EIA, grid operators, HIFLD", "SEC (CMBS), US Courts, CourtListener", "FEMA, USAspending, Berkeley Lab"] },
  ] },
  { label: "2 · GitHub", boxes: [
    { title: "Code and layer list", sub: "Repository snagpal90/macro-map", tone: "gh", link: ["Open repository", REPO],
      points: ["Every loader is a small Python program", "registry/: one entry per layer and source", "API keys stored as encrypted secrets"] },
    { title: "Nightly update", sub: "GitHub Actions, every night and on each change", tone: "gh", link: ["See runs", `${REPO}/actions`],
      points: ["Checks each source for a new release", "Validates it, holds it if it looks wrong", "Loads only values that are new or revised", "Builds metro, state and US totals"] },
  ] },
  { label: "3 · Storage", boxes: [
    { title: "Supabase", sub: "Postgres database with maps (PostGIS)", tone: "sb", link: ["Open Supabase", "https://supabase.com/dashboard"],
      points: ["Every value with its release (vintage)", "Shapes for states, metros, counties", "Sign-in and who can see what", "Rankings computed in the database"] },
    { title: "Cloudflare R2", sub: "File storage", tone: "cf", link: ["Open Cloudflare", "https://dash.cloudflare.com"],
      points: ["Every raw file exactly as downloaded", "Map shapes and the power grid as tiles"] },
  ] },
  { label: "4 · You", boxes: [
    { title: "Overlay app", sub: "Cloudflare Pages · macro-map-128.pages.dev", tone: "cf",
      points: ["Map, rankings, distress, ideas, data", "Works in a browser and as a phone app", "Reads only through signed-in API calls"] },
  ] },
];

const NIGHT = [
  ["Check", "Each loader asks its source whether anything new was published."],
  ["Archive", "New files are saved untouched to R2, so any number can be traced back to its file."],
  ["Validate", "Row counts, coverage and size of revisions are checked. A release that looks wrong is held, not loaded."],
  ["Load", "Only new or changed values go in, tagged with the release, so older vintages stay queryable."],
  ["Derive", "County values are added up into metros, states and the US; ratios like rent-to-income are computed."],
  ["Report", "Database size, stale sources (shown as Check needed) and coverage are printed in the run log."],
];

const COSTS = [
  ["Supabase Pro", "$25 a month", "Database, sign-in. 8 GB included."],
  ["GitHub", "Free", "Private repo; Actions free up to 2,000 minutes a month (nightly uses roughly 300 to 600, an estimate)."],
  ["Cloudflare", "Free", "App hosting and R2 storage within free limits (10 GB storage)."],
  ["Data", "Free", "Every source today is free. Keys: FRED, Census, BLS, BEA, SEC contact, CourtListener; PJM optional."],
];

export default function HowItWorks({ api }: { api: Api }) {
  const [dir, setDir] = useState<DirEntry[] | null>(null);
  useEffect(() => { api.directory().then(setDir).catch(() => setDir([])); }, [api]);
  const stats = useMemo(() => {
    const d = dir ?? [];
    const live = d.filter((r) => r.coverage && Object.keys(r.coverage).length);
    const sources = new Set(live.map((r) => r.source));
    const last = live.map((r) => r.last_loaded).filter(Boolean).sort().reverse()[0];
    return { layers: live.length, sources: sources.size, last, stale: d.filter((r) => r.check_needed).length };
  }, [dir]);

  return (
    <div className="rankings how">
      <div className="rank-toolbar">
        <div>
          <h2>How Overlay works</h2>
          <div className="muted small">Where the data comes from, what runs every night, where it's stored and what it costs.</div>
        </div>
        {dir && (
          <div className="how-stats">
            <div><b>{stats.layers}</b><span>layers live</span></div>
            <div><b>{stats.sources}</b><span>sources</span></div>
            <div><b>{stats.last ? new Date(stats.last).toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "–"}</b><span>last load</span></div>
            <div><b className={stats.stale ? "warn" : ""}>{stats.stale}</b><span>check needed</span></div>
          </div>
        )}
      </div>
      <div className="how-body">
        <div className="flow">
          {FLOW.map((col, i) => (
            <div className="flow-col" key={col.label}>
              <div className="flow-label">{col.label}</div>
              {col.boxes.map((b) => (
                <article key={b.title} className={"flow-box " + b.tone}>
                  <div className="fb-title">{b.title}</div>
                  <div className="fb-sub">{b.sub}</div>
                  <ul>{b.points.map((p) => <li key={p}>{p}</li>)}</ul>
                  {b.link && <a href={b.link[1]} target="_blank" rel="noreferrer">{b.link[0]} ↗</a>}
                </article>
              ))}
              {i < FLOW.length - 1 && <div className="flow-arrow" aria-hidden="true" />}
            </div>
          ))}
        </div>

        <div className="how-grid">
          <section className="how-card">
            <h3>Every night</h3>
            <ol className="steps">
              {NIGHT.map(([t, d]) => <li key={t}><b>{t}.</b> {d}</li>)}
            </ol>
          </section>
          <section className="how-card">
            <h3>What it costs</h3>
            <table className="cost">
              <tbody>{COSTS.map(([a, b, c]) => <tr key={a}><td><b>{a}</b><div className="muted small">{c}</div></td><td className="price">{b}</td></tr>)}</tbody>
            </table>
          </section>
          <section className="how-card">
            <h3>Safety and access</h3>
            <ul className="plain">
              <li>Only people you add in Supabase can sign in (keep "Allow new users to sign up" off in Supabase).</li>
              <li>The app can only call a short list of read functions; it can't change data (except Ideas).</li>
              <li>API keys never leave GitHub's encrypted secrets.</li>
              <li>Raw files in R2 mean any number can be rebuilt or audited.</li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}
