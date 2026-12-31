import type { Results, Row } from "../api";
import { Message, Section, Table } from "../components/ui";
import { num, pct } from "../format";
import { useData } from "../live";

export function Research(_: { args: string[] }) {
  const { data, error } = useData<Results>("/api/results", "once");
  return (
    <>
      <Section title="Research question">
        <div className="prose">
          <p>
            Security detectors score whatever reaches them. When logs are lost, a detector can keep reporting "normal"
            because the evidence never arrived. This project asks whether a detector that also measures the state of its
            own telemetry gives more reliable answers.
          </p>
          <p>
            Phase 1 found that withholding every "normal" verdict in a bad window removes silent misses but withholds
            nearly all legitimate activity, and never detects an extra attack. Phase 2 tests a more selective design.
          </p>
        </div>
      </Section>

      <Section title="What Phase 2 found" note="Means of five held-out sessions, during the fault. These figures are read from the results files.">
        {error && <Message kind="error">{error}</Message>}
        {!data && !error && <Message kind="loading">Loading recorded results.</Message>}
        {data && <Findings data={data} />}
      </Section>

      <Section title="How the hybrid approach decides">
        <ol className="prose">
          <li>Measure each log: missing values, late arrivals, duplicates, volume and silence.</li>
          <li>Score each client with the Random Forest. If one log is silent, also use a model trained on the other log alone.</li>
          <li>Raise an alert when either score passes its threshold.</li>
          <li>Withhold the verdict for individual review when the score is close to the threshold.</li>
          <li>
            Withhold and group under a source incident when the client's evidence should be in a silent log, when a
            needed field is missing from all of its events, or when a steadily active client has disappeared.
          </li>
          <li>Otherwise report normal. A missing score is never reported as normal.</li>
        </ol>
      </Section>

      <Section title="Experimental setup">
        <div className="prose">
          <p>
            Thirty scripted clients send real HTTP requests to a small service on this machine. The service writes a
            gateway log and an auth log. A verdict covers one client in one 10-second window.
          </p>
          <p>
            Models learn from one recording. Thresholds come from validation recordings. Final figures use five
            recordings made after Phase 1 was finished, which were not used for any design choice. The recordings are
            replayed through the same engine that serves this page; labels are joined afterwards.
          </p>
        </div>
      </Section>

      <Section title="Limitations">
        <ul className="prose">
          <li>All traffic is simulated by one generator. The figures do not describe production networks.</li>
          <li>Five test sessions show direction and spread, not statistical proof.</li>
          <li>Partial faults, such as missing fields, still lower detection. Phase 2 did not solve this.</li>
          <li>When the gateway log is silent, only login attacks can be seen, and nearly all verdicts are withheld.</li>
          <li>Someone could damage a log on purpose to hide. An incident should be investigated, not only repaired.</li>
          <li>This is a research demonstration. It is not production-ready.</li>
        </ul>
      </Section>

      <Section title="Reproduce the results">
        <div className="prose">
          <pre>
            {`resilienceai verify-data
resilienceai train
resilienceai train-phase2
resilienceai experiment-phase2`}
          </pre>
          <p>
            The commands run from the project folder and take about 15 to 20 minutes on a two-core machine. Every setting
            and seed is in the two files in the config folder.
          </p>
          <p>Developed by Malak Jadallah with AI assistance (Claude).</p>
        </div>
      </Section>
    </>
  );
}

const CASES: [string, number, string][] = [
  ["auth_outage", 1, "Auth log fully silent"],
  ["gateway_outage", 1, "Gateway log fully silent"],
  ["missing_fields", 0.5, "Half of all values missing"],
  ["delayed_events", 0.5, "Half of all events delayed"],
  ["auth_outage_and_loss", 0.5, "Auth log silent, half of other records lost"],
];

function Findings({ data }: { data: Results }) {
  const own = (scenario: string, intensity: number, policy: string): Row =>
    data.summary.find(
      (r) => r.scenario === scenario && r.intensity === intensity && r.policy === policy && r.phase === "during",
    ) ?? {};
  const matched = (scenario: string, intensity: number, strategy: string): Row =>
    data.matched_summary.find(
      (r) => r.scenario === scenario && r.intensity === intensity && r.strategy === strategy,
    ) ?? {};
  return (
    <>
      <Table
        label="Main findings"
        rows={CASES}
        rowKey={([s]) => s}
        columns={[
          { head: "Fault", cell: ([, , label]) => label },
          { head: "Attacks detected, conventional", numeric: true, cell: ([s, i]) => pct(own(s, i, "conventional").recall) },
          { head: "Attacks detected, hybrid", numeric: true, cell: ([s, i]) => pct(own(s, i, "hybrid").recall) },
          { head: "Legitimate withheld, Phase 1", numeric: true, cell: ([s, i]) => pct(own(s, i, "phase1_aware").benign_withheld_rate) },
          { head: "Legitimate withheld, hybrid", numeric: true, cell: ([s, i]) => pct(own(s, i, "hybrid").benign_withheld_rate) },
          { head: "Silent misses at equal withholding, confidence", numeric: true, cell: ([s, i]) => pct(matched(s, i, "confidence").silent_miss_rate) },
          { head: "Silent misses at equal withholding, hybrid", numeric: true, cell: ([s, i]) => pct(matched(s, i, "hybrid").silent_miss_rate) },
        ]}
      />
      <ul className="prose findings">
        <li>
          <b>Backup models raise detection when a log goes silent.</b> With the auth log down, detected attacks rise from{" "}
          {pct(own("auth_outage", 1, "conventional").recall)} to {pct(own("auth_outage", 1, "hybrid").recall)}.
        </li>
        <li>
          <b>They do not help with partial damage.</b> With half of all values missing, both approaches detect{" "}
          {pct(own("missing_fields", 0.5, "hybrid").recall)}.
        </li>
        <li>
          <b>Far less legitimate activity is withheld than in Phase 1,</b> except when the gateway log is silent and there
          is little left to judge.
        </li>
        <li>
          <b>A plain confidence rule is still the better way to choose what to withhold under partial faults.</b> The
          health-based rules mostly withhold legitimate clients; most attacks they are meant to protect already have a
          score near the threshold.
        </li>
        <li>
          <b>Fault reporting is quick.</b> A full outage opens an incident {num(own("auth_outage", 1, "hybrid").incident_opened_after_s)}{" "}
          seconds after it starts, which is the first decision after the fault.
        </li>
      </ul>
    </>
  );
}
