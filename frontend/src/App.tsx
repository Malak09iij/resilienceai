import { useEffect, useState } from "react";
import { clock, num } from "./format";
import { useLive } from "./live";
import { Comparison } from "./pages/Comparison";
import { Events } from "./pages/Events";
import { Investigation } from "./pages/Investigation";
import { Lab } from "./pages/Lab";
import { Overview } from "./pages/Overview";
import { Research } from "./pages/Research";

const PAGES = {
  overview: { title: "Overview", view: Overview },
  events: { title: "Live event monitor", view: Events },
  lab: { title: "Experiment lab", view: Lab },
  comparison: { title: "Detection comparison", view: Comparison },
  investigation: { title: "Investigation", view: Investigation },
  research: { title: "Research and methodology", view: Research },
} as const;
type PageName = keyof typeof PAGES;

const STATES = {
  idle: "Not started",
  running: "Running",
  paused: "Paused",
  finished: "Time limit reached",
  failed: "Stopped by an error",
  unavailable: "Unavailable",
};

export function useHash(): string[] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  const [parts, setParts] = useState(read);
  useEffect(() => {
    const update = () => setParts(read());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return parts;
}

export function App() {
  const [name, ...args] = useHash();
  const page: PageName = name in PAGES ? (name as PageName) : "overview";
  const View = PAGES[page].view;
  useEffect(() => {
    document.title = `${PAGES[page].title} | ResilienceAI laboratory`;
  }, [page]);
  return (
    <div className="layout">
      <nav aria-label="Pages">
        <p className="brand">ResilienceAI</p>
        <ul>
          {(Object.keys(PAGES) as PageName[]).map((key) => (
            <li key={key}>
              <a href={`#/${key}`} aria-current={key === page ? "page" : undefined}>
                {PAGES[key].title}
              </a>
            </li>
          ))}
        </ul>
        <p className="origin">Simulated clients on an isolated local service. Not production traffic.</p>
      </nav>
      <div className="content">
        <StatusBar />
        <main>
          <h1>{PAGES[page].title}</h1>
          <View args={args} />
        </main>
      </div>
    </div>
  );
}

function StatusBar() {
  const { status, connection } = useLive();
  const link = { connecting: "Connecting", live: "Connected", lost: "Connection lost, retrying" }[connection];
  const last = status?.last_window;
  const stale = connection === "lost";
  return (
    <header className={stale ? "status stale" : "status"} aria-label="Session status">
      <Item label="Backend" value={link} bad={stale} />
      <Item label="Session" value={status ? STATES[status.state] : "–"} bad={status?.state === "failed"} />
      <Item label="Lab time" value={status ? clock(status.elapsed) : "–"} />
      <Item label="Events per second" value={num(status?.events_per_second, 1)} />
      <Item label="Window processing" value={last ? `${num(last.processing_ms)} ms` : "–"} />
      <Item
        label="Open incidents"
        value={num(status?.open_incidents)}
        bad={(status?.open_incidents ?? 0) > 0}
      />
      {(status?.error || stale) && (
        <p className="status-error" role="alert">
          {stale ? "Figures below are the last ones received." : status?.error}
        </p>
      )}
    </header>
  );
}

function Item({ label, value, bad }: { label: string; value: string; bad?: boolean }) {
  return (
    <div className={bad ? "item bad" : "item"}>
      <span>{label}</span>
      <b>{value}</b>
    </div>
  );
}
