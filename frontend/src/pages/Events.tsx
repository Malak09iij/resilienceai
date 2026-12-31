import { useEffect, useState } from "react";
import type { EventRow } from "../api";
import { Message, Table, VerdictTag } from "../components/ui";
import { clock, num, REASONS, VERDICTS } from "../format";
import { useData, useLive, useWindowKey } from "../live";
import { NotStarted } from "./Overview";

export function Events(_: { args: string[] }) {
  const { status } = useLive();
  const windowKey = useWindowKey();
  const [text, setText] = useState("");
  const [search, setSearch] = useState("");
  const [source, setSource] = useState("");
  const [verdict, setVerdict] = useState("");
  const [frozen, setFrozen] = useState<string | null>(null);
  const [before, setBefore] = useState<number | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setSearch(text.trim());
      setBefore(null);
    }, 250);
    return () => clearTimeout(timer);
  }, [text]);

  const query = new URLSearchParams({ limit: "100" });
  if (search) query.set("search", search);
  if (source) query.set("source", source);
  if (verdict === "decided") query.set("decided", "true");
  else if (verdict) query.set("verdict", verdict);
  if (before) query.set("before_row", String(before));
  // Refresh about every two seconds while live; older pages and a held list stay still.
  const beat = `${windowKey}-${Math.floor((status?.elapsed ?? 0) / 2)}`;
  const { data, error } = useData<EventRow[]>(`/api/events?${query}`, frozen ?? (before ? "older" : beat));

  if (error) return <Message kind="error">{error}</Message>;
  if (!status?.totals?.received) return <NotStarted />;
  const filtered = Boolean(search || source || verdict);

  return (
    <>
      <p className="note">
        {num(status.totals.received)} events received, {num(status.totals.duplicates)} duplicates removed,{" "}
        {num(status.totals.rejected)} rejected. Your fault settings removed {num(status.totals.dropped_by_fault)} more
        before the detector could see them.
      </p>
      <form className="filters" onSubmit={(e) => e.preventDefault()}>
        <label>
          Search
          <input
            type="search"
            value={text}
            maxLength={60}
            placeholder="Client, path, username or status"
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <label>
          Source
          <select value={source} onChange={(e) => (setSource(e.target.value), setBefore(null))}>
            <option value="">Both logs</option>
            <option value="gateway">Gateway log</option>
            <option value="auth">Auth log</option>
          </select>
        </label>
        <label>
          Client verdict
          <select value={verdict} onChange={(e) => (setVerdict(e.target.value), setBefore(null))}>
            <option value="">Any, including undecided</option>
            <option value="decided">Any verdict</option>
            {Object.entries(VERDICTS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button type="button" aria-pressed={frozen !== null} onClick={() => setFrozen(frozen ? null : beat)}>
          {frozen ? "Continue updating" : "Hold list"}
        </button>
      </form>
      {data === null ? (
        <Message kind="loading">Loading events.</Message>
      ) : data.length === 0 ? (
        <Message kind="empty">
          {filtered ? "No events match these filters." : "No events have arrived yet."}
        </Message>
      ) : (
        <>
          <Table
            label="Event stream"
            tall
            rowKey={(e) => e.row}
            rows={data}
            columns={[
              { head: "Time", numeric: true, cell: (e) => clock(e.event_time) },
              { head: "Source", cell: (e) => e.source },
              {
                head: "Client",
                cell: (e) =>
                  e.verdict ? <a href={`#/investigation/${e.client_id}/${e.window}`}>{e.client_id}</a> : e.client_id,
              },
              { head: "Event", cell: (e) => describe(e) },
              {
                head: "Delay",
                numeric: true,
                cell: (e) =>
                  e.event_time !== null && e.arrival_time !== null
                    ? `${(e.arrival_time - e.event_time).toFixed(1)} s`
                    : "–",
              },
              { head: "Score", numeric: true, cell: (e) => num(e.score, 2) },
              {
                head: "Verdict on client",
                cell: (e) => (e.handling === "accepted" ? <VerdictTag verdict={e.verdict} /> : e.handling),
              },
              { head: "Reason", cell: (e) => (e.reason ? REASONS[e.reason] : "") },
            ]}
          />
          <div className="actions">
            {before !== null && <button onClick={() => setBefore(null)}>Newest events</button>}
            {data.length === 100 && <button onClick={() => setBefore(data[data.length - 1].row)}>Older events</button>}
          </div>
        </>
      )}
      <p className="note">The score and verdict describe the client's whole 10-second window, not a single event.</p>
    </>
  );
}

export function describe(e: EventRow) {
  const gap = <em className="gap">missing</em>;
  return e.source === "auth" ? (
    <>
      Login {e.outcome ?? gap} for {e.username ?? gap}
    </>
  ) : (
    <>
      {e.status ?? gap} {e.path ?? gap}
    </>
  );
}
