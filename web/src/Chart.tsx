import { useId, useState } from "react";
import { fmtPeriod, fmtValue } from "./format";
import type { Metric } from "./types";

const W = 340, H = 110, PAD = { l: 4, r: 4, t: 8, b: 16 };

/** One metric over time for one place: a 2px line, crosshair and value on hover, first/last labels. */
export default function Chart({ points, metric, window }: {
  points: [string, number][];
  metric: Metric;
  window?: [string, string] | null;
}) {
  const [hi, setHi] = useState<number | null>(null);
  const gid = useId().replace(/:/g, "");
  if (points.length < 2) return <div className="chart-empty">Not enough history</div>;
  const xs = points.map((p) => Date.parse(p[0]));
  const ys = points.map((p) => p[1]);
  const x0 = xs[0], x1 = xs[xs.length - 1];
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  if (y0 === y1) { y0 -= 1; y1 += 1; }
  const pad = (y1 - y0) * 0.08;
  y0 -= pad; y1 += pad;
  const sx = (x: number) => PAD.l + ((x - x0) / (x1 - x0)) * (W - PAD.l - PAD.r);
  const sy = (y: number) => PAD.t + (1 - (y - y0) / (y1 - y0)) * (H - PAD.t - PAD.b);
  const d = points.map((p, i) => `${i ? "L" : "M"}${sx(xs[i]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join("");
  const zero = y0 < 0 && y1 > 0 ? sy(0) : null;
  const area = `${d}L${sx(xs[xs.length - 1]).toFixed(1)},${H - PAD.b}L${sx(xs[0]).toFixed(1)},${H - PAD.b}Z`;

  function onMove(e: React.PointerEvent<SVGRectElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    const x = x0 + ((e.clientX - r.left) / r.width) * (x1 - x0);
    let best = 0;
    for (let i = 1; i < xs.length; i++) if (Math.abs(xs[i] - x) < Math.abs(xs[best] - x)) best = i;
    setHi(best);
  }
  const wx = window ? [sx(Date.parse(window[0])), sx(Date.parse(window[1]))] : null;

  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${metric.name} over time`}>
        <defs>
          <linearGradient id={gid} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor="#1a2367" stopOpacity="0.16" />
            <stop offset="100%" stopColor="#1a2367" stopOpacity="0" />
          </linearGradient>
        </defs>
        {wx && <rect x={Math.min(wx[0], wx[1])} y={PAD.t} width={Math.abs(wx[1] - wx[0])} height={H - PAD.t - PAD.b} className="chart-window" />}
        <line x1={PAD.l} x2={W - PAD.r} y1={H - PAD.b} y2={H - PAD.b} className="chart-base" />
        {zero != null && <line x1={PAD.l} x2={W - PAD.r} y1={zero} y2={zero} className="chart-zero" />}
        <path d={area} fill={`url(#${gid})`} />
        <path d={d} className="chart-line" />
        {hi != null && (
          <g>
            <line x1={sx(xs[hi])} x2={sx(xs[hi])} y1={PAD.t} y2={H - PAD.b} className="chart-cross" />
            <circle cx={sx(xs[hi])} cy={sy(ys[hi])} r={4} className="chart-dot" />
          </g>
        )}
        <text x={PAD.l} y={H - 3} className="chart-tick">{fmtPeriod(points[0][0], metric.frequency)}</text>
        <text x={W - PAD.r} y={H - 3} textAnchor="end" className="chart-tick">{fmtPeriod(points[points.length - 1][0], metric.frequency)}</text>
        <rect x={0} y={0} width={W} height={H} fill="transparent" onPointerMove={onMove} onPointerLeave={() => setHi(null)} />
      </svg>
      {hi != null && (
        <div className="chart-tip" style={{ left: `${(sx(xs[hi]) / W) * 100}%` }}>
          <b>{fmtValue(ys[hi], metric.unit)}</b> {fmtPeriod(points[hi][0], metric.frequency)}
        </div>
      )}
    </div>
  );
}
