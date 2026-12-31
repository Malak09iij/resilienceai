export type Verdict = "NORMAL" | "SUSPICIOUS" | "INSUFFICIENT_EVIDENCE";
export type Policy = "conventional" | "phase1_aware" | "confidence" | "hybrid";
export type SourceState = "OK" | "DEGRADED" | "SILENT";
export type Source = "gateway" | "auth";

export interface Faults {
  missing_records: number;
  missing_fields: number;
  delayed_events: number;
  duplicates: number;
  auth_outage: boolean;
  gateway_outage: boolean;
}

export interface WindowInfo {
  window: number;
  start: number;
  end: number;
  states: Record<Source, SourceState>;
  readings: Record<Source, Record<string, number>>;
  event_counts: Record<string, number>;
  processing_ms: number;
  delay_ms?: number;
  fault_active: boolean;
  clients: number;
  clients_scored: number;
  verdicts: Record<Policy, Record<Verdict, number>>;
  grouped: number;
  detector_alerts: Record<string, number>;
}

export interface Status {
  state: "idle" | "running" | "paused" | "finished" | "failed" | "unavailable";
  error: string | null;
  demo: boolean;
  elapsed: number;
  max_seconds: number;
  window_seconds: number;
  events_per_second: number;
  totals: { received: number; duplicates: number; rejected: number; dropped_by_fault: number };
  faults: Faults & { active: boolean };
  last_window: WindowInfo | null;
  open_incidents: number;
}

export interface Decision {
  client_id: string;
  window: number;
  observed: number;
  verdict_conventional: Verdict;
  verdict_phase1_aware: Verdict;
  verdict_confidence: Verdict;
  verdict_hybrid: Verdict;
  reason: string;
  grouped: number;
  model: string;
  margin: number | null;
  completeness: number;
  score_hybrid: number | null;
  score_random_forest: number | null;
  score_isolation_forest: number | null;
  score_statistical_baseline: number | null;
}

export interface EventRow {
  row: number;
  event_id: string;
  source: string;
  event_time: number | null;
  arrival_time: number | null;
  client_id: string | null;
  path: string | null;
  status: number | null;
  bytes_out: number | null;
  username: string | null;
  outcome: string | null;
  window: number | null;
  handling: string;
  verdict?: Verdict | null;
  score?: number | null;
  reason?: string | null;
  model?: string | null;
}

export interface DecisionDetail {
  decision: Decision & { features: Record<string, number | null> };
  reason_text: string;
  factors: { feature: string; label: string; value: number; effect: number }[];
  window: WindowInfo | null;
  events: EventRow[];
  lab_truth: { active: boolean; attack: string | null };
}

export interface Incident {
  id: number;
  source: Source;
  state: SourceState;
  first_problem_at: number;
  opened_at: number;
  closed_at: number | null;
  symptoms: Record<string, number>;
  withheld: number;
  clients: string[];
}

export type Row = Record<string, number | string | boolean | null>;
export type Results = Record<
  "summary" | "matched_summary" | "attacks_summary" | "incidents_summary" | "selection",
  Row[]
>;

export async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("The backend is not reachable. Check that the server is running.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(typeof detail === "string" ? detail : `Request refused (${response.status}).`);
  }
  return data as T;
}
