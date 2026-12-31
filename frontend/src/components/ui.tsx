import type { ReactNode } from "react";
import type { SourceState, Verdict } from "../api";
import { VERDICTS } from "../format";

export function Section({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="section">
      <h2>{title}</h2>
      {note && <p className="note">{note}</p>}
      {children}
    </section>
  );
}

export function Message({ kind, children }: { kind: "empty" | "error" | "loading"; children: ReactNode }) {
  return (
    <p className={`message ${kind}`} role={kind === "error" ? "alert" : "status"}>
      {children}
    </p>
  );
}

export function VerdictTag({ verdict }: { verdict: Verdict | null | undefined }) {
  if (!verdict) return <span className="muted">Not decided yet</span>;
  return <span className={`tag ${verdict.toLowerCase()}`}>{VERDICTS[verdict]}</span>;
}

const STATES: Record<SourceState, string> = { OK: "Healthy", DEGRADED: "Degraded", SILENT: "Silent" };

export function StateTag({ state }: { state: SourceState }) {
  return <span className={`tag state-${state.toLowerCase()}`}>{STATES[state]}</span>;
}

export interface Column<T> {
  head: string;
  cell: (row: T) => ReactNode;
  numeric?: boolean;
}

export function Table<T>({
  label,
  columns,
  rows,
  rowKey,
  tall,
}: {
  label: string;
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string | number;
  /** Long lists scroll inside their own area and keep their header in view. */
  tall?: boolean;
}) {
  return (
    <div className={tall ? "table-scroll tall-table" : "table-scroll"} tabIndex={0} role="region" aria-label={label}>
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.head} scope="col" className={c.numeric ? "numeric" : undefined}>
                {c.head}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={rowKey(row, i)}>
              {columns.map((c) => (
                <td key={c.head} className={c.numeric ? "numeric" : undefined}>
                  {c.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
