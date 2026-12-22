import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import type { Api, Boundaries, DealFile, GeoMatch } from "./types";

export const DEMO = import.meta.env.VITE_DEMO === "1";
const URL_ = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const KEY = import.meta.env.VITE_SUPABASE_KEY as string | undefined;

export const supabase: SupabaseClient | null =
  !DEMO && URL_ && KEY ? createClient(URL_, KEY, { auth: { persistSession: true, detectSessionInUrl: true } }) : null;

async function rpc<T>(fn: string, args: Record<string, unknown> = {}): Promise<T> {
  if (!supabase) throw new Error("Not connected");
  const { data, error } = await supabase.rpc(fn, args);
  if (error) throw new Error(error.message);
  return data as T;
}

const memo = new Map<string, Promise<unknown>>();
function cached<T>(key: string, f: () => Promise<T>): Promise<T> {
  if (!memo.has(key)) {
    const p = f().catch((e) => {
      memo.delete(key);
      throw e;
    });
    memo.set(key, p);
  }
  return memo.get(key) as Promise<T>;
}

export const liveApi: Api = {
  demo: false,
  metrics: () => cached("metrics", () => rpc("mm_metrics")),
  layer: (m, l, p) => cached(`layer|${m}|${l}|${p}`, () => rpc("mm_layer", { p_metric: m, p_level: l, p_period: p })),
  growth: (m, l, s, e) =>
    cached(`growth|${m}|${l}|${s}|${e}`, () => rpc("mm_growth", { p_metric: m, p_level: l, p_start: s, p_end: e })),
  flowRank: (m, l, s, e) =>
    cached(`flow|${m}|${l}|${s}|${e}`, () => rpc("mm_flow_rank", { p_metric: m, p_level: l, p_start: s, p_end: e })),
  place: (g) => cached(`place|${g}`, () => rpc("mm_place", { p_geo_id: g })),
  search: (q) => rpc("mm_search", { p_query: q }),
  releases: () => rpc("mm_recent_releases", { p_limit: 60 }),
  lastDataChange: () => rpc("mm_last_data_change"),
  dataChanges: () => cached("data_changes", () => rpc("mm_data_changes", { p_days: 60 })),
  dataChange: (d, m) => cached(`data_change|${d}|${m}`, () => rpc("mm_data_change", { p_day: d, p_metric: m })),
  ideas: () => rpc("mm_ideas"),
  saveIdea: (d) => rpc("mm_idea_save", { p: d }),
  deleteIdea: (id) => rpc("mm_idea_delete", { p_id: id }),
  directory: () => cached("directory", () => rpc("mm_directory")),
  bankruptcies: (d, all) => rpc("mm_bankruptcies", { p_days: d, p_all: all }),
  reits: () => cached("reits", () => rpc("mm_reits")),
  reit: (t) => cached(`reit|${t}`, () => rpc("mm_reit", { p_ticker: t })),
  reitPoints: () => cached("reit_points", () => rpc("mm_reit_points")),
  banks: () => cached("banks", () => rpc("mm_banks")),
  cmbsLoans: (f) => cached(`cmbs|${JSON.stringify(f)}`, () => rpc("mm_cmbs_loans", {
    p_geo_id: f.geo, p_ptype: f.ptype, p_months: f.months, p_max_dscr: f.maxDscr, p_status: f.status, p_limit: f.limit ?? 500,
    p_max_dy: f.maxDy ?? null, p_special: f.special ?? null })),
  peerDist: (l, y) => cached(`peers|${l}|${y}`, () => rpc("mm_peer_dist", { p_level: l, p_years: y })),
  screen: (l, f, fl, lim) => cached(`screen|${l}|${f}|${JSON.stringify(fl)}|${lim ?? 500}`,
    () => rpc("mm_screen", { p_level: l, p_floor: f, p_filters: fl, p_limit: lim ?? 500 })),
  marketCycle: () => cached("market_cycle", () => rpc("mm_market_cycle")),
  study: (n) => cached(`study|${n}`, () => rpc("mm_study", { p_name: n })),
  health: (g) => cached(`health|${g}`, () => rpc("mm_health", { p_geo_id: g })),
  trade: (g) => cached(`trade|${g}`, () => rpc("mm_trade", { p_geo_id: g })),
  flows: (g, y) => cached(`flows|${g}|${y ?? ""}`, () => rpc("mm_flows", { p_geo_id: g, p_year: y ?? null })),
  geocode: (q) => cached(`geocode|${q.toLowerCase()}`, () => geocode(q)),
  site: (lat, lon, tract) => cached(`site|${lat.toFixed(5)}|${lon.toFixed(5)}|${tract ?? ""}`,
    () => rpc("mm_site", { p_lat: lat, p_lon: lon, p_tract: tract })),
  whoami: () => cached("whoami", () => rpc("mm_whoami")),
  metroCounties: (g, ms) => cached(`metro_counties|${g}|${ms.join()}`, () => rpc("mm_metro_counties", { p_geo_id: g, p_metrics: ms })),
  marketOverview: (g, v) => rpc("mm_market_overview", { p_geo_id: g, p_version: v ?? null }),
  saveOverview: (g, d) => rpc("mm_market_overview_save", { p_geo_id: g, p_doc: d }),
  saveNote: (g, b) => rpc("mm_market_note_save", { p_geo_id: g, p_body: b }),
  deleteNote: (id) => rpc("mm_market_note_delete", { p_id: id }),
  deals: () => rpc("mm_deals"),
  deal: (id) => rpc("mm_deal", { p_id: id }),
  saveDeal: (d) => rpc("mm_deal_save", { p: d }),
  deleteDeal: (id) => rpc("mm_deal_delete", { p_id: id }),
  dealFile: dealFile as Api["dealFile"],
};

/** Deal files go through the app's own server function (functions/api/deal-file.ts), owner only */
async function dealFile(op: "get" | "put" | "delete", d: { key?: string; deal?: number; file?: File }): Promise<Blob | DealFile[]> {
  const token = (await supabase?.auth.getSession())?.data.session?.access_token;
  const headers: Record<string, string> = token ? { authorization: `Bearer ${token}` } : {};
  let r: Response;
  if (op === "get") r = await fetch(`/api/deal-file?key=${encodeURIComponent(d.key!)}`, { headers });
  else if (op === "put") {
    r = await fetch(`/api/deal-file?deal=${d.deal}&name=${encodeURIComponent(d.file!.name)}`,
      { method: "POST", body: d.file, headers: { ...headers, "content-type": d.file!.type || "application/octet-stream" } });
  } else r = await fetch(`/api/deal-file?deal=${d.deal}&key=${encodeURIComponent(d.key!)}`, { method: "DELETE", headers });
  if (!r.ok) {
    const e = (await r.json().catch(() => ({}))) as { error?: string };
    throw new Error(e.error ?? `File request failed (${r.status})`);
  }
  return op === "get" ? r.blob() : ((await r.json()) as { files: DealFile[] }).files;
}

/** Address lookup through the app's own server function (functions/api/geocode.ts) */
async function geocode(q: string): Promise<GeoMatch[]> {
  const token = (await supabase?.auth.getSession())?.data.session?.access_token;
  const r = await fetch(`/api/geocode?q=${encodeURIComponent(q)}`, { headers: token ? { authorization: `Bearer ${token}` } : {} });
  const d = (await r.json().catch(() => ({}))) as { matches?: GeoMatch[]; error?: string };
  if (!r.ok) throw new Error(d.error ?? `Address lookup failed (${r.status})`);
  return d.matches ?? [];
}

export const liveBoundaries: Boundaries = {
  kind: "pmtiles",
  url: "/tiles/boundaries.pmtiles",
  levels: ["state", "cbsa", "county", "tract"],
};
