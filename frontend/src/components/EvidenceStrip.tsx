import { useState } from "react";
import type { Source, WindowInfo } from "../api";
import { clock } from "../format";

const SLOTS = 60;
const W = 12;
const LANES: { source: Source; label: string }[] = [
  { source: "gateway", label: "Gateway log" },
  { source: "auth", label: "Auth log" },
];
const HEIGHT = 178;
const BASE = 150;
const SCALE = 78;

/**
 * One column per ten-second window. The top lanes show whether each log could be trusted; the
 * bars underneath show what the detector was able to say about the clients in that window.
 */
export function EvidenceStrip({ windows }: { windows: WindowInfo[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const shown = windows.slice(-SLOTS);
  const most = Math.max(30, ...shown.map((w) => w.clients));
  const picked = hover === null ? shown[shown.length - 1] : shown[hover];
  const v = picked?.verdicts.hybrid;

  return (
    <figure className="strip">
      <div className="strip-grid">
        <div className="strip-labels" aria-hidden="true">
          {LANES.map((l) => (
            <span key={l.source}>{l.label}</span>
          ))}
          <span className="tall">Clients by verdict</span>
        </div>
        <svg
          viewBox={`0 0 ${SLOTS * W} ${HEIGHT}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`Telemetry health and hybrid verdicts for the last ${shown.length} windows`}
          onMouseLeave={() => setHover(null)}
        >
          {shown.map((w, i) => {
            const x = i * W;
            const verdicts = w.verdicts.hybrid;
            const h = (n: number) => (n / most) * SCALE;
            const suspicious = h(verdicts.SUSPICIOUS);
            const withheld = h(verdicts.INSUFFICIENT_EVIDENCE);
            const normal = h(verdicts.NORMAL);
            return (
              <g key={w.window} className={hover === i ? "col on" : "col"} onMouseEnter={() => setHover(i)}>
                <rect className="hit" x={x} y={0} width={W} height={HEIGHT} />
                {LANES.map((l, lane) => (
                  <rect
                    key={l.source}
                    className={`lane state-${w.states[l.source].toLowerCase()}`}
                    x={x + 1}
                    y={4 + lane * 26}
                    width={W - 2}
                    height={18}
                  />
                ))}
                <rect className="bar suspicious" x={x + 1} y={BASE - suspicious} width={W - 2} height={suspicious} />
                <rect
                  className="bar insufficient_evidence"
                  x={x + 1}
                  y={BASE - suspicious - withheld - (withheld ? 1 : 0)}
                  width={W - 2}
                  height={withheld}
                />
                <rect
                  className="bar normal"
                  x={x + 1}
                  y={BASE - suspicious - withheld - normal - (withheld ? 2 : 1)}
                  width={W - 2}
                  height={normal}
                />
                {w.fault_active && <rect className="fault" x={x} y={BASE + 6} width={W} height={5} />}
              </g>
            );
          })}
        </svg>
      </div>
      <figcaption>
        {picked && v ? (
          <span className="strip-read">
            {hover === null ? "Latest window" : "Window"} {clock(picked.start)}–{clock(picked.end)}: {v.SUSPICIOUS}{" "}
            suspicious, {v.INSUFFICIENT_EVIDENCE} withheld, {v.NORMAL} normal
          </span>
        ) : null}
        <span className="legend">
          Logs: <i className="key state-ok" /> Healthy <i className="key state-degraded" /> Degraded{" "}
          <i className="key state-silent" /> Silent
        </span>
        <span className="legend">
          Verdicts: <i className="key suspicious" /> Suspicious <i className="key insufficient_evidence" /> Withheld{" "}
          <i className="key normal" /> Normal <i className="key fault" /> Fault set by you
        </span>
      </figcaption>
    </figure>
  );
}
