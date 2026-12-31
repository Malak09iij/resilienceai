import { useEffect, useState } from "react";
import { request, type Faults, type Row, type Status, type WindowInfo } from "../api";
import { EvidenceStrip } from "../components/EvidenceStrip";
import { LineChart } from "../components/LineChart";
import { Message, Section } from "../components/ui";
import { ACTIVITIES, clock } from "../format";
import { useData, useLive, useWindowKey } from "../live";
import { LivePerformance } from "./Comparison";

const HEALTHY: Faults = {
  missing_records: 0,
  missing_fields: 0,
  delayed_events: 0,
  duplicates: 0,
  auth_outage: false,
  gateway_outage: false,
};
const SHARES: { key: keyof Faults; label: string; help: string }[] = [
  { key: "missing_records", label: "Missing records", help: "Share of log events lost" },
  { key: "missing_fields", label: "Missing fields", help: "Share of values blanked" },
  { key: "delayed_events", label: "Delayed events", help: "Share arriving 5–30 s late" },
  { key: "duplicates", label: "Duplicated events", help: "Share delivered twice" },
];

const pick = (f: Faults): Faults =>
  Object.fromEntries((Object.keys(HEALTHY) as (keyof Faults)[]).map((k) => [k, f[k]])) as unknown as Faults;
const same = (a: Faults, b: Faults) => (Object.keys(HEALTHY) as (keyof Faults)[]).every((k) => a[k] === b[k]);

export function Lab(_: { args: string[] }) {
  const { status, accept } = useLive();
  const key = useWindowKey();
  const [draft, setDraft] = useState<Faults>(HEALTHY);
  const [background, setBackground] = useState(true);
  const [kind, setKind] = useState("brute_force");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const windows = useData<WindowInfo[]>("/api/windows?limit=60", key);
  const performance = useData<Row[]>("/api/performance", key);

  const applied = status?.faults ? pick(status.faults) : HEALTHY;
  const appliedKey = JSON.stringify(applied);
  // Follow the server, for example after a reset or a change made in another tab.
  useEffect(() => setDraft(JSON.parse(appliedKey)), [appliedKey]);

  if (!status) return <Message kind="loading">Waiting for the backend.</Message>;
  if (status.state === "unavailable") return <Message kind="error">{status.error}</Message>;

  const active = status.state === "running" || status.state === "paused";
  const run = async (action: () => Promise<string>) => {
    setBusy(true);
    try {
      setNotice({ kind: "ok", text: await action() });
    } catch (problem) {
      setNotice({ kind: "error", text: (problem as Error).message });
    } finally {
      setBusy(false);
    }
  };
  const control = (path: string, done: string, method = "POST", body?: unknown) =>
    run(async () => {
      accept(await request<Status>(path, method, body));
      return done;
    });

  return (
    <>
      <div className="lab">
        <Section title="Session">
          <label className="check">
            <input
              type="checkbox"
              checked={background}
              disabled={active}
              onChange={(e) => setBackground(e.target.checked)}
            />
            Include scheduled suspicious activity
          </label>
          <div className="actions">
            {!active && (
              <button
                className="primary"
                disabled={busy}
                onClick={() =>
                  control("/api/session/start", "Session started.", "POST", { suspicious_background: background })
                }
              >
                Start session
              </button>
            )}
            {status.state === "running" && (
              <button disabled={busy} onClick={() => control("/api/session/pause", "Session paused.")}>
                Pause
              </button>
            )}
            {status.state === "paused" && (
              <button className="primary" disabled={busy} onClick={() => control("/api/session/resume", "Session resumed.")}>
                Resume
              </button>
            )}
            <button
              disabled={busy || status.state === "idle"}
              onClick={() => control("/api/session/reset", "Session reset. Its data was deleted.")}
            >
              Reset
            </button>
          </div>
          <p className="note">
            Thirty simulated clients send real requests to a service on this machine. A session stops by itself after{" "}
            {clock(status.max_seconds)}.{status.demo && " This is a shared demonstration: other visitors see and control the same session."}
          </p>
        </Section>

        <Section title="Telemetry faults" note="Faults act on log events after the service and before the detector. The detector is not told about them.">
          <fieldset disabled={!active || busy}>
            <legend className="sr-only">Telemetry faults</legend>
            {SHARES.map(({ key: name, label, help }) => (
              <label className="slider" key={name}>
                <span>
                  {label} <small>{help}</small>
                </span>
                <input
                  type="range"
                  min={0}
                  max={90}
                  step={5}
                  value={Math.round((draft[name] as number) * 100)}
                  onChange={(e) => setDraft({ ...draft, [name]: Number(e.target.value) / 100 })}
                />
                <output>{Math.round((draft[name] as number) * 100)}%</output>
              </label>
            ))}
            <label className="check">
              <input
                type="checkbox"
                checked={draft.auth_outage}
                onChange={(e) => setDraft({ ...draft, auth_outage: e.target.checked })}
              />
              Auth log outage
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={draft.gateway_outage}
                onChange={(e) => setDraft({ ...draft, gateway_outage: e.target.checked })}
              />
              Gateway log outage
            </label>
            <div className="actions">
              <button
                className="primary"
                disabled={same(draft, applied)}
                onClick={() => control("/api/faults", "Faults applied.", "PUT", draft)}
              >
                Apply faults
              </button>
              <button
                disabled={same(applied, HEALTHY)}
                onClick={() => control("/api/faults", "Telemetry restored.", "DELETE")}
              >
                Restore telemetry
              </button>
            </div>
          </fieldset>
        </Section>

        <Section title="Suspicious activity" note="Runs for 40 seconds from one simulated client, against the local service only.">
          <fieldset disabled={status.state !== "running" || busy}>
            <legend className="sr-only">Suspicious activity</legend>
            <label>
              Activity
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                {Object.entries(ACTIVITIES).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <div className="actions">
              <button
                onClick={() =>
                  run(async () => {
                    const r = await request<{ client_id: string }>("/api/activity", "POST", { kind, seconds: 40 });
                    return `${ACTIVITIES[kind]} started from ${r.client_id}.`;
                  })
                }
              >
                Run activity
              </button>
            </div>
          </fieldset>
        </Section>
      </div>

      <p className={`notice ${notice?.kind ?? ""}`} role="status">
        {notice?.text ?? (active ? "" : "Start a session to use the fault and activity controls.")}
      </p>

      {windows.data && windows.data.length > 0 && (
        <>
          <Section title="Effect on the detector">
            <EvidenceStrip windows={windows.data} />
          </Section>
          <div className="split">
            <Section title="Alerts by detector" note="Clients above each model's own threshold, per window.">
              <LineChart
                label="Alerts per window by detector"
                formatX={clock}
                formatY={(y) => y.toFixed(0)}
                series={[
                  ["random_forest", "Random Forest", "s1"],
                  ["isolation_forest", "Isolation Forest", "s2"],
                  ["statistical_baseline", "Statistical baseline", "s3"],
                ].map(([id, name, className]) => ({
                  name,
                  className,
                  points: windows.data!.map((w) => ({ x: w.start, y: w.detector_alerts[id] })),
                }))}
              />
            </Section>
            <Section title="Verdicts withheld by approach" note="Clients per window given no verdict.">
              <LineChart
                label="Withheld verdicts per window by approach"
                formatX={clock}
                formatY={(y) => y.toFixed(0)}
                series={(
                  [
                    ["phase1_aware", "Phase 1", "s2"],
                    ["confidence", "Confidence", "s3"],
                    ["hybrid", "Hybrid", "s1"],
                  ] as const
                ).map(([id, name, className]) => ({
                  name,
                  className,
                  points: windows.data!.map((w) => ({ x: w.start, y: w.verdicts[id].INSUFFICIENT_EVIDENCE })),
                }))}
              />
            </Section>
          </div>
          <Section title="Before, during and after your faults">
            <LivePerformance rows={performance.data} />
          </Section>
        </>
      )}
    </>
  );
}
