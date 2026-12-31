import { useState } from "react";
import type { Policy, Results, Row } from "../api";
import { LineChart } from "../components/LineChart";
import { Message, Section, Table, type Column } from "../components/ui";
import { num, pct, POLICIES } from "../format";
import { useData, useWindowKey } from "../live";

export const SCENARIOS: Record<string, string> = {
  clean: "No fault",
  missing_fields: "Missing fields",
  delayed_events: "Delayed events",
  missing_records: "Missing records",
  duplicates: "Duplicated events",
  auth_outage: "Auth log outage",
  gateway_outage: "Gateway log outage",
  fields_and_delay: "Missing fields and delays",
  auth_outage_and_loss: "Auth outage and missing records",
};
const STRATEGIES: Record<string, string> = {
  conventional: "Conventional (no abstention)",
  random: "Random abstention",
  phase1_health: "Phase 1 health ranking",
  confidence: "Confidence-based",
  hybrid: "Hybrid",
  "hybrid_models+confidence": "Hybrid models, confidence rule",
};
const LINES = [
  ["conventional", "s4"],
  ["phase1_aware", "s2"],
  ["confidence", "s3"],
  ["hybrid", "s1"],
] as const;

const metricColumns: Column<Row>[] = [
  { head: "Recall", numeric: true, cell: (r) => pct(r.recall) },
  { head: "Silent misses", numeric: true, cell: (r) => pct(r.silent_miss_rate) },
  { head: "Precision", numeric: true, cell: (r) => pct(r.precision) },
  { head: "F1", numeric: true, cell: (r) => pct(r.f1) },
  { head: "False positives", numeric: true, cell: (r) => pct(r.false_positive_rate) },
  { head: "Abstention", numeric: true, cell: (r) => pct(r.abstention_rate) },
  { head: "Coverage", numeric: true, cell: (r) => pct(r.coverage) },
  { head: "Legitimate withheld", numeric: true, cell: (r) => pct(r.benign_withheld_rate) },
  { head: "Reviews per hour", numeric: true, cell: (r) => num(r.reviews_per_hour) },
];

export function Comparison(_: { args: string[] }) {
  const [view, setView] = useState<"recorded" | "live">("recorded");
  return (
    <>
      <div className="tabs" role="group" aria-label="Choose results">
        <button aria-pressed={view === "recorded"} onClick={() => setView("recorded")}>
          Recorded experiments
        </button>
        <button aria-pressed={view === "live"} onClick={() => setView("live")}>
          This session
        </button>
      </div>
      {view === "recorded" ? <Recorded /> : <ThisSession />}
      <p className="note">
        Recall counts a withheld attack as undetected. A silent miss is an attack nobody was warned about. All figures
        use laboratory ground truth, which the detector never receives.
      </p>
    </>
  );
}

function ThisSession() {
  const { data, error } = useData<Row[]>("/api/performance", useWindowKey());
  if (error) return <Message kind="error">{error}</Message>;
  return (
    <Section
      title="This session, by phase"
      note="A short session holds few attacks, so these figures move a lot. Use the recorded experiments for conclusions."
    >
      <LivePerformance rows={data} />
    </Section>
  );
}

export function LivePerformance({ rows }: { rows: Row[] | null }) {
  if (!rows) return <Message kind="loading">Loading results.</Message>;
  if (!rows.length) return <Message kind="empty">Results appear once the first window has been decided.</Message>;
  const phases: Record<string, string> = { before: "Before fault", during: "During fault", after: "After fault" };
  return (
    <Table
      label="Live performance by phase"
      rows={rows}
      rowKey={(r) => `${r.phase}-${r.policy}`}
      columns={[
        { head: "Phase", cell: (r) => phases[String(r.phase)] },
        { head: "Approach", cell: (r) => POLICIES[r.policy as Policy] },
        { head: "Windows", numeric: true, cell: (r) => num(r.windows) },
        { head: "Attack units", numeric: true, cell: (r) => num(r.attacks) },
        ...metricColumns,
      ]}
    />
  );
}

function Recorded() {
  const { data, error } = useData<Results>("/api/results", "once");
  const [scenario, setScenario] = useState("missing_fields");
  const [phase, setPhase] = useState("during");
  const [chosen, setIntensity] = useState<number | null>(null);
  if (error) return <Message kind="error">{error}</Message>;
  if (!data) return <Message kind="loading">Loading recorded results.</Message>;

  const inScenario = data.summary.filter((r) => r.scenario === scenario);
  const intensities = [...new Set(inScenario.map((r) => Number(r.intensity)))].sort((a, b) => a - b);
  const intensity = chosen !== null && intensities.includes(chosen) ? chosen : intensities[Math.floor(intensities.length / 2)];
  const rows = inScenario.filter((r) => r.phase === phase && r.intensity === intensity);
  const matched = data.matched_summary.filter((r) => r.scenario === scenario && r.intensity === intensity);

  const line = (metric: string) =>
    LINES.map(([policy, className]) => ({
      name: POLICIES[policy],
      className,
      points: data.summary
        .filter((r) => r.policy === policy && r.phase === "during" && [scenario, "clean"].includes(String(r.scenario)))
        .map((r) => ({ x: Number(r.intensity), y: Number(r[metric]) }))
        .sort((a, b) => a.x - b.x),
    }));

  return (
    <>
      <div className="filters">
        <label>
          Fault
          <select value={scenario} onChange={(e) => setScenario(e.target.value)}>
            {Object.entries(SCENARIOS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Intensity
          <select value={intensity} onChange={(e) => setIntensity(Number(e.target.value))}>
            {intensities.map((i) => (
              <option key={i} value={i}>
                {pct(i, 0)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Phase
          <select value={phase} onChange={(e) => setPhase(e.target.value)}>
            <option value="before">Before the fault</option>
            <option value="during">During the fault</option>
            <option value="after">After the fault</option>
            <option value="whole">Whole session</option>
          </select>
        </label>
      </div>

      <Section title="Each approach at its own settings" note="Mean of five held-out sessions recorded after Phase 1 was finished.">
        <Table
          label="Results by approach"
          rows={rows}
          rowKey={(r) => String(r.policy)}
          columns={[
            { head: "Approach", cell: (r) => POLICIES[r.policy as Policy] },
            ...metricColumns,
            { head: "Grouped per hour", numeric: true, cell: (r) => num(r.grouped_per_hour) },
          ]}
        />
      </Section>

      {scenario !== "clean" && (
        <div className="split">
          <Section title="Attacks detected as the fault grows">
            <LineChart label="Recall by fault intensity" series={line("recall")} max={1} formatX={(x) => pct(x, 0)} formatY={(y) => pct(y, 0)} xTitle="Intensity" />
          </Section>
          <Section title="Legitimate activity withheld">
            <LineChart
              label="Legitimate activity withheld by fault intensity"
              series={line("benign_withheld_rate")}
              max={1}
              formatX={(x) => pct(x, 0)}
              formatY={(y) => pct(y, 0)}
              xTitle="Intensity"
            />
          </Section>
        </div>
      )}

      <Section
        title="The same number of verdicts withheld by everyone"
        note="During the fault. The first four use the Phase 1 model's alerts; the last two use the hybrid's alerts. Comparing the last two shows what the hybrid withholding rule adds beyond its models."
      >
        <Table
          label="Matched comparison"
          rows={matched}
          rowKey={(r) => String(r.strategy)}
          columns={[
            { head: "Strategy", cell: (r) => STRATEGIES[String(r.strategy)] ?? String(r.strategy) },
            { head: "Abstention", numeric: true, cell: (r) => pct(r.abstention_rate) },
            { head: "Recall", numeric: true, cell: (r) => pct(r.recall) },
            {
              head: "Silent misses",
              numeric: true,
              cell: (r) => `${pct(r.silent_miss_rate)} ± ${num(Number(r.silent_miss_rate_sd) * 100, 1)}`,
            },
            { head: "Legitimate withheld", numeric: true, cell: (r) => pct(r.benign_withheld_rate) },
            { head: "False positives", numeric: true, cell: (r) => pct(r.false_positive_rate) },
          ]}
        />
      </Section>
    </>
  );
}
