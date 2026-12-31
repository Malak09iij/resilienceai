import { useState } from "react";
import type { Decision, DecisionDetail } from "../api";
import { Message, Section, StateTag, Table, VerdictTag } from "../components/ui";
import { ACTIVITIES, clock, MODELS, num, pct, POLICIES, reading, READINGS } from "../format";
import { useData, useWindowKey } from "../live";
import { describe } from "./Events";
import { DecisionTable, NotStarted } from "./Overview";

export function Investigation({ args }: { args: string[] }) {
  const [client, window] = args;
  return client && window ? <Detail client={client} window={window} /> : <Queue />;
}

function Queue() {
  const key = useWindowKey();
  const [show, setShow] = useState("reviewable=true");
  const { data, error } = useData<Decision[]>(`/api/decisions?${show}&limit=150`, key);
  if (error) return <Message kind="error">{error}</Message>;
  if (!data) return <Message kind="loading">Loading decisions.</Message>;
  return (
    <>
      <div className="filters">
        <label>
          Show
          <select value={show} onChange={(e) => setShow(e.target.value)}>
            <option value="reviewable=true">Needs a person</option>
            <option value="verdict=SUSPICIOUS">Suspicious only</option>
            <option value="verdict=INSUFFICIENT_EVIDENCE">All insufficient evidence</option>
          </select>
        </label>
      </div>
      <p className="note">
        "Needs a person" leaves out verdicts grouped under a source incident, because fixing the source is the task there.
      </p>
      {data.length ? <DecisionTable rows={data} /> : key.startsWith("idle") ? <NotStarted /> : <Message kind="empty">Nothing to investigate.</Message>}
    </>
  );
}

function Detail({ client, window }: { client: string; window: string }) {
  const [reveal, setReveal] = useState(false);
  const { data, error } = useData<DecisionDetail>(
    `/api/decisions/${encodeURIComponent(client)}/${encodeURIComponent(window)}`,
    "once",
  );
  const back = <a href="#/investigation">Back to all decisions</a>;
  if (error)
    return (
      <>
        <Message kind="error">{error}</Message>
        {back}
      </>
    );
  if (!data) return <Message kind="loading">Loading decision.</Message>;
  const d = data.decision;
  const start = d.window * 10;
  const widest = Math.max(0.0001, ...data.factors.map((f) => f.effect));

  return (
    <>
      <p>{back}</p>
      <h2 className="case">
        {d.client_id}, {clock(start)}–{clock(start + 10)} <VerdictTag verdict={d.verdict_hybrid} />
      </h2>
      <p className="lead">{data.reason_text}.</p>

      <div className="split">
        <Section title="What each approach said">
          <Table
            label="Verdict by approach"
            rowKey={(p) => p}
            rows={["conventional", "phase1_aware", "confidence", "hybrid"] as const}
            columns={[
              { head: "Approach", cell: (p) => POLICIES[p] },
              { head: "Verdict", cell: (p) => <VerdictTag verdict={d[`verdict_${p}`]} /> },
            ]}
          />
          <dl>
            <dt>Model used by hybrid</dt>
            <dd>{MODELS[d.model]}</dd>
            <dt>Score, as a share of the alert threshold</dt>
            <dd>{pct(d.margin, 0)}</dd>
            <dt>Values present in this client's events</dt>
            <dd>{pct(d.completeness, 0)}</dd>
            <dt>Random Forest, Isolation Forest, baseline scores</dt>
            <dd>
              {num(d.score_random_forest, 2)}, {num(d.score_isolation_forest, 2)}, {num(d.score_statistical_baseline, 1)}
            </dd>
          </dl>
        </Section>

        <Section
          title="What pushed the score up"
          note="Each value is swapped for a typical benign one; the bar shows how far the score falls. Scores are rankings, not probabilities."
        >
          {data.factors.length ? (
            <ul className="factors">
              {data.factors.map((f) => (
                <li key={f.feature}>
                  <span>
                    {f.label}: <b>{num(f.value, f.value % 1 ? 2 : 0)}</b>
                  </span>
                  <span className="factor-bar">
                    <i style={{ width: `${(f.effect / widest) * 100}%` }} />
                  </span>
                  <span className="numeric">+{f.effect.toFixed(3)}</span>
                </li>
              ))}
            </ul>
          ) : (
            <Message kind="empty">
              {d.score_hybrid === null
                ? "There is no score to explain: no usable events arrived from this client."
                : "No single value raised the score."}
            </Message>
          )}
        </Section>
      </div>

      {data.window && (
        <Section title="Telemetry health in this window">
          <Table
            label="Telemetry health"
            rowKey={(s) => s}
            rows={["gateway", "auth"] as const}
            columns={[
              { head: "Source", cell: (s) => (s === "gateway" ? "Gateway log" : "Auth log") },
              { head: "State", cell: (s) => <StateTag state={data.window!.states[s]} /> },
              ...Object.keys(READINGS).map((r) => ({
                head: READINGS[r],
                numeric: true,
                cell: (s: "gateway" | "auth") => reading(r, data.window!.readings[s][r]),
              })),
            ]}
          />
        </Section>
      )}

      <Section title="Events from this client, one window either side">
        {data.events.length ? (
          <Table
            label="Related events"
            tall
            rowKey={(e) => e.row}
            rows={data.events}
            columns={[
              { head: "Time", numeric: true, cell: (e) => clock(e.event_time) },
              { head: "Source", cell: (e) => e.source },
              { head: "Event", cell: (e) => describe(e) },
              { head: "Handling", cell: (e) => e.handling },
            ]}
          />
        ) : (
          <Message kind="empty">No telemetry from this client reached the detector around this time.</Message>
        )}
      </Section>

      <Section title="Check against the laboratory" note="Ground truth from the simulated clients. The detector never receives it.">
        {reveal ? (
          <p>
            {data.lab_truth.attack
              ? `This client was running: ${ACTIVITIES[data.lab_truth.attack] ?? data.lab_truth.attack}.`
              : data.lab_truth.active
                ? "This client was behaving normally."
                : "This client sent nothing in this window."}
          </p>
        ) : (
          <button onClick={() => setReveal(true)}>Reveal what really happened</button>
        )}
      </Section>
    </>
  );
}
