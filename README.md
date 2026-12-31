# ResilienceAI

**What happens to a machine-learning threat detector when its logs break, and does it help if the system knows they are broken?**

ResilienceAI is a small, reproducible experiment. It records real traffic from a local test service, trains three detectors, damages the telemetry in controlled ways, and compares a conventional detector with one that checks telemetry health before it says "this looks normal".

## Findings

Random Forest, five held-out test sessions per phase. A withheld attack always counts as **not detected**.

### Phase 1: does withholding verdicts help?

1. **Broken telemetry hides attacks silently.** With half of all field values missing, recall fell from 87.0% to 66.0%, and the other 34.0% of attack windows were labelled normal with no warning.
2. **Withholding everything in a bad window exposes this, at a high price.** Silent misses fell to 0.0%, but 98.7% of legitimate units were withheld and no extra attack was detected.
3. **A simple confidence rule chose better what to withhold** for most faults.

[Phase 1 tables](results/RESULTS.md) (unchanged since Phase 1).

### Phase 2: a more selective hybrid, run live

| Fault | Attacks detected: conventional → hybrid | Legitimate withheld: Phase 1 → hybrid |
|---|---|---|
| Auth log silent | 73.8% → 85.1% | 99.2% → 46.3% |
| Gateway log silent | 0.0% → 27.0% | 97.3% → 96.5% |
| Auth log silent and half of other records lost | 44.4% → 63.9% | 99.6% → 40.9% |
| Half of all values missing | 66.9% → 66.9% | 98.9% → 17.7% |

1. **Backup models raise real detection when a log goes silent.** Each one learned from a single log. The price is more false alarms: during an auth outage the false-positive rate rose from 0.8% to 1.3%.
2. **Nothing improved detection under partial damage.** A model trained on damaged data was worse, so it was not used.
3. **The hybrid withholds far less than Phase 1**, except in a gateway outage, where little can be judged.
4. **Confidence still wins under partial faults.** At equal coverage with half the values missing, the confidence rule left 3.9% silent misses and the hybrid 5.8%. The hybrid's gains come from its models, not from its withholding rules.

[What this means](docs/RESULTS_PHASE2.md) and [all Phase 2 tables](results/phase2/RESULTS_PHASE2.md).

![Phase 2 results](results/phase2/fig_phase2.png)

## Run it

Windows 11 with VS Code: follow [docs/WINDOWS_SETUP.md](docs/WINDOWS_SETUP.md). In short, with Python 3.12 or newer (no GPU, no paid API):

```
python -m venv .venv                  # then activate it
pip install -r requirements-tested.txt
pip install -e ".[dev]"
resilienceai train                    # about 30 seconds
resilienceai train-phase2             # about 30 seconds
resilienceai serve                    # open http://127.0.0.1:8000
```

The web interface must be built once with Node.js (`cd frontend`, `npm ci`, `npm run build`). The downloadable ZIP already contains a built copy.

To repeat the research:

```
resilienceai verify-data              # is the Phase 1 dataset the published one?
resilienceai --data data/phase2 verify-data
resilienceai experiment               # Phase 1, about 3 minutes
resilienceai experiment-phase2        # Phase 2, about 15 minutes on two cores
pytest                                # Python tests
```

![Overview page during a gateway outage](docs/screenshots/overview.png)

## How it works

```
simulated clients -> local service -> gateway log + auth log -> [your faults]
    -> streaming engine: validate, de-duplicate, 10-second windows
         -> health of each log
         -> scores: main model, plus a one-log backup model if the other log is silent
         -> NORMAL | SUSPICIOUS | INSUFFICIENT_EVIDENCE, and source incidents
    -> SQLite -> live web interface
```

The experiments replay recordings through this same engine. It has no input for labels; they are joined afterwards.

| Folder | Contents |
|---|---|
| `src/resilienceai/` | Pipeline, engine and evaluation; `live/` is the laboratory, `server/` the API |
| `frontend/` | React and TypeScript interface |
| `config/` | Every setting and seed, one file per phase |
| `data/` | Recorded datasets, labels in separate files |
| `results/` | Phase 1 results; `results/phase2/` for Phase 2 |
| `docs/` | [Architecture](docs/ARCHITECTURE.md), [Methodology](docs/METHODOLOGY.md), [Phase 2 findings](docs/RESULTS_PHASE2.md), [Dataset](docs/DATASET.md), [Limitations](docs/LIMITATIONS.md), [Windows setup](docs/WINDOWS_SETUP.md), [Deployment](docs/DEPLOYMENT.md), [References](docs/REFERENCES.md) |
| [CHANGELOG.md](CHANGELOG.md) | What changed from Phase 1 |
## Status

A research demonstration, **not production-ready**. All traffic comes from simulated clients. Developed and tested on Linux; the CI workflow includes Windows but must be run on GitHub. The Docker files have not been built or run. Drift detection is not implemented.

## Licence and acknowledgements

MIT. The topic was inspired by two projects in [Cybersecurity-Projects](https://github.com/CarterPerez-dev/Cybersecurity-Projects); no code was copied from that AGPL-3.0 repository. Both phases were developed with AI assistance (Claude). See [References](docs/REFERENCES.md).
