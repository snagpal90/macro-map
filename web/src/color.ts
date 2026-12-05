// Map colors. Sequential (how much): one blue hue, light to dark.
// Diverging (growth percentile): red for the slowest, gray in the middle, blue for the fastest.
export const SEQUENTIAL = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"];
export const DIVERGING = ["#a8292a", "#e05a5b", "#f3aaaa", "#e4e4e4", "#9dc8f7", "#338ced", "#1757ac"];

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
