// Place scorecard: a place's percentile among its peers on each layer, read off the peer quantiles that the
// nightly job stores (pipeline/scorecard.py). The statistics here must match that file's.
import type { Level, Metric, PeerDist, PeerStat, Place } from "./types";

export type Stat = PeerStat["stat"];
export interface Score { stat: Stat; pct: number; x: number; years: number; peers: number; end: string; start: string | null }

/** Map window lengths (years) the nightly job precomputes; a custom window snaps to the nearest one. */
export const WINDOWS = [0.25, 0.5, 1, 3, 5, 10];
export function snapYears(start: string, end: string): number {
  const y = (Date.parse(end) - Date.parse(start)) / (365.25 * 864e5);
  if (!(y > 0)) return 5;
  return WINDOWS.reduce((b, w) => (Math.abs(Math.log(w / y)) < Math.abs(Math.log(b / y)) ? w : b), WINDOWS[0]);
}

/** The statistic that decides "stands out": growth for count and price layers, level for rates, per 1,000 for flows */
export function primaryStat(m: Metric): Stat {
  return m.growth === "none" ? "per1k" : m.growth === "diff" ? "level" : "growth";
}

const at = (pts: [string, number][] | undefined, period: string | null) => (period ? pts?.find((p) => p[0] === period)?.[1] : undefined);

function placeValue(place: Place, m: Metric, d: PeerStat): number | null {
  const pts = place.series[m.metric_id];
  const e = at(pts, d.end);
  if (e == null || !Number.isFinite(e)) return null;
  if (d.stat === "level") return e;
  if (d.stat === "per1k") {
    const yr = d.end.slice(0, 4);
    const pop = (place.series["pop_total"] ?? []).filter((p) => p[0].startsWith(yr));
    if (!pop.length) return null;
    const p = pop.reduce((a, x) => a + x[1], 0) / pop.length;
    return p > 0 ? (1000 * e) / p : null;
  }
  const s = at(pts, d.start);
  if (s == null || !d.start) return null;
  if (m.growth === "diff") return e - s;
  if (s <= 0 || e <= 0) return null;
  const yrs = (Date.parse(d.end) - Date.parse(d.start)) / (365.25 * 864e5);
  return 100 * (Math.pow(e / s, 1 / yrs) - 1);
}

/** Percentile (0-100) of x among the peers, by linear interpolation between the stored quantiles */
export function pctOf(x: number, q: number[]): number {
  if (x <= q[0]) return 0;
  if (x >= q[q.length - 1]) return 100;
  let lo = 0, hi = q.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (q[mid] <= x) lo = mid; else hi = mid; }
  // ties: with many peers on the same value, take the middle of the run
  let a = lo; while (a > 0 && q[a - 1] === x) a--;
  let b = lo; while (b < q.length - 1 && q[b + 1] === x) b++;
  if (q[lo] === x) return (100 * (a + b) / 2) / (q.length - 1);
  return (100 * (lo + (x - q[lo]) / (q[hi] - q[lo]))) / (q.length - 1);
}

/** Every layer's scores for one place: metric_id -> scores by statistic */
export function scorePlace(place: Place, metrics: Metric[], dist: PeerDist | null): Map<string, Partial<Record<Stat, Score>>> {
  const out = new Map<string, Partial<Record<Stat, Score>>>();
  if (!dist || dist.level !== place.level) return out;
  for (const m of metrics) {
    const ds = dist.layers[m.metric_id];
    if (!ds) continue;
    const r: Partial<Record<Stat, Score>> = {};
    for (const d of ds) {
      const x = placeValue(place, m, d);
      if (x == null || !Number.isFinite(x)) continue;
      r[d.stat] = { stat: d.stat, pct: pctOf(x, d.q), x, years: d.years, peers: d.peers, end: d.end, start: d.start };
    }
    if (Object.keys(r).length) out.set(m.metric_id, r);
  }
  return out;
}

export const scoreLevels: Level[] = ["state", "cbsa", "county"];
