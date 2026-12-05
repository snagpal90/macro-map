// Map colors, from ColorBrewer (designed for maps and safe for common color blindness).
// Sequential (how much): YlGnBu, pale green-blue to deep indigo.
// Diverging (growth percentile): BrBG, brown for the slowest, sand in the middle, teal for the fastest.
// Deliberately not red/blue, which reads as an election map.
export const SEQUENTIAL = ["#d6efc2", "#a3dbb7", "#5fc0bf", "#2c9fc2", "#2272b0", "#253f94", "#1a2367"];
export const DIVERGING = ["#8c510a", "#c8963e", "#ead9ad", "#f2efe8", "#b3e0d8", "#4fa79e", "#01665e"];

export interface Bin {
  color: string;
  lo: number;
  hi: number;
}

/** Quantile bins over values: each color holds about the same number of places. */
export function quantileBins(values: number[], colors = SEQUENTIAL): { breaks: number[]; bins: Bin[] } {
  const v = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!v.length) return { breaks: [], bins: [] };
  const k = colors.length;
  const breaks: number[] = [];
  for (let i = 1; i < k; i++) breaks.push(v[Math.min(v.length - 1, Math.floor((i * v.length) / k))]);
  const edges = [v[0], ...breaks, v[v.length - 1]];
  return { breaks, bins: colors.map((c, i) => ({ color: c, lo: edges[i], hi: edges[i + 1] })) };
}

export function binOf(x: number, breaks: number[]): number {
  let i = 0;
  while (i < breaks.length && x >= breaks[i]) i++;
  return i;
}

/** Percentile (0-100, 100 = fastest) to one of 7 equal bands. */
export const percentileBin = (p: number) => Math.min(6, Math.floor(p / (100 / 7)));
export const PERCENTILE_LABELS = ["Bottom 14%", "14-29th", "29-43rd", "Middle", "57-71st", "71-86th", "Top 14%"];
