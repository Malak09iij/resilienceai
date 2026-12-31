# Dataset provenance

**Type: locally generated.** Every event comes from a real HTTP request sent by scripted clients to the lab service on 127.0.0.1, recorded on 31 December 2026. No public dataset, real user or outside system is involved. The *behaviour* of the clients is simulated; the requests, responses, sizes, timings and collection delays are real.

Fault experiments use damaged copies of these recordings, made in memory. The stored files are undamaged.

| Session | Seed | Minutes | Events | Attack requests |
|---|---|---|---|---|
| train | 101 | 15 | 23,944 | 3,193 |
| val | 202 | 15 | 23,783 | 3,097 |
| test1 | 301 | 10 | 15,671 | 2,025 |
| test2 | 302 | 10 | 15,869 | 1,850 |
| test3 | 303 | 10 | 15,826 | 2,088 |
| test4 | 304 | 10 | 16,167 | 2,126 |
| test5 | 305 | 10 | 16,363 | 1,916 |

## Phase 2 sessions

Recorded on the same day, after the Phase 1 results were known, with the same generator and new seeds. Stored in `data/phase2/`.

| Session | Seed | Minutes | Events | Attack requests |
|---|---|---|---|---|
| p2val | 412 | 15 | 24,185 | 3,254 |
| p2test1 | 501 | 10 | 16,008 | 2,043 |
| p2test2 | 502 | 10 | 16,164 | 1,917 |
| p2test3 | 503 | 10 | 15,796 | 1,903 |
| p2test4 | 504 | 10 | 15,894 | 1,951 |
| p2test5 | 505 | 10 | 16,136 | 2,061 |

To record your own, copy `config/default.yaml`, replace its `capture` section, and run `resilienceai --config my.yaml --data my_data capture`.

Live laboratory sessions use the same service and clients. They are stored in `live.db`, are not part of the dataset, and are deleted on reset.

## Files

- `NAME.events.csv.gz`: telemetry. No labels.
- `NAME.labels.csv.gz`: which request ids were attacks, their campaign and type. Written by the clients, joined only for training and scoring.
- `checksums.json`: SHA-256 of each file (`resilienceai verify-data`).

## Clients in each session

| Behaviour | Count | Why it is there |
|---|---|---|
| Ordinary browser | 18 | Sometimes mistypes or forgets a password |
| Crawler | 2 | Many pages, some dead links; resembles content discovery |
| Export job | 2 | Bursts of large downloads; resembles scraping |
| Office gateway | 2 | Many usernames from one client; resembles password spraying |
| Attacker | 6 | Browses normally between attack campaigns |

| Attack | Behaviour | In training? |
|---|---|---|
| `brute_force` | Fast password guesses for one user | Yes |
| `slow_brute_force` | About one guess every 3 s | Yes |
| `content_discovery` | Requests for random missing paths | Yes |
| `bulk_scraping` | Rapid large downloads | Yes |
| `password_spray` | Wrong passwords across many users | **No** |

## Privacy

Usernames are invented (`user001`). Submitted passwords are never logged, which a test checks. Times are relative to the start of each session.
