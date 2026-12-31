import type { Policy, Verdict } from "./api";

export const VERDICTS: Record<Verdict, string> = {
  NORMAL: "Normal",
  SUSPICIOUS: "Suspicious",
  INSUFFICIENT_EVIDENCE: "Insufficient evidence",
};

export const POLICIES: Record<Policy, string> = {
  conventional: "Conventional",
  phase1_aware: "Phase 1 reliability-aware",
  confidence: "Confidence-based",
  hybrid: "Hybrid",
};

export const REASONS: Record<string, string> = {
  alert: "Above alert threshold",
  alert_fallback: "Alert from backup model",
  borderline: "Close to alert threshold",
  blind_field: "Needed field always missing",
  source_silent: "Evidence is in a silent source",
  client_absent: "No telemetry from client",
  normal: "Low score, enough evidence",
};

export const MODELS: Record<string, string> = {
  full: "Both sources",
  auth_only: "Auth log only",
  gateway_only: "Gateway log only",
};

export const ACTIVITIES: Record<string, string> = {
  brute_force: "Brute-force login",
  slow_brute_force: "Slow brute-force login",
  password_spray: "Password spray",
  content_discovery: "Content discovery",
  bulk_scraping: "Bulk scraping",
};

export const READINGS: Record<string, string> = {
  missing_field_rate: "Missing values",
  late_rate: "Late arrivals",
  duplicate_rate: "Duplicates",
  volume_drop: "Volume drop",
  silence_seconds: "Silent for",
};

const isNumber = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);

export const pct = (x: unknown, digits = 1) => (isNumber(x) ? `${(x * 100).toFixed(digits)}%` : "–");
export const num = (x: unknown, digits = 0) =>
  isNumber(x)
    ? x.toLocaleString("en-GB", { minimumFractionDigits: digits, maximumFractionDigits: digits })
    : "–";
export const reading = (name: string, x: number) =>
  name === "silence_seconds" ? `${x.toFixed(1)} s` : pct(x, 0);

/** Laboratory time as minutes and seconds since the session started. */
export function clock(seconds: number | null | undefined): string {
  if (!isNumber(seconds)) return "–";
  const whole = Math.max(0, Math.floor(seconds));
  return `${String(Math.floor(whole / 60)).padStart(2, "0")}:${String(whole % 60).padStart(2, "0")}`;
}
