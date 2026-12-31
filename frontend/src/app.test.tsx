import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import type { Status, WindowInfo } from "./api";
import { clock, num, pct } from "./format";
import { LiveProvider } from "./live";

// Replies used only by these tests. The application itself contains no sample data.
const faults = { missing_records: 0, missing_fields: 0, delayed_events: 0, duplicates: 0, auth_outage: false, gateway_outage: false };
const readings = { missing_field_rate: 0, late_rate: 0, duplicate_rate: 0, volume_drop: 0, silence_seconds: 1.2 };
const verdicts = { NORMAL: 26, SUSPICIOUS: 1, INSUFFICIENT_EVIDENCE: 3 };
const windowInfo: WindowInfo = {
  window: 3, start: 30, end: 40, states: { gateway: "SILENT", auth: "OK" }, readings: { gateway: readings, auth: readings },
  event_counts: { gateway: 0, auth: 31 }, processing_ms: 42, fault_active: true, clients: 30, clients_scored: 28,
  verdicts: { conventional: verdicts, phase1_aware: verdicts, confidence: verdicts, hybrid: verdicts }, grouped: 2,
  detector_alerts: { random_forest: 1, isolation_forest: 2, statistical_baseline: 0 },
};
const status = (over: Partial<Status> = {}): Status => ({
  state: "running", error: null, demo: false, elapsed: 65, max_seconds: 1800, window_seconds: 10, events_per_second: 27.3,
  totals: { received: 900, duplicates: 2, rejected: 0, dropped_by_fault: 5 }, faults: { ...faults, active: false },
  last_window: windowInfo, open_incidents: 1, ...over,
});

class FakeStream {
  static last: FakeStream;
  onerror: (() => void) | null = null;
  private handler: ((e: MessageEvent) => void) | null = null;
  constructor() { FakeStream.last = this; }
  addEventListener(_: string, handler: (e: MessageEvent) => void) { this.handler = handler; }
  close() {}
  send(value: Status) { act(() => this.handler?.(new MessageEvent("status", { data: JSON.stringify(value) }))); }
  fail() { act(() => this.onerror?.()); }
}

let replies: Record<string, unknown>;
let calls: { path: string; method: string; body: unknown }[];
beforeEach(() => {
  replies = {};
  calls = [];
  window.location.hash = "";
  vi.stubGlobal("EventSource", FakeStream);
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
    calls.push({ path, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const key = Object.keys(replies).find((k) => path.startsWith(k));
    const value = key ? replies[key] : [];
    if (value instanceof Error) return new Response(JSON.stringify({ detail: value.message }), { status: 409 });
    return new Response(JSON.stringify(value));
  });
});
afterEach(cleanup);

function open(hash: string, first: Status | null = status()) {
  window.location.hash = hash;
  render(<LiveProvider><App /></LiveProvider>);
  if (first) FakeStream.last.send(first);
}

test("formatting never invents a number for missing data", () => {
  expect([pct(null), num(undefined), clock(null), pct(NaN)]).toEqual(["–", "–", "–", "–"]);
  expect([pct(0.123), num(1234), clock(65)]).toEqual(["12.3%", "1,234", "01:05"]);
});

test("status bar shows stream values and admits when the connection is lost", () => {
  open("#/overview");
  const bar = screen.getByRole("banner", { name: "Session status" });
  expect(within(bar).getByText("Connected")).toBeTruthy();
  expect(within(bar).getByText("27.3")).toBeTruthy();
  FakeStream.last.fail();
  expect(within(bar).getByText("Connection lost, retrying")).toBeTruthy();
  expect(within(bar).getByRole("alert").textContent).toContain("last ones received");
});

test("overview explains an empty laboratory instead of showing zeros", async () => {
  open("#/overview", status({ state: "idle", last_window: null }));
  expect(await screen.findByText(/No laboratory data yet/)).toBeTruthy();
});

test("overview shows the source states the backend reported", async () => {
  replies["/api/windows"] = [windowInfo];
  open("#/overview");
  const table = await screen.findByRole("region", { name: "Source availability" });
  expect(within(table).getByText("Silent")).toBeTruthy();
  expect(within(table).getByText("Healthy")).toBeTruthy();
});

test("applying faults sends exactly the chosen settings", async () => {
  replies["/api/faults"] = status({ faults: { ...faults, auth_outage: true, active: true } });
  open("#/lab");
  const apply = screen.getByRole("button", { name: "Apply faults" }) as HTMLButtonElement;
  expect(apply.disabled).toBe(true);
  await userEvent.click(screen.getByRole("checkbox", { name: "Auth log outage" }));
  await userEvent.click(apply);
  const sent = calls.find((c) => c.method === "PUT");
  expect(sent).toEqual({ path: "/api/faults", method: "PUT", body: { ...faults, auth_outage: true } });
  expect(await screen.findByText("Faults applied.")).toBeTruthy();
});

test("a refused request shows the reason given by the backend", async () => {
  replies["/api/activity"] = new Error("Every simulated attacker is busy.");
  open("#/lab");
  await userEvent.click(screen.getByRole("button", { name: "Run activity" }));
  expect(await screen.findByText("Every simulated attacker is busy.")).toBeTruthy();
});

test("fault controls are disabled without a session", () => {
  open("#/lab", status({ state: "idle", last_window: null }));
  expect((screen.getByRole("checkbox", { name: "Auth log outage" }) as HTMLInputElement).matches(":disabled")).toBe(true);
  expect(screen.getByRole("button", { name: "Start session" })).toBeTruthy();
});

test("event filters reach the backend query", async () => {
  open("#/events");
  await userEvent.type(await screen.findByRole("searchbox"), "user007");
  await userEvent.selectOptions(screen.getByLabelText("Source"), "auth");
  await waitFor(() => expect(calls.some((c) => c.path.includes("search=user007") && c.path.includes("source=auth"))).toBe(true));
  expect(await screen.findByText("No events match these filters.")).toBeTruthy();
});

test("investigation hides laboratory truth until asked", async () => {
  replies["/api/decisions/s1-c01/3"] = {
    decision: {
      client_id: "s1-c01", window: 3, verdict_hybrid: "INSUFFICIENT_EVIDENCE", verdict_conventional: "NORMAL",
      verdict_phase1_aware: "INSUFFICIENT_EVIDENCE", verdict_confidence: "NORMAL", reason: "client_absent", model: "full",
      margin: null, completeness: 0, score_hybrid: null, score_random_forest: null, score_isolation_forest: null,
      score_statistical_baseline: null, features: {},
    },
    reason_text: "A steadily active client left no telemetry", factors: [], window: windowInfo, events: [],
    lab_truth: { active: true, attack: "brute_force" },
  };
  open("#/investigation/s1-c01/3");
  expect(await screen.findByText(/no usable events arrived/)).toBeTruthy();
  expect(screen.queryByText(/Brute-force login/)).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Reveal what really happened" }));
  expect(screen.getByText(/Brute-force login/)).toBeTruthy();
});
