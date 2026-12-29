import type { OverviewDoc } from "./overviewData";

export type Level = "nation" | "state" | "cbsa" | "county" | "tract";

export interface Metric {
  metric_id: string;
  name: string;
  description: string | null;
  unit: string;
  role: "driver" | "outcome" | "context";
  frequency: "annual" | "quarterly" | "monthly" | "weekly" | "daily";
  growth: "pct" | "diff" | "none";
  is_flow: boolean;
  source: string;
  source_url: string | null;
  /** periods (ISO dates) available at each level */
  levels: Partial<Record<Level, string[]>>;
}

/** code -> value for one map frame */
export type Frame = Record<string, number>;

export interface GrowthRow {
  code: string;
  geo_id: string;
  name: string;
  start_value: number;
  end_value: number;
  total_change_pct: number;
  annual_rate_pct: number;
  rank: number;
  percentile: number;
  places_ranked: number;
}

export interface FlowRow {
  code: string;
  geo_id: string;
  name: string;
  total: number;
  periods: number;
  start_population: number | null;
  per_1k: number | null;
  rank: number;
  percentile: number;
  places_ranked: number;
}

export type BBox = [number, number, number, number];

export interface Place {
  geo_id: string;
  name: string;
  level: Level;
  code: string;
  bbox: BBox | null;
  metros: { geo_id: string; name: string }[];
  series: Record<string, [string, number][]>;
}

export interface SearchHit {
  geo_id: string;
  name: string;
  level: Level;
  bbox: BBox | null;
}

export interface Release {
  fetched_at: string;
  source: string;
  dataset: string;
  status: string;
  rows: number | null;
}

/** One place's move between the previous reading and the new one (pipeline/changes.py) */
export interface Swing { geo_id: string; name: string; value: number | null; prev: number | null; chg: number | null; prev_chg: number | null; swing: number | null }
export interface DataChange {
  day: string; metric_id: string; name: string; unit: string; frequency: Metric["frequency"]; growth: Metric["growth"]; is_flow: boolean;
  source: string; level: Level; kind: "new_layer" | "new_period" | "revised" | "filled";
  latest_period: string | null; prev_period: string | null; new_periods: number; new_values: number; revised_values: number; revised_places: number;
  summary: { method?: "swing" | "change" | "flow"; us?: Omit<Swing, "geo_id" | "name">; up?: Swing | null; down?: Swing | null; compared?: number; typical_revision?: number | null; first_period?: string; places?: number };
}
export interface DataChanges {
  last_checked: string | null;
  days: { day: string; updated_at: string }[];
  changes: DataChange[];
  held: { source: string; dataset: string; fetched_at: string; reason: string | null }[];
}
export interface ChangeDetail {
  method?: "swing" | "change" | "flow"; up?: Swing[]; down?: Swing[];
  revisions?: { geo_id: string; name: string; period: string; old: number | null; new: number | null; chg: number | null }[];
}

export type IdeaStatus = "idea" | "scoping" | "in_progress" | "live" | "parked";
export interface Idea {
  id: number;
  key: string | null;
  title: string;
  status: IdeaStatus;
  category: string | null;
  notes: string | null;
  link: string | null;
  updated_at: string;
  updated_by: string | null;
}
export type IdeaDraft = Partial<Pick<Idea, "id" | "status" | "category" | "notes" | "link">> & { title: string };

export interface DirEntry {
  metric_id: string;
  name: string;
  description: string | null;
  unit: string;
  role: string;
  frequency: Metric["frequency"];
  growth: string;
  is_flow: boolean;
  source: string;
  agency: string;
  source_url: string | null;
  lag: string | null;
  check_needed?: boolean | null;
  stale_after_days?: number | null;
  last_loaded: string | null;
  coverage: Partial<Record<Level, { first: string; last: string; periods: number; places: number }>> | null;
}

export interface FlowPlace { geo_id: string; name: string; people: number; agi: number | null }
export interface FlowsInfo {
  geo_id: string;
  year: number | null;
  years: number[];
  from: FlowPlace[];
  to: FlowPlace[];
  /** county code -> net people moving to the selected county from that county */
  net: Record<string, number>;
  total_in: number;
  total_out: number;
}

export interface TradeItem { code?: string; name: string; value: number; container?: number | null; air?: number | null }
export interface TradeInfo {
  geo_id: string;
  period: string | null;
  total: number;
  ports: TradeItem[];
  countries: TradeItem[];
  products: TradeItem[];
}

export interface HealthSystem { name: string; hospitals: number; beds: number; independent: boolean }
export interface HealthInfo {
  geo_id: string;
  period: string | null;
  systems_year: number | null;
  hospitals: number;
  beds: number;
  systems: HealthSystem[];
  largest: { name: string; beds: number; system: string }[];
}

export interface Api {
  demo: boolean;
  metrics(): Promise<Metric[]>;
  layer(metric: string, level: Level, period: string): Promise<Frame>;
  growth(metric: string, level: Level, start: string, end: string): Promise<GrowthRow[]>;
  flowRank(metric: string, level: Level, start: string, end: string): Promise<FlowRow[]>;
  place(geoId: string): Promise<Place | null>;
  search(q: string): Promise<SearchHit[]>;
  releases(): Promise<Release[]>;
  lastDataChange: () => Promise<string | null>;
  dataChanges: () => Promise<DataChanges>;
  dataChange: (day: string, metric: string) => Promise<{ level: Level; detail: ChangeDetail }[]>;
  ideas(): Promise<Idea[]>;
  saveIdea(d: IdeaDraft): Promise<Idea>;
  deleteIdea(id: number): Promise<void>;
  directory(): Promise<DirEntry[]>;
  flows(geoId: string, year?: number): Promise<FlowsInfo>;
  trade(geoId: string): Promise<TradeInfo>;
  health(geoId: string): Promise<HealthInfo>;
  bankruptcies(days: number, all: boolean): Promise<BankruptcyList>;
  reits(): Promise<ReitSummary[]>;
  reit(ticker: string): Promise<ReitDetail | null>;
  reitPoints(): Promise<ReitPoint[]>;
  study(name: string): Promise<RentStudy | null>;
  marketCycle(): Promise<MarketCycleData>;
  screen(level: Level, floor: number, filters: ScreenFilter[], limit?: number): Promise<ScreenResult>;
  banks(): Promise<BankData>;
  cmbsLoans(f: CmbsFilter): Promise<CmbsLoanList>;
  peerDist(level: Level, years: number): Promise<PeerDist>;
  geocode(q: string): Promise<GeoMatch[]>;
  site(lat: number, lon: number, tract: string | null): Promise<Site>;
  whoami(): Promise<{ owner: boolean }>;
  metroCounties(geoId: string, metrics: string[]): Promise<MetroCounty[]>;
  marketOverview(geoId: string, version?: number): Promise<MarketOverview>;
  saveOverview(geoId: string, doc: OverviewDoc): Promise<{ id: number }>;
  saveNote(geoId: string, body: string): Promise<MarketNote>;
  deleteNote(id: number): Promise<void>;
  deals(): Promise<Deal[]>;
  deal(id: number): Promise<Deal | null>;
  saveDeal(d: Partial<Deal>): Promise<Deal>;
  deleteDeal(id: number): Promise<string[]>;
  dealFile(op: "get", d: { key: string }): Promise<Blob>;
  dealFile(op: "put", d: { deal: number; file: File }): Promise<DealFile[]>;
  dealFile(op: "delete", d: { deal: number; key: string }): Promise<DealFile[]>;
}

export const DEAL_STATUS = ["screening", "underwritten", "pursue", "offer", "under contract", "closed", "pass", "dead"] as const;
export type DealStatus = (typeof DEAL_STATUS)[number];
export const DEAL_DECISION = ["pursue", "watch", "pass"] as const;
export interface DealFile { name: string; key: string; size: number; added: string }
/** One screened deal. Field names match the deal.json packet (pipeline/deals.py). Rates are fractions. */
export interface Deal {
  deal_id: number; slug: string | null; name: string; address: string | null; city: string | null; state: string | null;
  lat: number | null; lon: number | null; tract: string | null; asset_type: string; subtype: string | null; status: DealStatus;
  asking_price: number | null; our_price: number | null; size: number | null; size_unit: string | null; year_built: number | null;
  occupancy: number | null; noi_inplace: number | null; our_noi: number | null; broker_cap: number | null; our_cap: number | null;
  exit_cap: number | null; levered_irr: number | null; unlevered_irr: number | null; equity_multiple: number | null;
  dscr_year1: number | null; walt_years: number | null; anchors: string | null; broker: string | null; received: string | null;
  reviewed_on: string | null; decision: string | null; decision_reason: string | null; memo_url: string | null;
  model_url: string | null; notes: string | null; data?: Record<string, unknown>; files: DealFile[];
  created_at: string; updated_at: string; updated_by: string | null; versions?: number;
}

export interface ReitSummary { ticker: string; name: string; sector: string; filed: string; properties: number; located: number }
export interface ReitRow {
  i: number; name: string; group: string | null; location: string | null; type: string | null;
  city: string | null; state: string | null; lat: number | null; lon: number | null; precision: string; county: string | null;
  encumbrances: number | null; initial_land: number | null; initial_bldg: number | null; gross_land: number | null;
  gross_bldg: number | null; gross_total: number | null; accum_depr: number | null; year_built: number | null; year_acquired: number | null;
}
export interface ReitDetail extends ReitSummary {
  cik: number; accession: string; url: string; reported_total: number | null; parsed_total: number | null;
  totals: { encumbrances: number | null; gross_total: number | null; accum_depr: number | null; initial: number | null };
  by_state: { state: string; n: number; gross_total: number | null }[];
  rows: ReitRow[];
}
/** [ticker, name, lat, lon, gross_total, sector, city, state] */
export type ReitPoint = [string, string, number, number, number | null, string, string | null, string | null];

export interface BankruptcyCase {
  docket_id: number;
  case_name: string;
  court_id: string;
  state: string | null;
  date_filed: string | null;
  chapter: string | null;
  category: string;
  matched: string | null;
  docket_number: string | null;
  url: string | null;
  first_seen: string;
}
export interface BankruptcyList { cases: BankruptcyCase[]; checked_at: string | null; total_other: number }

/** Where map shapes come from: one PMTiles archive with a layer per level, or (demo) GeoJSON files. */
export type Boundaries =
  | { kind: "pmtiles"; url: string; levels: Level[] }
  | { kind: "geojson"; urls: Partial<Record<Level, string>>; levels: Level[] };

/** FDIC call report CRE screen (Banks tab). Dollars are whole dollars; rates are fractions. */
export type BankSeg = "mf" | "cre" | "cons" | "all";
/** Order of the values in each Bank.seg array (matches mm_banks in db/migrations/026_banks.sql). */
export const BANK_SEG_FIELDS = ["bal", "pct_loans", "pct_cap", "pd30", "nc", "pd_rate", "nc_rate", "nc_rate_yr", "nc_chg_q",
  "nc_chg_yoy", "nco_rate", "bal_chg_yoy", "score", "tier", "pd_chg_q"] as const;
export type BankWarn = "cre_conc" | "cons_conc" | "unreal" | "wholesale" | "pd_rising";
export type BankSegField = typeof BANK_SEG_FIELDS[number];
export interface Bank {
  cert: number; name: string; city: string | null; state: string; metro: string | null; holding_co: string | null; website: string | null;
  status: string; assets: number | null; lev: number | null; nyc: boolean | null; note: string | null; note_as_of: string | null;
  cre_growth_3y?: number | null; unreal_loss?: number | null; unreal_pct_t1?: number | null; wholesale_pct?: number | null;
  warn?: BankWarn[];
  seg: Record<BankSeg, (number | null)[] | null>;
}
export interface BankTrendRow { repdte: string; segment: BankSeg; banks: number; bal: number; nc: number; pd30: number; bal_ex: number; nc_ex: number }
export interface BankData {
  meta: { repdte: string; quarter: string; ex_names: Record<BankSeg, string[]>; updated_at: string } | null;
  trend: BankTrendRow[];
  banks: Bank[];
}
export interface CmbsFilter {
  geo: string | null;
  ptype: string | null;
  months: number | null;
  maxDscr: number | null;
  status: "dq" | "late" | null;
  maxDy?: number | null;
  special?: boolean | null;
  limit?: number;
}
export interface CmbsLoan {
  property_name: string | null; city: string | null; state: string | null; geo_id: string | null; ptype: string | null;
  balance: number; maturity: string | null; status: string | null; dscr: number | null; occupancy: number | null;
  modified: boolean | null; report_end: string | null; trust_cik: string; asset_number: string | null; deal: string | null;
  address?: string | null; zip?: string | null; units?: number | null; sqft?: number | null; debt_yield?: number | null;
  noi?: number | null; value?: number | null; originator?: string | null; servicer?: string | null; ss_since?: string | null;
  workout?: string | null; accession?: string | null;
  /** Whole loan over the value of all its properties */
  ltv?: number | null;
  /** This deal holds one slice of a bigger loan; null when the report can't tell */
  split?: boolean | null;
}
export interface CmbsLoanList {
  as_of: string | null;
  summary: { properties: number; loans: number; balance: number; maturing_12m: number; dq: number;
    dscr_reported?: number; dscr_below_115?: number; dy_reported?: number; debt_yield?: number | null; refi_gap?: number; special?: number };
  by_type: { ptype: string; properties: number; balance: number }[];
  rows: CmbsLoan[];
}

export interface PeerStat { stat: "level" | "growth" | "per1k"; years: number; end: string; start: string | null; peers: number; q: number[] }
export interface PeerDist { level: Level; floor: number | null; layers: Record<string, PeerStat[]> }

// ---- Sites tab (one address) ----
export interface GeoMatch { label: string; lat: number; lon: number; tract: string | null; source: "census" | "osm" | "coords" }
export interface RingValue { value: number | null; tracts: number; oldest?: string | null; same_start: number | null; same_end: number | null }
export interface SiteRing { miles: number; tracts: number; values: Record<string, RingValue> }
/** [category, flag, count within 3 mi, 5 mi, 10 mi] */
export type PoiCount = [string, string | null, number, number, number];
export interface PoiNear { cat: string; flag: string | null; name: string; lat: number; lon: number; mi: number }
export interface Site {
  lat: number; lon: number;
  tract: string | null; county: string | null; cbsa: string | null; state: string | null;
  names: Record<string, string>;
  rings: SiteRing[];
  ring_periods: Record<string, { start: string | null; end: string | null }>;
  poi_counts: PoiCount[];
  poi_near: PoiNear[];
  poi_release: string | null;
}

/** Rent growth study output (studies/rent_growth/export.py), shown on the Projections tab. Growth values are log changes. */
export type StudyInput = "rent_g1" | "permits5_3y_per_1k" | "listings_yoy" | "pc_income" | "age_25_44_share";
export interface StudyMetro {
  cbsa: string; name: string; region: string; pop: number; score_pct: number; quintile: number; expected_rel: number | null;
  momentum_pct: number | null; inputs: Record<StudyInput, number | null>; inputs_pct: Record<StudyInput, number | null>; realized_1y: number | null;
  absorption?: number | null; supply_risk?: StudyInput[];
}
export interface StudySummary {
  score_ic: number; momentum_ic: number; score_worst: number; momentum_worst: number; years: string;
  fitted_ic?: number; fitted_worst?: number; beats_momentum?: number; n?: number; edge_t?: number | null;
}
export interface StudyYear { year: number; metros: number; score_ic: number | null; momentum_ic: number | null; fitted_ic?: number | null;
  absorption_ic?: number | null; median?: number | null; median_3y?: number | null }
export interface StudyQuintile { q: number; rel_per_year: number; worst_year: number; best_year: number; years_above_median: number }
export interface AbsorptionTest { absorption_ic: number; absorption_worst: number; absorption_positive: number; n: number; score_ic: number;
  score_plus_absorption_ic: number; score_plus_absorption_worst: number; pop_growth_ic: number; pop_growth_worst: number }
export interface RentStudy {
  built: string; synced_at?: string; status: string; status_note: string; target: string; universe: string;
  framing?: string; ic_meaning?: string;
  weights: { id: StudyInput; name: string; weight: number; fitted?: number }[];
  summary: StudySummary; summary_1y?: StudySummary;
  backtest: StudyYear[]; backtest_1y?: StudyYear[];
  quintiles: StudyQuintile[]; quintiles_1y?: StudyQuintile[];
  absorption_test?: Record<"3y" | "1y", AbsorptionTest>;
  layers: { id: string; name: string; group: string; mean_ic: number; same_sign_share: number; min_ic: number; max_ic: number; years: number }[];
  flips: { id: string; name: string; by_year: { year: number; ic: number | null }[] }[];
  readings: { id: string; label: string; note: string; metros: StudyMetro[] }[];
  caveats: string[];
}

/** Screen tab: one condition on one layer. Percentiles rank places against the others above the floor. */
export interface ScreenFilter {
  metric_id: string; stat: "level" | "growth" | "per1k"; years: number;
  pct_min?: number | null; pct_max?: number | null; val_min?: number | null; val_max?: number | null;
}
export interface ScreenResult {
  level: Level; floor: number | null; universe: number; matched: number;
  filters: { i: number; metric_id: string; stat: string; years: number | null; places: number; end: string | null; start: string | null }[];
  /** vals: [value, percentile] per filter, in filter order */
  rows: { geo_id: string; code: string; name: string; pop: number; vals: [number, number][] }[];
}

/** Market cycle view (pipeline/market_cycle.py). Percent values are percentages, not fractions. */
/** A metro's member county (or Virginia city): metric -> [period, value, value a year earlier] */
export interface MetroCounty { geo_id: string; name: string; vals: Record<string, [string, number, number | null]> }
export interface MarketNote { id: number; body: string; created_at: string }
export interface MarketOverview {
  /** true when the signed-in user isn't the owner: stories and notes are held back */
  private: boolean;
  story: { id: number; origin: "repo" | "app"; saved_at: string; doc: OverviewDoc } | null;
  versions: { id: number; origin: "repo" | "app"; written_at: string }[];
  notes: MarketNote[];
}
export interface CycleRow {
  geo_id: string; code: string; name: string; pop: number;
  mf_rent_3m: number | null; mf_rent_6m: number | null; mf_rent_12m: number | null; rent_vs_peak: number | null;
  pipeline_pct: number | null; permits_vs_peak: number | null; permits_latest: number | null; gross_yield: number | null;
  jobs_12m: number | null; pop_1y: number | null;
}
export interface MarketCycleData {
  asof: { mf_rent: string | null; permits: string | null; housing_units: string | null; jobs: string | null; pop: string | null } | null;
  updated_at: string | null;
  rows: CycleRow[];
}
