import { useState } from "react";

export interface Series {
  name: string;
  className: string;
  points: { x: number; y: number }[];
}

const W = 560;
const H = 190;
const PAD = { left: 40, right: 12, top: 10, bottom: 26 };

/** Smallest "tidy" even number at or above the data, so the middle gridline is readable too. */
function roundUp(value: number): number {
  const unit = 10 ** Math.floor(Math.log10(value));
  const steps = unit === 1 ? [2, 4, 6, 8, 10] : [1, 1.2, 1.6, 2, 3, 4, 5, 6, 8, 10];
  return unit * steps.find((s) => s * unit >= value)!;
}

/** A small line chart: one axis, direct hover readout, no dependency. */
export function LineChart({
  label,
  series,
  max,
  formatX,
  formatY,
  xTitle,
}: {
  label: string;
  series: Series[];
  max?: number;
  formatX: (x: number) => string;
  formatY: (y: number) => string;
  xTitle?: string;
}) {
  const [at, setAt] = useState<number | null>(null);
  const xs = [...new Set(series.flatMap((s) => s.points.map((p) => p.x)))].sort((a, b) => a - b);
  if (!xs.length) return null;
  const top = max ?? roundUp(Math.max(1, ...series.flatMap((s) => s.points.map((p) => p.y))));
  const x0 = xs[0];
  const span = xs[xs.length - 1] - x0 || 1;
  const px = (x: number) => PAD.left + ((x - x0) / span) * (W - PAD.left - PAD.right);
  const py = (y: number) => H - PAD.bottom - (Math.min(y, top) / top) * (H - PAD.top - PAD.bottom);
  const ticks = [0, 0.5, 1].map((t) => t * top);
  const labels = xs.length > 5 ? [xs[0], xs[Math.floor(xs.length / 2)], xs[xs.length - 1]] : xs;

  const move = (event: React.MouseEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const x = x0 + (((event.clientX - box.left) / box.width) * W - PAD.left) / ((W - PAD.left - PAD.right) / span);
    setAt(xs.reduce((best, v) => (Math.abs(v - x) < Math.abs(best - x) ? v : best), xs[0]));
  };

  const read = at ?? xs[xs.length - 1];
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} onMouseMove={move} onMouseLeave={() => setAt(null)}>
        {ticks.map((t) => (
          <g key={t}>
            <line className="grid" x1={PAD.left} x2={W - PAD.right} y1={py(t)} y2={py(t)} />
            <text x={PAD.left - 6} y={py(t) + 4} textAnchor="end">
              {formatY(t)}
            </text>
          </g>
        ))}
        {labels.map((x, i) => (
          <text key={x} x={px(x)} y={H - 8} textAnchor={i === 0 ? "start" : i === labels.length - 1 ? "end" : "middle"}>
            {formatX(x)}
          </text>
        ))}
        {at !== null && <line className="cursor" x1={px(at)} x2={px(at)} y1={PAD.top} y2={H - PAD.bottom} />}
        {series.map((s) => (
          <g key={s.name} className={`series ${s.className}`}>
            <polyline points={s.points.map((p) => `${px(p.x)},${py(p.y)}`).join(" ")} />
            {(xs.length <= 8 ? s.points : s.points.filter((p) => p.x === at)).map((p) => (
              <circle key={p.x} cx={px(p.x)} cy={py(p.y)} r={3.5} />
            ))}
          </g>
        ))}
      </svg>
      <figcaption>
        <span className="muted">
          {xTitle ? `${xTitle} ` : "At "}
          {formatX(read)}
        </span>
        {series.map((s) => {
          const point = s.points.find((p) => p.x === read);
          return (
            <span key={s.name} className="readout">
              <i className={`key line ${s.className}`} /> {s.name} <b>{point ? formatY(point.y) : "–"}</b>
            </span>
          );
        })}
      </figcaption>
    </figure>
  );
}
