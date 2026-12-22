import { useEffect, useMemo, useRef, useState } from "react";
import type { Session } from "@supabase/supabase-js";
import MapView, { REIT_KEY, TOWER_KEY, type HoverInfo } from "./MapView";
import Rankings from "./Rankings";
import PlacePanel from "./PlacePanel";
import Ideas from "./Ideas";
import Directory, { type DataView } from "./Directory";
import Distress, { type DistressView } from "./Distress";
import Reits from "./Reits";
import Banks from "./Banks";
import Projections from "./Projections";
import Screen from "./Screen";
import Overview from "./Overview";
import HowItWorks from "./HowItWorks";
import Sites from "./Sites";
import Deals from "./Deals";
import type { Deal } from "./types";
import StartHere, { START_VIEWS, type StartView } from "./StartHere";
import Ask from "./Ask";
import Login, { ChangePassword } from "./Login";
import { DEMO, liveApi, liveBoundaries, supabase } from "./api";
import { demoApi, demoBoundaries } from "./demo";
import { binOf, DARK_THEME, DEFAULT_THEME, PERCENTILE_LABELS, percentileBin, quantileBins, SEQUENTIAL, THEMES, themeOf } from "./color";
import { CALC, CALC_TIP, isOverlayCalc, fmtGrowth, fmtPerCap, fmtPeriod, fmtValue, groupOf, LEVEL_NAMES, perCapLabel, LEVEL_SINGULAR, ordinal, periodYearsBefore } from "./format";
import { scorePlace, snapYears } from "./scorecard";
import type { BBox, CmbsLoanList, PeerDist, ReitPoint, FlowRow, FlowsInfo, HealthInfo, TradeInfo, Frame, GrowthRow, Level, Metric, Place, SearchHit } from "./types";

const api = DEMO ? demoApi : liveApi;
const boundaries = DEMO ? demoBoundaries : liveBoundaries;

type GeoChoice = "auto" | Level;
type Mode = "level" | "growth";
type Tab = "map" | "sites" | "deals" | "screen" | "rankings" | "distress" | "banks" | "projections" | "reits" | "ideas" | "data" | "how";

const START_IDS: Record<string, string> = Object.fromEntries(START_VIEWS.map((v) => [v.id, v.metric]));

const PREFS: Record<Level, Level[]> = {
  nation: ["state"],
  state: ["state", "cbsa", "county", "tract"],
  cbsa: ["cbsa", "county", "state", "tract"],
  county: ["county", "cbsa", "state", "tract"],
  tract: ["tract", "county", "cbsa", "state"],
};
// Auto zoom bands: states, then metros, then counties, then tracts
const autoTarget = (z: number): Level => (z < 4.3 ? "state" : z < 5.6 ? "cbsa" : z < 8 ? "county" : "tract");

function readHash(): Record<string, string> {
  return Object.fromEntries(new URLSearchParams(location.hash.slice(1)));
}

export default function App() {
  const [session, setSession] = useState<Session | null | undefined>(DEMO ? null : undefined);
  useEffect(() => {
    if (!supabase) { setSession(null); return; }
    supabase.auth.getSession().then(({ data }) => setSession(data.session));
    const { data } = supabase.auth.onAuthStateChange((_e, s) => setSession(s));
    return () => data.subscription.unsubscribe();
  }, []);

  if (!DEMO && session === undefined) return <div className="login"><div className="muted">Loading…</div></div>;
  if (!DEMO && !session) return <Login />;
  return <Main email={session?.user.email ?? null} />;
}

function Main({ email }: { email: string | null }) {
  const h0 = useRef(readHash()).current;
  const [metrics, setMetrics] = useState<Metric[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [metricId, setMetricId] = useState(h0.m ?? "pop_total");
  const [geo, setGeo] = useState<GeoChoice>((h0.g as GeoChoice) ?? "auto");
  const [mode, setMode] = useState<Mode>((h0.mode as Mode) ?? "growth");
  const [tab, setTab] = useState<Tab>(h0.tab === "new" ? "data" : ((h0.tab as Tab) ?? "map"));
  // Data tab: the layer list or What's new (link: tab=new). A dot marks the tab until the newest update has been opened
  const [dataView, setDataView] = useState<DataView>(h0.tab === "new" ? "updates" : "layers");
  const [lastChange, setLastChange] = useState<string | null>(null);
  const [seenChange, setSeenChange] = useState(() => localStorage.getItem("overlay.seen_change") ?? "");
  useEffect(() => { api.lastDataChange().then(setLastChange).catch(() => setLastChange(null)); }, []);
  const unseen = !!lastChange && lastChange > seenChange;
  useEffect(() => {
    if (tab !== "data" || dataView !== "updates" || !lastChange) return;
    setSeenChange(lastChange);
    localStorage.setItem("overlay.seen_change", lastChange);
  }, [tab, dataView, lastChange]);
  const [zoom, setZoom] = useState(3.4);
  const [years, setYears] = useState<number>(Number(h0.y ?? 5));
  const [win, setWin] = useState<[string, string] | null>(h0.s && h0.e ? [h0.s, h0.e] : null);
  const [period, setPeriod] = useState<string | null>(h0.p ?? null);
  const [selected, setSelected] = useState<string | null>(h0.sel ?? null);
  // The in-depth page for one metro, over whatever tab opened it (link: ov=cbsa:47260)
  const [overview, setOverview] = useState<string | null>(/^cbsa:\d{5}$/.test(h0.ov ?? "") ? h0.ov : null);
  const [screenEnc, setScreenEnc] = useState<string | null>(h0.scr ?? null);
  // Screen results colored on the map until cleared
  const [screenMap, setScreenMap] = useState<{ level: Level; codes: Set<string>; label: string } | null>(null);
  const [distressView, setDistressView] = useState<DistressView>(h0.dv === "cmbs" ? "cmbs" : "ch11");
  // Sites tab: the address being looked at, kept in the link as at=lat,lon (+ addr label and geocoder tract)
  const [siteAt, setSiteAt] = useState<{ lat: number; lon: number; label: string; tract: string | null } | null>(() => {
    const m = (h0.at ?? "").match(/^(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)$/);
    return m ? { lat: Number(m[1]), lon: Number(m[2]), label: h0.addr ?? `${m[1]}, ${m[2]}`, tract: h0.tr ?? null } : null;
  });
  const [place, setPlace] = useState<Place | null>(null);
  const [placeLoading, setPlaceLoading] = useState(false);
  const [hover, setHover] = useState<HoverInfo | null>(null);
  const [fitTo, setFitTo] = useState<{ bbox: BBox; key: number } | null>(null);
  const [frame, setFrame] = useState<Frame | null>(null);
  const [rows, setRows] = useState<(GrowthRow | FlowRow)[] | null>(null);
  const [rowsErr, setRowsErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [menu, setMenu] = useState(false);
  // Sites and Deals are private to the app's owner (mm_whoami); others never see the tabs
  const [owner, setOwner] = useState(false);
  useEffect(() => { api.whoami().then((w) => setOwner(w.owner)).catch(() => setOwner(false)); }, []);
  const [dealDraft, setDealDraft] = useState<Partial<Deal> | null>(null);
  const [themeId, setThemeId] = useState(() => localStorage.getItem("overlay.theme.v2") ?? DEFAULT_THEME);
  useEffect(() => localStorage.setItem("overlay.theme.v2", themeId), [themeId]);
  const [view, setView] = useState<{ threeD: boolean; dark: boolean; smooth: boolean; grid: boolean; freight: boolean; flows: boolean; towers: boolean; reits: boolean }>(() => {
    try { return { threeD: false, dark: false, smooth: false, grid: false, freight: false, flows: false, towers: false, reits: false, ...JSON.parse(localStorage.getItem("overlay.view") ?? "{}") }; }
    catch { return { threeD: false, dark: false, smooth: false, grid: false, freight: false, flows: false, towers: false, reits: false }; }
  });
  useEffect(() => localStorage.setItem("overlay.view", JSON.stringify(view)), [view]);
  const [reitFilter, setReitFilter] = useState<string | null>(null);
  const [reitPts, setReitPts] = useState<ReitPoint[] | null>(null);
  const toggle = (k: "threeD" | "dark" | "smooth" | "grid" | "freight" | "flows" | "towers" | "reits") => setView((v) => ({ ...v, [k]: !v[k] }));
  useEffect(() => {
    if (view.reits && !reitPts) api.reitPoints().then(setReitPts).catch(() => setReitPts([]));
  }, [view.reits, reitPts]);
  const theme = view.dark ? DARK_THEME : themeOf(themeId);
  const [startOpen, setStartOpen] = useState(() => localStorage.getItem("overlay.start") !== "closed");
  useEffect(() => localStorage.setItem("overlay.start", startOpen ? "open" : "closed"), [startOpen]);
  const [startId, setStartId] = useState<string | null>(null);
  const [askOpen, setAskOpen] = useState(false);
  const [us, setUs] = useState<Place | null>(null);
  useEffect(() => { api.place("nation:US").then(setUs).catch(() => setUs(null)); }, []);
  const [playing, setPlaying] = useState(false);
  const [pwForm, setPwForm] = useState(false);
  // Floating panels sit just below the top bar and controls; track their height
  const chromeRef = useRef<HTMLDivElement>(null);
  const [chromeH, setChromeH] = useState(140);
  useEffect(() => {
    const el = chromeRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setChromeH(el.getBoundingClientRect().height));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    // Retry a few times: a slow moment (e.g. the nightly update finishing) shouldn't leave a blank page
    let live = true;
    const load = (tries: number) => api.metrics().then((m) => live && setMetrics(m)).catch((e) => {
      if (!live) return;
      if (tries > 0) setTimeout(() => load(tries - 1), 4000);
      else setErr(String(e.message ?? e));
    });
    load(3);
    return () => { live = false; };
  }, []);

  const mapMetrics = useMemo(
    () => (metrics ?? []).filter((m) => boundaries.levels.some((l) => (m.levels[l]?.length ?? 0) > 0)),
    [metrics],
  );
  const metric = mapMetrics.find((m) => m.metric_id === metricId) ?? mapMetrics[0];
  const available = useMemo(
    () => (metric ? boundaries.levels.filter((l) => (metric.levels[l]?.length ?? 0) > 0) : []),
    [metric],
  );
  const target: Level = geo === "auto" ? autoTarget(zoom) : geo;
  const level: Level | undefined = PREFS[target].find((l) => available.includes(l)) ?? available[0];
  const periods = useMemo(() => (metric && level ? metric.levels[level] ?? [] : []), [metric, level]);
  // Tracts (85k places) show levels only; growth maps and rankings start at counties
  const growthMode = mode === "growth" && level !== "tract";

  // Keep the window and period valid for the current metric and level
  const last = periods[periods.length - 1];
  const window_: [string, string] | null = useMemo(() => {
    if (!periods.length) return null;
    if (win && periods.includes(win[0]) && periods.includes(win[1]) && win[0] < win[1]) return win;
    const fast = metric?.frequency === "monthly" || metric?.frequency === "weekly" || metric?.frequency === "daily";
    const s = periodYearsBefore(periods, last, fast ? years : Math.max(1, years));
    return s < last ? [s, last] : periods.length > 1 ? [periods[0], last] : null;
  }, [periods, win, years, last, metric]);
  const period_ = period && periods.includes(period) ? period : last;

  // Map frame (level mode, and hover values in growth mode)
  useEffect(() => {
    if (!metric || !level || !period_) return;
    let live = true;
    if (!playing) setFrame(null);
    api.layer(metric.metric_id, level, growthMode && window_ ? window_[1] : period_)
      .then((f) => live && setFrame(f)).catch((e) => live && setErr(String(e.message ?? e)));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [metric, level, period_, growthMode, window_]);

  // Growth / flow rankings (growth map and rankings tab)
  const needRows = growthMode || (tab === "rankings" && level !== "tract");
  useEffect(() => {
    if (!metric || !level || !window_ || !needRows) return;
    let live = true;
    if (!playing) setRows(null);
    setRowsErr(null);
    const f = metric.growth === "none" ? api.flowRank : api.growth;
    f(metric.metric_id, level, window_[0], window_[1])
      .then((r) => live && setRows(r)).catch((e) => live && setRowsErr(String(e.message ?? e)));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [metric, level, window_, needRows]);


  // Place panel
  useEffect(() => {
    if (!selected) { setPlace(null); return; }
    let live = true;
    setPlaceLoading(true);
    api.place(selected).then((p) => { if (live) { setPlace(p); setPlaceLoading(false); } })
      .catch((e) => { if (live) { setErr(String(e.message ?? e)); setPlaceLoading(false); } });
    return () => { live = false; };
  }, [selected]);

  // Search
  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const t = setTimeout(() => api.search(q.trim()).then(setHits).catch(() => setHits([])), 200);
    return () => clearTimeout(t);
  }, [q]);

  // Shareable link
  useEffect(() => {
    const p = new URLSearchParams({ m: metric?.metric_id ?? metricId, mode, g: geo, tab: tab === "data" && dataView === "updates" ? "new" : tab, y: String(years) });
    if (win) { p.set("s", win[0]); p.set("e", win[1]); }
    if (period) p.set("p", period);
    if (selected) p.set("sel", selected);
    if (overview) p.set("ov", overview);
    if (tab === "screen" && screenEnc) p.set("scr", screenEnc);
    if (tab === "distress" && distressView === "cmbs") p.set("dv", "cmbs");
    if (tab === "sites" && siteAt) {
      p.set("at", `${siteAt.lat},${siteAt.lon}`);
      p.set("addr", siteAt.label);
      if (siteAt.tract) p.set("tr", siteAt.tract);
    }
    history.replaceState(null, "", "#" + p.toString());
  }, [metric, metricId, mode, geo, tab, dataView, years, win, period, selected, overview, screenEnc, distressView, siteAt]);

  // Colors
  const rowByCode = useMemo(() => new Map((rows ?? []).map((r) => [r.code, r])), [rows]);
  const scale = useMemo(() => {
    if (growthMode) {
      if (!rows) return null;
      const bins = new Map<string, number>();
      const DIVERGING = theme.diverging;
      const ranges: [number, number][] = DIVERGING.map(() => [Infinity, -Infinity]);
      for (const r of rows) {
        const b = percentileBin(r.percentile);
        bins.set(r.code, b);
        const v = "annual_rate_pct" in r ? r.annual_rate_pct : r.per_1k ?? r.total;
        ranges[b] = [Math.min(ranges[b][0], v), Math.max(ranges[b][1], v)];
      }
      return { bins, colors: DIVERGING, legend: DIVERGING.map((c, i) => ({ color: c, label: PERCENTILE_LABELS[i], range: ranges[i] })) };
    }
    if (!frame) return null;
    const vals = Object.values(frame);
    const SEQUENTIAL = theme.sequential;
    const { breaks, bins: qb } = quantileBins(vals, SEQUENTIAL);
    const bins = new Map<string, number>();
    for (const [c, v] of Object.entries(frame)) bins.set(c, binOf(v, breaks));
    return { bins, colors: SEQUENTIAL, legend: qb.map((b) => ({ color: b.color, label: "", range: [b.lo, b.hi] as [number, number] })) };
  }, [growthMode, rows, frame, theme]);

  // Migration flows: with an IRS layer and a county selected, color counties by net moves with that county
  const flowsOn = !!metric && (metric.metric_id.startsWith("irs_") || (api.demo && metric.metric_id === "pop_net_domestic_mig"))
    && !!selected && selected.startsWith("county:") && level === "county";
  const [flows, setFlows] = useState<FlowsInfo | null>(null);
  useEffect(() => {
    if (!flowsOn || !selected) { setFlows(null); return; }
    let live = true;
    api.flows(selected).then((f) => live && setFlows(f)).catch((e) => live && setErr(String(e.message ?? e)));
    return () => { live = false; };
  }, [flowsOn, selected]);
  // Imports: with a port-of-entry layer and a metro or state selected, list its ports and where the goods come from
  const tradeOn = !!metric && metric.metric_id.startsWith("trade_") && !!selected && /^(cbsa|state|nation):/.test(selected);
  const [trade, setTrade] = useState<TradeInfo | null>(null);
  useEffect(() => {
    if (!tradeOn || !selected) { setTrade(null); return; }
    let live = true;
    api.trade(selected).then((t) => live && setTrade(t)).catch(() => live && setTrade(null));
    return () => { live = false; };
  }, [tradeOn, selected]);
  // Healthcare: with a hospital layer and a place selected, list the health systems there
  const healthOn = !!metric && metric.metric_id.startsWith("hc_") && !!selected && /^(county|cbsa|state):/.test(selected);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  useEffect(() => {
    if (!healthOn || !selected) { setHealth(null); return; }
    let live = true;
    api.health(selected).then((h) => live && setHealth(h)).catch(() => live && setHealth(null));
    return () => { live = false; };
  }, [healthOn, selected]);
  // CMBS: totals for the selected state, metro or county, shown in the place panel with a link to the loan list
  const [cmbs, setCmbs] = useState<CmbsLoanList | null>(null);
  useEffect(() => {
    if (!selected || !/^(state|cbsa|county):/.test(selected)) { setCmbs(null); return; }
    let live = true;
    api.cmbsLoans({ geo: selected, ptype: null, months: null, maxDscr: null, status: null, limit: 0 })
      .then((c) => live && setCmbs(c)).catch(() => live && setCmbs(null));
    return () => { live = false; };
  }, [selected]);
  // Scorecard: peer percentiles for the selected place, with growth over the map's window (snapped to a standard length)
  const peerYears = window_ ? snapYears(window_[0], window_[1]) : 5;
  const placeLevel = place?.level;
  const [peerDist, setPeerDist] = useState<PeerDist | null>(null);
  useEffect(() => {
    if (!placeLevel || !["state", "cbsa", "county"].includes(placeLevel)) { setPeerDist(null); return; }
    let live = true;
    api.peerDist(placeLevel, peerYears).then((d) => live && setPeerDist(d)).catch(() => live && setPeerDist(null));
    return () => { live = false; };
  }, [placeLevel, peerYears]);
  const scores = useMemo(() => (place && metrics && peerDist ? scorePlace(place, metrics, peerDist) : undefined), [place, metrics, peerDist]);
  const peers = peerDist ? {
    label: peerDist.level === "state" ? "states" : `${peerDist.level === "cbsa" ? "metros" : "counties"} with ${(peerDist.floor ?? 0).toLocaleString()}+ residents`,
    years: peerYears } : null;
  const flowScale = useMemo(() => {
    if (!flowsOn || !flows) return null;
    const vals = Object.values(flows.net).map(Math.abs).sort((a, b) => a - b);
    const cap = vals.length ? Math.max(1, vals[Math.floor(0.95 * (vals.length - 1))]) : 1;
    const bins = new Map<string, number>(), t = new Map<string, number>();
    for (const [c, v] of Object.entries(flows.net)) {
      const x = Math.max(0, Math.min(1, 0.5 + v / (2 * cap)));
      t.set(c, x);
      bins.set(c, Math.max(0, Math.min(6, Math.round(x * 6))));
    }
    return { bins, tvals: t, colors: theme.diverging, cap };
  }, [flowsOn, flows, theme]);
  const selName = place?.name?.split(",")[0] ?? "this county";

  // Position on the scale (0-1) for smooth color and 3D height
  const tvals = useMemo(() => {
    const t = new Map<string, number>();
    if (growthMode) {
      for (const r of rows ?? []) t.set(r.code, Math.max(0, Math.min(1, r.percentile / 100)));
    } else if (frame) {
      const e = Object.entries(frame).filter(([, v]) => Number.isFinite(v)).sort((a, b) => a[1] - b[1]);
      const n = e.length;
      e.forEach(([c], i) => t.set(c, n > 1 ? i / (n - 1) : 0.5));
    }
    return t;
  }, [growthMode, rows, frame]);

  // Time-lapse: step forward once the current frame has loaded
  const stride = Math.max(1, Math.ceil(periods.length / 40));
  const loaded = growthMode ? rows : frame;
  useEffect(() => {
    if (!playing || !loaded || !periods.length) return;
    const t = setTimeout(() => {
      if (growthMode && window_) {
        const i0 = periods.indexOf(window_[0]), i1 = periods.indexOf(window_[1]);
        if (i1 >= periods.length - 1) { setPlaying(false); return; }
        const step = Math.min(stride, periods.length - 1 - i1);
        setWin([periods[i0 + step], periods[i1 + step]]);
      } else if (period_) {
        const i = periods.indexOf(period_);
        if (i >= periods.length - 1) { setPlaying(false); return; }
        setPeriod(periods[Math.min(periods.length - 1, i + stride)]);
      }
    }, 950);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, loaded]);
  function play() {
    if (playing) { setPlaying(false); return; }
    if (growthMode && window_) {
      const i0 = periods.indexOf(window_[0]), i1 = periods.indexOf(window_[1]);
      if (i1 >= periods.length - 1) setWin([periods[0], periods[i1 - i0]]);
      else setWin([window_[0], window_[1]]);
    } else if (period_ === last || !period) {
      setPeriod(periods[0]);
    }
    setPlaying(true);
  }
  useEffect(() => setPlaying(false), [metric, level, mode]);
  const playLabel = growthMode && window_
    ? `${fmtPeriod(window_[0], metric?.frequency ?? "annual")} → ${fmtPeriod(window_[1], metric?.frequency ?? "annual")}`
    : period_ ? fmtPeriod(period_, metric?.frequency ?? "annual") : "";

  useEffect(() => setHover(null), [level, metric]);

  const emptyBins = useMemo(() => new Map<string, number>(), []);
  const screenOn = !!screenMap && level === screenMap.level;
  const screenBins = useMemo(() => {
    if (!screenMap) return null;
    const top = theme.sequential.length - 1;
    const bins = new Map<string, number>(), tv = new Map<string, number>();
    for (const c of screenMap.codes) { bins.set(c, top); tv.set(c, 1); }
    return { bins, tvals: tv };
  }, [screenMap, theme]);

  function pickStart(v: StartView) {
    setStartId(v.id);
    setMetricId(v.metric);
    setMode(v.mode);
    if (v.years != null) setYears(v.years);
    setWin(null);
    setPeriod(null);
    setGeo(v.geo);
    setTab("map");
  }
  useEffect(() => { if (startId && START_IDS[startId] !== metricId) setStartId(null); }, [metricId, startId]);

  function selectPlace(geoId: string) {
    setSelected(geoId);
  }
  function openHit(h: SearchHit) {
    setQ("");
    setHits([]);
    setOverview(null);
    if (h.bbox) setFitTo({ bbox: h.bbox, key: Date.now() });
    if (geo === "auto" && h.level !== target && available.includes(h.level)) setGeo(h.level);
    setSelected(h.geo_id);
    setTab("map");
  }

  const selRank = useMemo(() => {
    if (!selected || !rows || !level || !selected.startsWith(level + ":")) return null;
    const r = rowByCode.get(selected.split(":")[1]);
    return r ? { rank: r.rank, of: r.places_ranked, percentile: r.percentile } : null;
  }, [selected, rows, rowByCode, level]);

  const unitLabel = (v: number) => (growthMode && metric
    ? metric.growth === "none" ? fmtPerCap(v, metric) : fmtGrowth(v, metric, true)
    : metric ? fmtValue(v, metric.unit, true) : "");

  const hoverText = (() => {
    if (!hover || !metric) return null;
    const r = rowByCode.get(hover.code);
    if (flowScale && flows) {
      const n = flows.net[hover.code];
      const txt = n == null ? `No reported moves with ${selName}` : n === 0 ? `Even with ${selName}`
        : n > 0 ? `${fmtValue(n, "people")} net moved to ${selName}` : `${fmtValue(-n, "people")} net moved here from ${selName}`;
      return { name: hover.name, value: txt, r: undefined };
    }
    const v = frame?.[hover.code];
    return { name: hover.name, value: v != null ? fmtValue(v, metric.unit) : "No data", r };
  })();

  // What the Ask box sends: the layer, window, where you are, the ranked list, and the selected place's latest values vs the US
  const askLabel = [metric?.name, place?.name ?? (level ? LEVEL_NAMES[level].toLowerCase() : null), growthMode && window_ ? `${fmtPeriod(window_[0], metric?.frequency ?? "annual")} to ${fmtPeriod(window_[1], metric?.frequency ?? "annual")}` : period_ ? fmtPeriod(period_, metric?.frequency ?? "annual") : null].filter(Boolean).join(" · ");
  const askSuggestions = place
    ? [`How does ${place.name.split(",")[0]} compare with the US on this layer?`, `What changed most in ${place.name.split(",")[0]} recently?`, "What does this layer measure, exactly?"]
    : ["Which places lead and lag on this layer?", "What does this layer measure, exactly?", "How fresh is this data?"];
  const askContext = () => {
    const latest = (p: Place | null) => p && metrics ? Object.fromEntries(metrics.flatMap((m) => {
      const pts = p.series[m.metric_id];
      if (!pts?.length) return [];
      const l = pts[pts.length - 1];
      const prev = pts.length > 1 ? pts[pts.length - 2] : null;
      return [[m.name, { latest: l[1], as_of: l[0], previous: prev ? prev[1] : null, previous_as_of: prev ? prev[0] : null, unit: m.unit, source: m.source }]];
    })) : null;
    const ranked = (rows ?? []).slice().sort((a, b) => a.rank - b.rank);
    const brief = (r: GrowthRow | FlowRow) => "annual_rate_pct" in r
      ? { place: r.name, rank: r.rank, of: r.places_ranked, annual_rate_pct: +r.annual_rate_pct.toFixed(2), start: r.start_value, end: r.end_value }
      : { place: r.name, rank: r.rank, of: r.places_ranked, total: r.total, per_1k: r.per_1k };
    return {
      layer: metric && { name: metric.name, description: metric.description, unit: metric.unit, source: metric.source, frequency: metric.frequency,
        view: growthMode ? (metric.growth === "none" ? "total over window" : "annual growth rate over window, ranked") : "level in one period",
        geography: level ? LEVEL_NAMES[level] : null, window: growthMode ? window_ : null, period: growthMode ? null : period_,
        latest_period_available: last, how_calculated: CALC[metric.metric_id] ?? null },
      ranking: ranked.length ? { top: ranked.slice(0, 15).map(brief), bottom: ranked.slice(-10).map(brief), places_ranked: ranked.length } : null,
      selected_place: place ? { name: place.name, level: place.level, rank_on_this_layer: selRank, latest_values: latest(place) } : null,
      united_states: latest(us),
      all_layers: (metrics ?? []).map((m) => m.name),
    };
  };

  if (err && !metrics) return <div className="login"><div className="login-card"><div className="error" style={{ padding: 0 }}>Couldn't load data: {err}</div>
    <button className="btn primary" onClick={() => location.reload()}>Try again</button></div></div>;

  return (
    <div className={"app" + (selected && !overview ? " has-panel" : "") + (view.dark ? " dark" : "")} style={{ ["--chrome-h" as string]: `${chromeH}px`, ["--up" as string]: theme.diverging[6], ["--down" as string]: theme.diverging[0],
        ["--bar-up" as string]: theme.diverging[5], ["--bar-down" as string]: theme.diverging[1] }}>
      <div className="chrome" ref={chromeRef}>
        <div className="chrome-row">
          <header className="bar brandbar">
            <div className="brand"><img src="/icon.svg" alt="" width={26} height={26} /><span>Overlay</span>{api.demo && <span className="tag held">Demo</span>}</div>
            <nav className="tabs">
              {(["map", "sites", "deals", "screen", "rankings", "distress", "banks", "projections", "reits", "ideas", "data", "how"] as Tab[])
                .filter((t) => owner || (t !== "sites" && t !== "deals")).map((t) => (
                <button key={t} className={tab === t ? "on" : ""} onClick={() => { if (t === "data" && unseen) setDataView("updates"); setOverview(null); setTab(t); }}>
                  {t === "map" ? "Map" : t === "sites" ? "Sites" : t === "deals" ? "Deals" : t === "screen" ? "Screen" : t === "rankings" ? "Rankings" : t === "distress" ? "Distress" : t === "banks" ? "Banks" : t === "projections" ? "Projections" : t === "reits" ? "REITs" : t === "ideas" ? "Ideas" : t === "data" ? <>Data{unseen && <span className="new-dot" role="img" aria-label="New data" title="New data since you last looked" />}</> : "How it works"}
                </button>
              ))}
            </nav>
          </header>
          <div className="bar searchbar">
            <div className="search">
              <svg className="search-ico" viewBox="0 0 20 20" aria-hidden="true"><circle cx="9" cy="9" r="6" /><path d="M13.5 13.5 L17 17" /></svg>
              <input className="input" placeholder="Search places" value={q} onChange={(e) => setQ(e.target.value)} />
              {hits.length > 0 && (
                <ul className="hits">
                  {hits.map((h) => (
                    <li key={h.geo_id}><button onClick={() => openHit(h)}><span>{h.name}</span><span className="muted small">{LEVEL_SINGULAR[h.level]}</span></button></li>
                  ))}
                </ul>
              )}
            </div>
            <button className={"askbtn" + (askOpen ? " on" : "")} onClick={() => setAskOpen((x) => !x)} title="Ask a question about the data on screen">
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.5l1.6 4.1 4.4.4-3.4 2.8 1.1 4.3L8 10.8 4.3 13.1l1.1-4.3L2 6l4.4-.4z" /></svg>Ask
            </button>
            <div className="account">
              <button className="avatar" onClick={() => setMenu((x) => !x)} aria-label="Account">{(email ?? "?").slice(0, 1).toUpperCase()}</button>
              {menu && (
                <div className="menu">
                  {email && <div className="muted small pad">{email}{owner && <span className="tag owner-tag">Owner</span>}</div>}
                  <div className="menu-label">Map colors</div>
                  <div className="themes">
                    {THEMES.map((t) => (
                      <button key={t.id} className={"theme" + (t.id === theme.id ? " on" : "")} onClick={() => setThemeId(t.id)} title={t.name}>
                        <span className="theme-ramp">{t.diverging.map((c, i) => <i key={i} style={{ background: c }} />)}</span>
                        <span className="theme-name">{t.name}</span>
                      </button>
                    ))}
                  </div>
                  {supabase && !pwForm && <button onClick={() => setPwForm(true)}>Set or change password</button>}
                  {supabase && pwForm && <ChangePassword onDone={() => { setPwForm(false); setMenu(false); }} />}
                  {supabase && <button onClick={() => supabase!.auth.signOut()}>Sign out</button>}
                </div>
              )}
            </div>
          </div>
        </div>

        <section className={"bar layercard" + (overview || tab === "sites" || tab === "deals" || tab === "screen" || tab === "ideas" || tab === "data" || tab === "distress" || tab === "banks" || tab === "projections" || tab === "reits" || tab === "how" ? " hidden" : "")}>
          <div className="layer-head">
            {metric && <div className="eyebrow layer-eyebrow">{groupOf(metric)}{isOverlayCalc(metric.metric_id) && <span className="excl" title={CALC_TIP}>Overlay Calc</span>}</div>}
            <div className="title-select-wrap">
              <span className="title-text">{metric?.name ?? "Choose a layer"}</span>
              <select className="title-select" value={metric?.metric_id ?? ""} onChange={(e) => setMetricId(e.target.value)} aria-label="Layer">
                {["Momentum (monthly & weekly)", "Credit & distress", "Drivers", "Housing outcomes", "Migration", "Affordability & supply", "People & households", "Freight & logistics", "Healthcare & senior housing", "Towers & wireless", "Defense industrial", "Power & data centers", "Climate & hazard risk", "Context"].map((grp) => {
                  const ms = mapMetrics.filter((m) => groupOf(m) === grp);
                  return ms.length ? (
                    <optgroup key={grp} label={grp}>
                      {ms.map((m) => <option key={m.metric_id} value={m.metric_id}>{m.name}</option>)}
                    </optgroup>
                  ) : null;
                })}
              </select>
              <svg className="chev" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 4.5 L6 7.5 L9 4.5" /></svg>
            </div>
            {metric && (
              <div className="layer-sub">
                {growthMode
                  ? metric.growth === "none" ? `Total over the window, ${perCapLabel(metric).toLowerCase()}` : metric.growth === "diff" ? "Change over the window, ranked" : "Annual growth, ranked by percentile"
                  : "Level in the selected period"}
                <div className="layer-src"><b>{metric.source}</b>{last ? <> · through {fmtPeriod(last, metric.frequency)}</> : null}{level ? <> · {LEVEL_NAMES[level].toLowerCase()}</> : null}</div>
                {CALC[metric.metric_id] && <div className="layer-calc"><b>How it's calculated:</b> {CALC[metric.metric_id]}</div>}
              </div>
            )}
          </div>
          <div className="chips">
            <div className="seg">
              <button className={mode === "level" ? "on" : ""} onClick={() => setMode("level")}>Level</button>
              <button className={mode === "growth" ? "on" : ""} onClick={() => setMode("growth")}>
                {metric?.growth === "none" ? "Window total" : "Growth"}
              </button>
            </div>
            <label className="chip">
              <select value={geo} onChange={(e) => setGeo(e.target.value as GeoChoice)} aria-label="Geography">
                <option value="auto">Auto{level ? `: ${LEVEL_NAMES[level]}` : ""}</option>
                {boundaries.levels.map((l) => (
                  <option key={l} value={l} disabled={!available.includes(l)}>{LEVEL_NAMES[l]}{available.includes(l) ? "" : " (no data)"}</option>
                ))}
              </select>
            </label>
            {(growthMode || tab === "rankings") && window_ ? (
              <>
                <div className="seg">
                  {(["monthly", "weekly", "daily"].includes(metric?.frequency ?? "") ? [0.25, 0.5, 1, 3, 5] : [1, 3, 5, 10]).map((y) => (
                    <button key={y} className={!win && (years === y || (y === 1 && years < 1 && !["monthly", "weekly", "daily"].includes(metric?.frequency ?? ""))) ? "on" : ""}
                      title={y < 1 ? "Annualized change over the last " + (y * 12) + " months" : undefined}
                      onClick={() => { setYears(y); setWin(null); }}>{y < 1 ? `${y * 12}M` : `${y}Y`}</button>
                  ))}
                </div>
                <div className="chip range-chip">
                  <select value={window_[0]} onChange={(e) => setWin([e.target.value, window_[1]])} aria-label="Window start">
                    {periods.filter((p) => p < window_[1]).map((p) => <option key={p} value={p}>{fmtPeriod(p, metric!.frequency)}</option>)}
                  </select>
                  <span className="arrow">→</span>
                  <select value={window_[1]} onChange={(e) => setWin([window_[0] < e.target.value ? window_[0] : periods[0], e.target.value])} aria-label="Window end">
                    {periods.filter((p) => p > periods[0]).map((p) => <option key={p} value={p}>{fmtPeriod(p, metric!.frequency)}</option>)}
                  </select>
                </div>
              </>
            ) : periods.length > 0 && period_ ? (
              <div className="chip slider-chip">
                <span className="period">{fmtPeriod(period_, metric!.frequency)}</span>
                <input type="range" min={0} max={periods.length - 1} value={periods.indexOf(period_)}
                  onChange={(e) => setPeriod(periods[Number(e.target.value)])} aria-label="Period" />
              </div>
            ) : null}
          </div>
        </section>
        {tab === "map" && !overview && !selected && !askOpen && metrics && (
          <StartHere metrics={mapMetrics} active={startId} open={startOpen} onToggle={() => setStartOpen((x) => !x)} onPick={pickStart} />
        )}
      </div>
      <main className="stage">
        <div className="map-wrap">
          <MapView boundaries={boundaries} level={level ?? "state"}
            bins={screenOn ? screenBins!.bins : flowScale?.bins ?? scale?.bins ?? emptyBins}
            tvals={screenOn ? screenBins!.tvals : flowScale?.tvals ?? tvals}
            colors={screenOn ? theme.sequential : flowScale?.colors ?? scale?.colors ?? SEQUENTIAL}
            smooth={view.smooth} threeD={view.threeD} dark={view.dark} grid={view.grid} gridUrl={DEMO ? undefined : "/tiles/grid.pmtiles"}
            freight={view.freight} flows={view.flows} freightUrl={DEMO ? undefined : "/tiles/freight.pmtiles"}
            towers={view.towers} towersUrl={DEMO ? undefined : "/tiles/towers.pmtiles"}
            reits={view.reits ? reitPts : null} reitFilter={reitFilter}
            selected={selected} fitTo={fitTo} onHover={setHover} onSelect={(g) => selectPlace(g)} onZoom={setZoom} blankBasemap={api.demo} />
          {screenOn && screenMap && (
            <div className="legend screen-legend">
              <div className="legend-title">Screen: <b>{screenMap.label}</b></div>
              <div className="muted small">{screenMap.codes.size.toLocaleString()} {LEVEL_NAMES[screenMap.level].toLowerCase()} pass, shaded; the rest are blank.</div>
              <div className="row gap" style={{ marginTop: 8 }}>
                <button className="btn small-btn" onClick={() => setTab("screen")}>Back to screen</button>
                <button className="btn small-btn" onClick={() => setScreenMap(null)}>Clear</button>
              </div>
            </div>
          )}
          {!screenOn && metric && flowScale && flows && (
            <div className="legend">
              <div className="legend-title">Net moves with {selName}<span className="muted"> · {flows.year ?? ""}</span></div>
              <div className={"ramp" + (view.smooth ? " smooth" : "")}
                style={view.smooth ? { background: `linear-gradient(90deg, ${flowScale.colors.join(", ")})` } : undefined}>
                {!view.smooth && flowScale.colors.map((c, i) => <span key={i} style={{ background: c }} />)}
              </div>
              <div className="ramp-labels">
                <span>More moved there<b>{fmtValue(flowScale.cap, "people", true)}+</b></span>
                <span className="r">More came here<b>{fmtValue(flowScale.cap, "people", true)}+</b></span>
              </div>
              <div className="legend-foot">IRS tax-return moves between named county pairs. Click a county elsewhere to switch.</div>
            </div>
          )}
          {!screenOn && metric && !flowScale && (
            <div className="legend">
              <div className="legend-title">
                {growthMode ? (metric.growth === "none" ? perCapLabel(metric) : "Growth percentile") : (period_ ? fmtPeriod(period_, metric.frequency) : "")}
                <span className="muted"> · {LEVEL_NAMES[level ?? "state"]}</span>
              </div>
              {scale ? (() => {
                const L = scale.legend;
                const lo = L.find((b) => Number.isFinite(b.range[0]))?.range[0];
                const hi = [...L].reverse().find((b) => Number.isFinite(b.range[1]))?.range[1];
                return (
                  <>
                    <div className={"ramp" + (view.smooth ? " smooth" : "")}
                      style={view.smooth ? { background: `linear-gradient(90deg, ${scale.colors.join(", ")})` } : undefined}>
                      {!view.smooth && L.map((b, i) => (
                        <span key={i} style={{ background: b.color }}
                          title={`${b.label ? b.label + ": " : ""}${Number.isFinite(b.range[0]) ? `${unitLabel(b.range[0])} to ${unitLabel(b.range[1])}` : "none"}`} />
                      ))}
                    </div>
                    <div className="ramp-labels">
                      <span>{growthMode ? "Slowest" : "Low"}<b>{lo != null ? unitLabel(lo) : ""}</b></span>
                      <span className="r">{growthMode ? "Fastest" : "High"}<b>{hi != null ? unitLabel(hi) : ""}</b></span>
                    </div>
                    <div className="legend-foot"><span className="sw nodata" /> No data</div>
                  </>
                );
              })() : (
                <div className="muted small">{rowsErr ?? "Loading…"}</div>
              )}
            </div>
          )}
          <div className="viewbar" role="toolbar" aria-label="View">
            {periods.length > 1 && (
              <button className={"vb play" + (playing ? " on" : "")} onClick={play} title="Play the time-lapse">
                {playing
                  ? <svg viewBox="0 0 16 16"><rect x="4" y="3" width="3" height="10" rx="1" /><rect x="9" y="3" width="3" height="10" rx="1" /></svg>
                  : <svg viewBox="0 0 16 16"><path d="M5 3.2v9.6a.6.6 0 0 0 .9.5l7.4-4.8a.6.6 0 0 0 0-1L5.9 2.7a.6.6 0 0 0-.9.5z" /></svg>}
                <span>{playing ? playLabel : "Play"}</span>
              </button>
            )}
            <button className={"vb" + (view.threeD ? " on" : "")} onClick={() => toggle("threeD")} title="Raise each place by its value">3D</button>
            <button className={"vb" + (view.smooth ? " on" : "")} onClick={() => toggle("smooth")} title="Continuous color instead of 7 steps">Smooth</button>
            {!DEMO && <button className={"vb" + (view.grid ? " on" : "")} onClick={() => toggle("grid")} title="High-voltage transmission lines (230 kV+) and substations. HIFLD data, frozen around 2022-23">Grid</button>}
            {!DEMO && <button className={"vb" + (view.freight ? " on" : "")} onClick={() => toggle("freight")} title="Class I rail lines, rail intermodal ramps, principal ports and commercial airports (BTS National Transportation Atlas)">Freight</button>}
            {!DEMO && <button className={"vb" + (view.flows ? " on" : "")} onClick={() => toggle("flows")} title="Largest domestic freight flows between regions by value, latest year (BTS/FHWA Freight Analysis Framework)">Flows</button>}
            {!DEMO && <button className={"vb" + (view.towers ? " on" : "")} onClick={() => toggle("towers")} title="FCC-registered towers (over 200 ft or near airports), colored by owner">Towers</button>}
            <button className={"vb" + (view.reits ? " on" : "")} onClick={() => { if (view.reits) setReitFilter(null); toggle("reits"); }} title="Properties owned by REITs, from their 10-K Schedule III (city-level locations)">REITs</button>
            <button className={"vb" + (view.dark ? " on" : "")} onClick={() => toggle("dark")} title="Dark map">
              <svg viewBox="0 0 16 16"><path d="M13.5 9.6A5.6 5.6 0 0 1 6.4 2.5a5.6 5.6 0 1 0 7.1 7.1z" /></svg>
            </button>
          </div>
          {view.grid && !DEMO && (
            <div className="gridkey" aria-label="Grid key">
              {[["765", "#d4380d"], ["500", "#fa8c16"], ["345", "#7c3aed"], ["230", "#475569"]].map(([k, c]) => (
                <span key={k}><i style={{ background: c }} />{k}</span>))}
              <span className="muted">kV · dots are substations · HIFLD, ~2022</span>
            </div>
          )}
          {view.freight && !DEMO && (
            <div className="gridkey freightkey" aria-label="Freight key" style={view.grid ? { bottom: 116 } : undefined}>
              <span><i className="ln" style={{ background: view.dark ? "#c9cdd6" : "#3d3a35" }} />Class I rail</span>
              <span><i className="dt" style={{ background: "#d4380d" }} />Intermodal ramp</span>
              <span><i className="dt" style={{ background: "#2f6fd0" }} />Port (size = tons)</span>
              <span><i className="dt" style={{ background: "#7c3aed" }} />Airport</span>
              <span className="muted">BTS NTAD</span>
            </div>
          )}
          {view.flows && !DEMO && (
            <div className="gridkey freightkey" aria-label="Freight flows key"
              style={{ bottom: 76 + (view.grid ? 40 : 0) + (view.freight ? 40 : 0) }}>
              <span><i className="ln" style={{ background: view.dark ? "#f0a43a" : "#0b5e57", height: 3 }} />Freight flow (width = value)</span>
              <span className="muted">Top 1,500 region pairs · curves bend right in the direction of travel · FAF5</span>
            </div>
          )}
          {view.towers && !DEMO && (
            <div className="gridkey freightkey" aria-label="Towers key"
              style={{ bottom: 76 + (view.grid ? 40 : 0) + (view.freight ? 40 : 0) + (view.flows ? 40 : 0) }}>
              {TOWER_KEY.map(([k, c]) => <span key={k}><i className="dt" style={{ background: c }} />{k}</span>)}
              <span className="muted">FCC towers 200 ft+ · hollow = approved, not built</span>
            </div>
          )}
          {view.reits && (
            <div className="gridkey freightkey" aria-label="REITs key"
              style={{ bottom: 76 + (view.grid ? 40 : 0) + (view.freight ? 40 : 0) + (view.flows ? 40 : 0) + (view.towers ? 40 : 0) }}>
              {REIT_KEY.map(([k, c]) => <span key={k}><i className="dt" style={{ background: c }} />{k}</span>)}
              <span className="muted">{reitFilter ? `${reitFilter} only · ` : ""}REIT properties at city level · 10-K Schedule III{reitFilter ? " · " : ""}
                {reitFilter && <button className="linkish" onClick={() => setReitFilter(null)}>show all</button>}</span>
            </div>
          )}
          {hover && hoverText && (
            <div className="tooltip" style={{ left: hover.x + 14, top: hover.y + 14 }}>
              <div className="tt-head">{!flowScale && scale?.bins.has(hover.code) && <span className="sw" style={{ background: scale.colors[scale.bins.get(hover.code)!] }} />}<b>{hoverText.name}</b></div>
              <div>{hoverText.value}{!growthMode && period_ && !flowScale ? ` (${fmtPeriod(period_, metric!.frequency)})` : ""}</div>
              {hoverText.r && "annual_rate_pct" in hoverText.r && <div>{fmtGrowth(hoverText.r.annual_rate_pct, metric!, true)} · {ordinal(hoverText.r.rank)} of {hoverText.r.places_ranked}</div>}
              {hoverText.r && "per_1k" in hoverText.r && <div>{fmtValue(hoverText.r.total, metric!.unit)} total{hoverText.r.per_1k != null ? `, ${fmtPerCap(hoverText.r.per_1k, metric!)}` : ""} · {ordinal(hoverText.r.rank)} of {hoverText.r.places_ranked}</div>}
            </div>
          )}
          {level === "tract" && mode === "growth" && (
            <div className="note">Census tracts show the latest level. Growth and rankings start at counties.</div>
          )}
          {level && level !== "tract" && geo === "auto" && target !== level && (
            <div className="note">{metric?.name} isn't published for {LEVEL_NAMES[target].toLowerCase()}; showing {LEVEL_NAMES[level].toLowerCase()}.</div>
          )}
        </div>
        {tab !== "map" && <div className="sheet">
        {tab === "rankings" && metric && level && window_ && (
          <Rankings api={api} metric={metric} level={level} window={window_} rows={level === "tract" ? [] : rows} error={level === "tract" ? "Rankings start at counties. Zoom out or pick County in the geography menu." : rowsErr} selected={selected}
            onSelect={(g) => selectPlace(g)} colorOf={(c) => { const b = scale?.bins.get(c); return b == null ? undefined : scale!.colors[b]; }} />
        )}
        {tab === "distress" && <Distress api={api} onShowLayer={(id) => { setMetricId(id); setTab("map"); }}
          view={distressView} onView={setDistressView} place={place ? { geo_id: place.geo_id, name: place.name } : null} onPlace={setSelected} />}
        {tab === "screen" && <Screen api={api} metrics={mapMetrics} onOpenPlace={(g) => (g.startsWith("cbsa:") ? setOverview(g) : selectPlace(g))}
          initial={screenEnc} onState={setScreenEnc}
          onShowOnMap={(lv, codes, label) => { setScreenMap({ level: lv, codes: new Set(codes), label }); setGeo(lv); setTab("map"); }} />}
        {tab === "banks" && <Banks api={api} />}
        {tab === "projections" && <Projections api={api} />}
        {tab === "reits" && <Reits api={api} onShowOnMap={(t) => { setReitFilter(t); setView((v) => ({ ...v, reits: true })); setTab("map"); }} />}
        {tab === "sites" && owner && <Sites api={api} at={siteAt} onAt={setSiteAt} onSaveDeal={(d) => { setDealDraft(d); setTab("deals"); }} />}
        {tab === "deals" && owner && <Deals api={api} draft={dealDraft} onDraftUsed={() => setDealDraft(null)}
          onOpenSite={(lat, lon, label, tract) => { setSiteAt({ lat, lon, label, tract }); setTab("sites"); }} />}
        {(tab === "sites" || tab === "deals") && !owner && <div className="muted pad">This part of Overlay is private.</div>}
        {tab === "ideas" && <Ideas api={api} />}
        {tab === "how" && <HowItWorks api={api} />}
        {tab === "data" && <Directory api={api} view={dataView} setView={setDataView} onPlace={(g) => selectPlace(g)} onShow={(id) => { setMetricId(id); setTab("map"); }} />}
        </div>}
        {overview && metrics && <div className="sheet ov-sheet">
          <Overview key={overview} api={api} geoId={overview} metrics={metrics} us={us} onClose={() => setOverview(null)}
            onPickMetric={(id) => { setMetricId(id); setGeo("cbsa"); setSelected(overview); setOverview(null); setTab("map"); }}
            onOpenPlace={(g) => { setSelected(g); setGeo("county"); setOverview(null); setTab("map"); }} />
        </div>}
        <Ask open={askOpen} onClose={() => setAskOpen(false)} contextLabel={askLabel} getContext={askContext} suggestions={askSuggestions} />
        {(selected) && metrics && !askOpen && !overview && (
          <PlacePanel place={place} loading={placeLoading} metrics={metrics} current={metric?.metric_id ?? ""}
            window={window_} rank={selRank} onClose={() => setSelected(null)} flows={flowsOn ? flows : null} trade={tradeOn ? trade : null} health={healthOn ? health : null} us={us}
            scores={scores} peers={peers}
            onOverview={place?.level === "cbsa" && place.geo_id === selected ? () => setOverview(place.geo_id) : undefined}
            cmbs={cmbs} onCmbs={() => { setDistressView("cmbs"); setTab("distress"); }}
            onPickMetric={(id) => { setMetricId(id); setTab("map"); }} onOpenPlace={(g) => setSelected(g)} />
        )}
      </main>
      {err && metrics && <div className="toast" onClick={() => setErr(null)}>{err}</div>}
    </div>
  );
}
