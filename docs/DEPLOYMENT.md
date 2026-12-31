# Public demonstration

> **Status: not tested.** Docker was not available where this was developed, so the image has never been built or run. The application's own limits below are covered by tests. This is a research demonstration, not a production service.

## What is reachable

```mermaid
flowchart LR
  V[Visitor] -->|HTTPS| P[Reverse proxy]
  P -->|127.0.0.1:8000| A
  subgraph C[Container: read-only, no privileges]
    A[Web API] --> E[Engine]
    L[Lab service on container loopback, random port] --> E
    S[Simulated clients] --> L
  end
```

The lab service binds to `127.0.0.1` inside the container on a random port. No setting changes that, and the container publishes only the web API.

## Start it

```bash
cp .env.example .env          # set DEMO_HOST to your public name
docker compose up --build -d
```

Then point an HTTPS reverse proxy on the same host at `127.0.0.1:8000`. For example, with Caddy:

```
lab.example.com {
    reverse_proxy 127.0.0.1:8000 {
        flush_interval -1     # do not buffer the live stream
        header_up X-Forwarded-For {remote_host}
    }
}
```

Without Docker, set `RESILIENCEAI_DEMO=1` and `RESILIENCEAI_HOSTS=lab.example.com`, and run `resilienceai serve` behind the same proxy.

## What protects it

| Risk | Protection |
|---|---|
| Attacking other systems | Visitors pick from five fixed activities. No request accepts an address, and the clients can only connect to `127.0.0.1` |
| Running commands | No feature runs commands. Unknown fields in a request are refused |
| Bad input | Every value has a type and a range |
| Overload | Per-visitor request limits, a stream limit, 10-minute sessions, and CPU, memory and process limits |
| Control from another website | Changes from a different origin are refused, and only listed host names are answered |
| Script injection | Content Security Policy allows only the site's own files; search text is always a bound SQL parameter |
| Leaking data | There is none to leak: simulated clients, invented usernames, no secrets. The database is in memory and cleared on reset |

## Remaining weaknesses

- **One shared session.** Visitors see and can reset each other's session. The interface says so. Separate sessions would need separate engines and more memory.
- **No login.** Put the demo behind your proxy's password protection if you want to choose who uses it.
- **Limits are kept in memory** and restart with the server. They will not stop a distributed attack.
- **`FORWARDED_ALLOW_IPS: "*"`** in `compose.yaml` trusts whatever sends the visitor's address. That is safe only while port 8000 is bound to `127.0.0.1`. Do not publish it directly.

## Before going live

1. Build and start it locally, and run a full session.
2. Check from another computer that only the proxy's port answers.
3. Check that the visitor address in the log is real. If every line shows the proxy, all visitors share one limit.
4. Run a dependency check, for example `pip-audit` and `npm audit`.
