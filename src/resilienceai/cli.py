"""Command line entry point. Run ``resilienceai --help``."""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from .config import load_config
from .decision import INSUFFICIENT, SUSPICIOUS, decide_conventional, decide_reliability_aware
from .experiment import run_all, summarise, summarise_matched
from .faults import FAULTS, FaultSpec, inject
from .features import FEATURES
from .ingest import read_events
from .store import EventStore
from .training import (
    assert_no_leakage,
    file_sha256,
    load_bundle,
    load_session,
    run_ingest,
    save_bundle,
    score_units,
    session_features,
    session_readings,
    train,
)


def _test_names(config: dict) -> list[str]:
    return [n for n in config["capture"]["sessions"] if n.startswith("test")]


def _capture_one(job: tuple) -> dict:
    # Top-level so that Windows, which starts fresh processes, can import it.
    from .lab.capture import capture_session
    return capture_session(*job)


def cmd_capture(args, config) -> None:
    c = config["capture"]
    if not args.force and any(args.data.glob("*.events.csv.gz")):
        raise FileExistsError(f"{args.data} already holds a dataset. Use --force to replace it, "
                              "or --data to write somewhere else.")
    jobs = [(args.data, name, s["seed"], s["duration"], s["attacks"], c["n_browsers"],
             c["n_attackers"]) for name, s in c["sessions"].items()]
    longest = max(s["duration"] for s in c["sessions"].values())
    print(f"Capturing real traffic from the local lab service (about {longest / 60:.0f} min)...")
    # One process per session, so sessions do not slow each other down.
    with ProcessPoolExecutor(len(jobs)) as pool:
        for info in pool.map(_capture_one, jobs):
            print(info)
    digests = {p.name: file_sha256(p) for p in sorted(args.data.glob("*.csv.gz"))}
    (args.data / "checksums.json").write_text(json.dumps(digests, indent=2) + "\n",
                                              encoding="utf-8")


def cmd_train(args, config) -> None:
    sessions = [load_session(args.data, n, config) for n in ("train", "val")]
    bundle = train(*sessions, config)
    save_bundle(bundle, args.models, args.data, config)
    args.results.mkdir(parents=True, exist_ok=True)
    bundle.calibration_curve.to_csv(args.results / "calibration_curve.csv", index=False,
                                    float_format="%.6g")
    for name, detector in bundle.detectors.items():
        print(f"{name}: alert threshold {detector.threshold_:.4f}")
    print(f"Saved to {args.models}")


def cmd_experiment(args, config) -> None:
    from .report import write_report
    bundle = load_bundle(args.models)
    sessions = [load_session(args.data, n, config) for n in _test_names(config)]
    assert_no_leakage([load_session(args.data, n, config) for n in ("train", "val")] + sessions)
    out = run_all(bundle, sessions, config, progress=print)
    out["summary"] = summarise(out["runs"])
    out["matched_summary"] = summarise_matched(out.pop("matched"))
    args.results.mkdir(parents=True, exist_ok=True)
    for name, frame in out.items():
        frame.to_csv(args.results / f"{name}.csv", index=False, float_format="%.6g")
    write_report(out, args.results)
    print(f"Results written to {args.results}")


def cmd_inspect(args, config) -> None:
    """Replay one session with a fault and show why verdicts were made or withheld."""
    bundle = load_bundle(args.models)
    session = load_session(args.data, args.session, config)
    p, e = config["pipeline"], config["experiment"]
    raw = session.raw
    if args.fault:
        raw = inject(raw, FaultSpec(args.fault, args.intensity, e["fault_start"], e["fault_end"],
                                    args.seed, args.source))
    result = run_ingest(raw, config)
    detector = bundle.detectors[args.detector]
    features = session_features(result, session.units, config)
    scores = score_units(detector, features, session.units)
    readings = session_readings(result, session.n_windows, bundle.typical_volume, config)
    health = bundle.calibrated_limits[args.detector].assess(readings)
    windows = scores.index.get_level_values("window")
    degraded = pd.Series(health["degraded"].reindex(windows).to_numpy(), index=scores.index)
    aware = decide_reliability_aware(scores, detector.threshold_, degraded)
    conventional = decide_conventional(scores, detector.threshold_)

    print(f"Events: {len(result.events)} kept, {len(result.duplicates)} duplicates removed, "
          f"{len(result.rejected)} rejected")
    print(f"Degraded windows: {int(health['degraded'].sum())} of {len(health)}")
    print(f"Reliability-aware verdicts: {aware.value_counts().to_dict()}")
    print(f"Conventional verdicts:      {conventional.value_counts().to_dict()}\n")

    truth = session.units
    for title, picked in (("ALERTS", aware == SUSPICIOUS),
                          ("ATTACKS THE CONVENTIONAL DETECTOR CALLED NORMAL, WITHHELD HERE",
                           (aware == INSUFFICIENT) & truth["is_attack"])):
        print(title)
        for unit in aware.index[picked][: args.limit]:
            client, window = unit
            begin = window * p["window_seconds"]
            actual = truth.loc[unit, "attack_kind"] if truth.loc[unit, "is_attack"] else "benign"
            score = "not seen" if pd.isna(scores[unit]) else f"{scores[unit]:.3f}"
            print(f"  {client} {begin}-{begin + p['window_seconds']}s  score={score} "
                  f"threshold={detector.threshold_:.3f}  truth={actual}")
            if unit in features.index:
                for name, value, drop in detector.explain(features.loc[[unit]]):
                    print(f"      {FEATURES[name]}: {value:.2f} (adds {drop:.3f} to the score)")
            if health.loc[window, "degraded"]:
                print(f"      telemetry: {health.loc[window, 'reasons']}")
        print()


def cmd_ingest(args, config) -> None:
    result = run_ingest(read_events(args.events), config)
    new = EventStore(args.db).save(result)
    print(f"{len(result.events)} valid events ({new} new in {args.db}), "
          f"{len(result.duplicates)} duplicates, {len(result.rejected)} rejected")
    for reason, count in result.rejected["reason"].value_counts().items():
        print(f"  rejected: {reason} x{count}")


def cmd_verify_data(args, config) -> None:
    expected = json.loads((args.data / "checksums.json").read_text(encoding="utf-8"))
    bad = [f for f, digest in expected.items()
           if not (args.data / f).is_file() or file_sha256(args.data / f) != digest]
    if bad:
        raise ValueError(f"These dataset files are missing or changed: {bad}")
    print(f"All {len(expected)} dataset files match their recorded checksums.")


def cmd_train_phase2(args, config) -> None:
    from .phase2 import load_phase2_config, load_phase2_sessions, save_phase2, train_phase2
    p2 = load_phase2_config(args.config, args.phase2_config)
    models, selection = train_phase2(load_bundle(args.models),
                                     load_session(args.data, "train", config),
                                     load_phase2_sessions(["p2val"], p2, args.data)[0], p2)
    save_phase2(models, args.models)
    out = args.results / "phase2"
    out.mkdir(parents=True, exist_ok=True)
    selection.to_csv(out / "selection.csv", index=False, float_format="%.6g")
    (out / "settings.json").write_text(
        json.dumps({"main_model": models.main_name, **asdict(models.settings)}, indent=2) + "\n",
        encoding="utf-8")
    print(selection.round(3).to_string(index=False))
    print(f"Saved to {args.models}")


def cmd_experiment_phase2(args, config) -> None:
    from .evaluate_phase2 import run_all as run_phase2
    from .phase2 import load_phase2, load_phase2_config, load_phase2_sessions
    from .report_phase2 import build_tables, write_report
    p2 = load_phase2_config(args.config, args.phase2_config)
    names = [n for n in p2["capture"]["sessions"] if n.startswith("p2test")]
    sessions = load_phase2_sessions(names, p2, args.data)
    assert_no_leakage([load_session(args.data, n, config) for n in ("train", "val")]
                      + load_phase2_sessions(["p2val"], p2, args.data) + sessions)
    print("Replaying five recordings through the live engine (about 10-15 minutes)...")
    raw = run_phase2(load_phase2(args.models), sessions, p2, args.workers, progress=print)
    out = args.results / "phase2"
    out.mkdir(parents=True, exist_ok=True)
    tables = build_tables(raw)
    for name, frame in tables.items():
        frame.to_csv(out / f"{name}.csv", index=False, float_format="%.6g")
    write_report(tables, out)
    print(f"Results written to {out}")


def cmd_serve(args, config) -> None:
    import uvicorn
    uvicorn.run("resilienceai.server.app:create_app", factory=True, host=args.host,
                port=args.port, timeout_graceful_shutdown=3)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="resilienceai", description=__doc__)
    parser.add_argument("--config", default="config/default.yaml")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--models", type=Path, default=Path("models"))
    parser.add_argument("--results", type=Path, default=Path("results"))
    sub = parser.add_subparsers(dest="command", required=True)

    capture = sub.add_parser("capture", help="generate a new dataset from the local service")
    capture.add_argument("--force", action="store_true", help="replace an existing dataset")
    capture.set_defaults(run=cmd_capture)
    sub.add_parser("verify-data", help="check dataset checksums").set_defaults(run=cmd_verify_data)
    sub.add_parser("train", help="train models and set limits").set_defaults(run=cmd_train)
    sub.add_parser("experiment", help="run all scenarios on the test sessions").set_defaults(
        run=cmd_experiment)
    ingest = sub.add_parser("ingest", help="validate an event file and store it in SQLite")
    ingest.add_argument("events", type=Path)
    ingest.add_argument("--db", default="events.db")
    ingest.set_defaults(run=cmd_ingest)

    inspect = sub.add_parser("inspect", help="replay one session and explain the verdicts")
    inspect.add_argument("--session", default="test1")
    inspect.add_argument("--detector", default="random_forest",
                         choices=["statistical_baseline", "isolation_forest", "random_forest"])
    inspect.add_argument("--fault", choices=sorted(FAULTS))
    inspect.add_argument("--intensity", type=float, default=0.5)
    inspect.add_argument("--source", choices=["gateway", "auth"])
    inspect.add_argument("--seed", type=int, default=1)
    inspect.add_argument("--limit", type=int, default=3, help="examples to print per section")
    inspect.set_defaults(run=cmd_inspect)
    for name, run, text in (
            ("train-phase2", cmd_train_phase2, "train the hybrid models (after 'train')"),
            ("experiment-phase2", cmd_experiment_phase2, "evaluate Phase 2 on its own sessions")):
        command = sub.add_parser(name, help=text)
        command.add_argument("--phase2-config", default="config/phase2.yaml")
        command.add_argument("--workers", type=int, default=2, help="parallel processes")
        command.set_defaults(run=run)
    serve = sub.add_parser("serve", help="start the live laboratory and web interface")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(run=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.run(args, load_config(args.config))
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
