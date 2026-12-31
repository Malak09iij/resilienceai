import type { Decision, Incident, Source, WindowInfo } from "../api";
import { EvidenceStrip } from "../components/EvidenceStrip";
import { LineChart } from "../components/LineChart";
import { Message, Section, StateTag, Table, VerdictTag } from "../components/ui";
import { clock, num, reading, READINGS, REASONS } from "../format";
import { useData, useLive, useWindowKey } from "../live";

export function NotStarted() {
  const { status } = useLive();
  if (!status) return <Message kind="loading">Waiting for the backend.</Message>;
  if (status.state === "unavailable") return <Message kind="error">{status.error}</Message>;
  if (status.state === "running" || status.state === "paused")
    return <Message kind="loading">Session started. The first window is decided after about 12 seconds.</Message>;
  return (
    <Message kind="empty">
      No laboratory data yet. <a href="#/lab">Start a session in the Experiment lab</a>.
    </Message>
  );
}

export function Overview(_: { args: string[] }) {
  const key = useWindowKey();
  const windows = useData<WindowInfo[]>("/api/windows?limit=60", key);
  const decisions = useData<Decision[]>("/api/decisions?reviewable=true&limit=8", key);
  const incidents = useData<Incident[]>("/api/incidents", key);

  if (windows.error) return <Message kind="error">{windows.error}</Message>;
  if (!windows.data?.length) return <NotStarted />;
  const last = windows.data[windows.data.length - 1];

  return (
    <>
      <Section
        title="What the detector could see, and what it said"
        note="One column is one 10-second window. When a log above turns amber or red, check whether the bars below still claim to know."
      >
        <EvidenceStrip windows={windows.data} />
      </Section>

      <Section title="Source availability">
        <Table
          label="Source availability"
          rowKey={(s) => s}
          rows={Object.keys(last.states) as Source[]}
          columns={[
            { head: "Source", cell: (s) => (s === "gateway" ? "Gateway log" : "Auth log") },
            { head: "State", cell: (s) => <StateTag state={last.states[s]} /> },
            { head: "Events", numeric: true, cell: (s) => num(last.event_counts[s]) },
            ...Object.keys(READINGS).map((r) => ({
              head: READINGS[r],
              numeric: true,
              cell: (s: Source) => reading(r, last.readings[s][r]),
            })),
          ]}
        />
      </Section>

      <div className="split">
        <Section title="Events received per window">
          <LineChart
            label="Events received per window by source"
            formatX={clock}
            formatY={(y) => num(y)}
            series={(["gateway", "auth"] as const).map((s) => ({
              name: s === "gateway" ? "Gateway" : "Auth",
              className: s === "gateway" ? "s1" : "s2",
              points: windows.data!.map((w) => ({ x: w.start, y: w.event_counts[s] })),
            }))}
          />
        </Section>
        <Section title="Detector status" note="Clients scoring above each model's alert threshold in the latest window.">
          <Table
            label="Detector status"
            rowKey={(d) => d.name}
            rows={[
              { name: "Random Forest", key: "random_forest" },
              { name: "Isolation Forest", key: "isolation_forest" },
              { name: "Statistical baseline", key: "statistical_baseline" },
            ]}
            columns={[
              { head: "Model", cell: (d) => d.name },
              { head: "Clients scored", numeric: true, cell: () => num(last.clients_scored) },
              { head: "Above threshold", numeric: true, cell: (d) => num(last.detector_alerts[d.key]) },
            ]}
          />
        </Section>
      </div>

      <Section title="Source incidents">
        {incidents.data?.length ? (
          <Table
            label="Source incidents"
            rowKey={(i) => i.id}
            rows={incidents.data.slice(0, 6)}
            columns={[
              { head: "Source", cell: (i) => (i.source === "gateway" ? "Gateway log" : "Auth log") },
              { head: "Worst state", cell: (i) => <StateTag state={i.state} /> },
              { head: "Opened", numeric: true, cell: (i) => clock(i.opened_at) },
              { head: "Closed", numeric: true, cell: (i) => (i.closed_at === null ? "Open" : clock(i.closed_at)) },
              { head: "Verdicts grouped", numeric: true, cell: (i) => num(i.withheld) },
            ]}
          />
        ) : (
          <Message kind="empty">No source has had a problem in this session.</Message>
        )}
      </Section>

      <Section title="Recent decisions that need a person">
        {decisions.data?.length ? (
          <DecisionTable rows={decisions.data} />
        ) : (
          <Message kind="empty">Nothing has been flagged or withheld so far.</Message>
        )}
      </Section>
    </>
  );
}

export function DecisionTable({ rows }: { rows: Decision[] }) {
  return (
    <Table
      label="Decisions"
      rowKey={(d) => `${d.client_id}-${d.window}`}
      rows={rows}
      columns={[
        { head: "Time", numeric: true, cell: (d) => clock(d.window * 10) },
        {
          head: "Client",
          cell: (d) => <a href={`#/investigation/${d.client_id}/${d.window}`}>{d.client_id}</a>,
        },
        { head: "Hybrid verdict", cell: (d) => <VerdictTag verdict={d.verdict_hybrid} /> },
        { head: "Reason", cell: (d) => REASONS[d.reason] ?? d.reason },
        { head: "Score", numeric: true, cell: (d) => num(d.score_hybrid, 2) },
        { head: "Conventional verdict", cell: (d) => <VerdictTag verdict={d.verdict_conventional} /> },
      ]}
    />
  );
}
