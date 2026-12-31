import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { request, type Status } from "./api";

export type Connection = "connecting" | "live" | "lost";

interface Live {
  status: Status | null;
  connection: Connection;
  /** Use a fresher status returned by a control request without waiting for the stream. */
  accept: (status: Status) => void;
}

const LiveContext = createContext<Live>({ status: null, connection: "connecting", accept: () => {} });

export function LiveProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [connection, setConnection] = useState<Connection>("connecting");

  useEffect(() => {
    const stream = new EventSource("/api/stream");
    stream.addEventListener("status", (event) => {
      setStatus(JSON.parse((event as MessageEvent).data));
      setConnection("live");
    });
    // The browser reconnects by itself; until it does, the page must not look live.
    stream.onerror = () => setConnection("lost");
    return () => stream.close();
  }, []);

  const accept = useCallback((next: Status) => setStatus(next), []);
  return <LiveContext.Provider value={{ status, connection, accept }}>{children}</LiveContext.Provider>;
}

export const useLive = () => useContext(LiveContext);

/** Changes once per decided window and on every session change. */
export function useWindowKey(): string {
  const { status } = useLive();
  return `${status?.state ?? "none"}-${status?.last_window?.window ?? "none"}`;
}

/** Load data now and again whenever `key` changes. Old data stays visible while loading. */
export function useData<T>(path: string | null, key: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return;
    let current = true;
    request<T>(path)
      .then((value) => {
        if (!current) return;
        setData(value);
        setError(null);
      })
      .catch((problem: Error) => current && setError(problem.message));
    return () => {
      current = false;
    };
  }, [path, key]);
  return { data, error };
}
