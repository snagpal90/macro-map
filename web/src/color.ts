// Map color themes. Diverging runs slowest -> fastest with a quiet middle; sequential runs low -> high.
export interface Theme { id: string; name: string; diverging: string[]; sequential: string[] }
export const THEMES: Theme[] = [
  { id: "editorial", name: "Clay & Teal",
    diverging: ["#8c4a1d", "#c2814a", "#e6c29b", "#efe7da", "#a9d2c8", "#4f9e92", "#0b5e57"],
    sequential: ["#ecf3ef", "#cde4dc", "#a3cfc3", "#72b3a6", "#449488", "#1d746b", "#0b524c"] },
  { id: "orchid", name: "Orchid & Jade",
    diverging: ["#6d1f56", "#a8538e", "#dcb2d1", "#f3efef", "#b5e2cc", "#43a883", "#0b6b4f"],
    sequential: ["#e4f4ec", "#bfe5d2", "#8fd0b4", "#5bb594", "#329578", "#18745e", "#0b4f42"] },
  { id: "ember", name: "Ember & Indigo",
    diverging: ["#9a3412", "#e0733f", "#f6c7a8", "#f3f0ec", "#c5c8f1", "#6b70d8", "#2f2a91"],
    sequential: ["#ecebfb", "#cfd0f5", "#a9aaec", "#8282df", "#5f5bcc", "#4238ad", "#2a2179"] },
  { id: "earth", name: "Earth & Teal",
    diverging: ["#8c510a", "#c8963e", "#ead9ad", "#f2efe8", "#b3e0d8", "#4fa79e", "#01665e"],
    sequential: ["#d6efc2", "#a3dbb7", "#5fc0bf", "#2c9fc2", "#2272b0", "#253f94", "#1a2367"] },
  { id: "gold", name: "Gold & Violet",
    diverging: ["#7a5200", "#c9961a", "#efd88f", "#f3f1ea", "#d9c8ef", "#9368d3", "#4a238c"],
    sequential: ["#fbf3d5", "#f6df9a", "#eec25a", "#dd9b2b", "#bb7116", "#8c4d0f", "#5c300a"] },
  { id: "night", name: "Copper & Ice",
    diverging: ["#7c2d12", "#c2612f", "#eab18c", "#eef0f2", "#a9d8ec", "#3d9bd0", "#0c4f8a"],
    sequential: ["#f1f5f9", "#cbd5e1", "#94a3b8", "#64748b", "#475569", "#334155", "#0f172a"] },
];
export const DEFAULT_THEME = "editorial";
/** Dark mode always uses this pair: cool blue for slow, amber for fast, a dark neutral middle. */
export const DARK_THEME: Theme = { id: "dark", name: "Dark",
  diverging: ["#7d8fe8", "#4b5bb0", "#2f3766", "#2a2e36", "#6e4c1e", "#b8792a", "#fbb35c"],
  sequential: ["#2b2a25", "#47391f", "#664a1f", "#8a5e22", "#b07628", "#d69238", "#fbb35c"] };
export const themeOf = (id: string | null | undefined) => THEMES.find((t) => t.id === id) ?? THEMES[0];
export const SEQUENTIAL = THEMES[0].sequential;
export const DIVERGING = THEMES[0].diverging;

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
