"""Guarded lab commands for the admin CLI (Phase 17).

    python -m src.admin lab-status
    python -m src.admin freeze KEY --confirm-host HOST --yes
    python -m src.admin gate VERSION_ID
    python -m src.admin publish VERSION_ID --confirm-host HOST --yes
    python -m src.admin retire VERSION_ID --reason manual --confirm-host HOST --yes
    python -m src.admin backfill-fits [--from-season 2016] [--to-season N] --confirm-host HOST --yes
    python -m src.admin backtest KEY [--first-test-season 2016] --confirm-host HOST --yes
    python -m src.admin compare --run KEY=RUNID --run KEY2=RUNID2

Write commands need --confirm-host equal to the database host and --yes. Only the host name is ever printed,
never the URL. Exit codes: 0 ok, 2 refused or bad input, 3 gate not met / already published / not published.
"""
from __future__ import annotations

import argparse
import sys
import time

from sqlalchemy import text

from src.admin.guard import GuardError, assert_lab_target, url_host
from src.lab.defaults import DEFAULT_MODELS
from src.lab.versions import check_actor

LAB_COMMANDS = ("lab-status", "freeze", "gate", "publish", "retire", "backfill-fits", "backtest", "compare")
NFL_BACKTEST_KEYS = ("nfl_gw_matchup_perf", "nfl_gw_logit_perf")
SPORTS = ("nfl", "nba")


def _err(msg: str) -> int:
    print(f"ERROR: {msg}", file=sys.stderr)
    return 2


def register_lab_commands(sub) -> None:
    sub.add_parser("lab-status", help="read-only: model versions, publications, backtests, rating fits")

    def writer(name, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--confirm-host", default=None, help="must equal the database host")
        sp.add_argument("--yes", action="store_true", help="confirm the write")
        sp.add_argument("--actor", default="cli:owner", help="recorded as created_by/published_by/retired_by")
        return sp

    writer("freeze", "freeze the current recipe of a model").add_argument("key")
    sp = sub.add_parser("gate", help="read-only: evaluate the publish gate of a version")
    sp.add_argument("version_id", type=int)
    sp.add_argument("--accept-below-market", action="store_true",
                    help="evaluate as if the owner accepts a backtest that trails the market")
    sp = writer("publish", "publish a frozen version")
    sp.add_argument("version_id", type=int)
    sp.add_argument("--accept-below-market", action="store_true",
                    help="owner accepts a backtest that trails the market; recorded and disclosed publicly")
    sp = writer("retire", "retire the active publication of a version")
    sp.add_argument("version_id", type=int)
    sp.add_argument("--reason", default="manual")

    sp = writer("backfill-fits", "fit every missing weekly ridge rating fit (resumable)")
    sp.add_argument("--from-season", type=int, default=2016)
    sp.add_argument("--to-season", type=int, default=None)
    sp.add_argument("--max-seconds", type=float, default=None)
    sp.add_argument("--min-plays", type=int, default=None, help=argparse.SUPPRESS)
    sp = writer("backtest", "run a walk-forward NFL backtest in-process (new run each time)")
    sp.add_argument("key")
    sp.add_argument("--first-test-season", type=int, default=2016)
    sp.add_argument("--last-season", type=int, default=None)
    sp.add_argument("--rating-min-plays", type=int, default=5000, help=argparse.SUPPRESS)
    sp.add_argument("--min-train-rows", type=int, default=None, help=argparse.SUPPRESS)
    sp = sub.add_parser("compare", help="read-only: pooled 2023-25 comparison of finished backtest runs")
    sp.add_argument("--run", action="append", default=[], metavar="KEY=RUNID")


def _model_keys(sport: str) -> list[str]:
    return sorted(k for k, m in DEFAULT_MODELS.items() if m.sport == sport)


def _short(value, n: int = 120) -> str:
    return (str(value) if value is not None else "").replace("\n", " ")[:n]


def lab_status(db, url: str) -> int:
    print(f"lab-status host={url_host(url) or '?'}")
    for sport in SPORTS:
        for key in _model_keys(sport):
            print(f"== {sport.upper()} {key}")
            versions = db.execute(text(
                "SELECT id, version, created_at, backtest_run_id FROM model_versions "
                "WHERE model_key = :k ORDER BY version"), {"k": key}).fetchall()
            for v in versions:
                bt = "NONE" if v[3] is None else v[3]
                print(f"  version id={v[0]} v{v[1]} frozen={v[2]} backtest_run_id={bt}")
                pubs = db.execute(text(
                    "SELECT id, mode, published_at, retired_at FROM model_publications "
                    "WHERE model_version_id = :v ORDER BY id"), {"v": v[0]}).fetchall()
                for p in pubs:
                    state = "active" if p[3] is None else f"retired {p[3]}"
                    print(f"    publication id={p[0]} mode={p[1]} {state}")
            runs = db.execute(text(
                "SELECT id, status, started_at, finished_at, error FROM lab_runs "
                "WHERE kind = 'backtest' AND model_key = :k ORDER BY id"), {"k": key}).fetchall()
            for r in runs:
                print(f"  backtest id={r[0]} status={r[1]} started={r[2]} finished={r[3]} error={_short(r[4])}")
                seasons = db.execute(text(
                    "SELECT season, COUNT(*) FROM backtest_predictions WHERE run_id = :r "
                    "GROUP BY season ORDER BY season"), {"r": r[0]}).fetchall()
                if seasons:
                    print("    predictions by season: " + ", ".join(f"{s[0]}={s[1]}" for s in seasons))
        fits = db.execute(text(
            "SELECT kind, season, COUNT(*) FROM rating_fits WHERE sport = :s AND kind LIKE 'ridge%' "
            "GROUP BY kind, season ORDER BY kind, season"), {"s": sport}).fetchall()
        if fits:
            print(f"== {sport.upper()} rating_fits: " + ", ".join(f"{f[0]}/{f[1]}={f[2]}" for f in fits))
    db.rollback()
    return 0


class Refusal(Exception):
    """A refused action (exit 2); the message is safe to print."""


def assert_publishable(db, version) -> None:
    """The v1 guard: a version frozen without its own backtest run is never published from the CLI.

    publish._backtest_run falls back to any done backtest with the same spec_hash, which would let the
    2026-11-21 v1 (backtest_run_id NULL) through. That fallback stays for other callers.
    """
    if version.backtest_run_id is None:
        raise Refusal(f"version {version.id} (frozen {version.created_at}) has no backtest_run_id; "
                      "freeze a new version after a finished backtest of the exact recipe")


def _write_guard(args, url: str) -> None:
    try:
        assert_lab_target(url, args.confirm_host, allow_local_test_db=args.allow_local_test_db)
    except GuardError as exc:
        raise Refusal(str(exc)) from None
    if not args.yes:
        raise Refusal("this command writes to the database; re-run with --yes")


def _actor(args) -> str:
    try:
        return check_actor(args.actor)
    except ValueError as exc:
        raise Refusal(str(exc)) from None


def _version(db, version_id):
    from src.models import ModelVersion
    v = db.get(ModelVersion, int(version_id))
    if v is None:
        db.rollback()
        raise Refusal("no such model version")
    return v


GATE_KEYS = ("ok", "mode", "reasons", "provisional_allowed", "backtest_ok", "backtest_run_id",
             "backtest_reasons", "notes", "n_graded", "min_predictions")


def _print_gate(gate: dict) -> None:
    for k in GATE_KEYS:
        print(f"  {k}: {gate.get(k)}")


def cmd_freeze(args, db, url) -> int:
    from sqlalchemy import select
    from src.lab.defaults import get_model
    from src.lab.versions import FreezeConflict, freeze_version
    from src.models import LabRun
    _write_guard(args, url)
    actor = _actor(args)
    try:
        model = get_model(args.key)
    except (ValueError, KeyError):
        raise Refusal("unknown model key") from None
    run_id = db.execute(select(LabRun.id).where(
        LabRun.kind == "backtest", LabRun.model_key == model.key, LabRun.status == "done",
        LabRun.spec_hash == model.spec_hash).order_by(LabRun.id.desc()).limit(1)).scalar()
    db.rollback()
    if run_id is None and not model.live_only:
        raise Refusal(f"no finished backtest of the exact recipe of {model.key}; run the backtest first")
    print(f"freezing {model.key} (backtest run {run_id}) as {actor}")
    try:
        row = freeze_version(db, model.key, actor=actor)
    except FreezeConflict as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3
    print(f"OK: frozen version id={row.id} v{row.version} backtest_run_id={row.backtest_run_id}")
    return 0


def cmd_gate(args, db, url) -> int:
    from src.lab.publish import evaluate_gate
    _version(db, args.version_id)
    try:
        gate = evaluate_gate(db, int(args.version_id),
                             accept_below_market=bool(getattr(args, "accept_below_market", False)))
    finally:
        db.rollback()
    print(f"gate for version {args.version_id}:")
    _print_gate(gate)
    return 0


def cmd_publish(args, db, url) -> int:
    from src.lab.publish import AlreadyPublished, GateNotMet, evaluate_gate, publish
    _write_guard(args, url)
    actor = _actor(args)
    version = _version(db, args.version_id)
    assert_publishable(db, version)
    accept = bool(getattr(args, "accept_below_market", False))
    gate = evaluate_gate(db, version.id, accept_below_market=accept)
    db.rollback()
    if accept:
        print("owner accepts: backtest trails the market (recorded in gate evidence; disclosed publicly)")
    print(f"publishing version id={version.id} frozen={version.created_at} "
          f"backtest_run_id={version.backtest_run_id} gate_mode={gate.get('mode')}")
    try:
        publish(db, version.id, actor=actor, accept_below_market=accept)
    except GateNotMet as exc:
        print("ERROR: publish gate not met", file=sys.stderr)
        for r in exc.gate.get("reasons", []):
            print(f"  - {r}", file=sys.stderr)
        return 3
    except AlreadyPublished:
        print("ERROR: this version is already published", file=sys.stderr)
        return 3
    print(f"OK: published version {version.id} in {gate.get('mode')} mode")
    return 0


def cmd_retire(args, db, url) -> int:
    from src.lab.publish import RETIRE_REASONS, NotPublished, retire
    _write_guard(args, url)
    actor = _actor(args)
    if args.reason not in RETIRE_REASONS:
        raise Refusal("unknown retire reason")
    _version(db, args.version_id)
    db.rollback()
    try:
        retire(db, int(args.version_id), actor=actor, reason=args.reason)
    except NotPublished:
        print("ERROR: this version has no active publication", file=sys.stderr)
        return 3
    print(f"OK: retired version {args.version_id} ({args.reason})")
    return 0


def _say(msg: str) -> None:
    print(msg, flush=True)


def cmd_backfill_fits(args, db, url) -> int:
    from src.lab.nfl_backfill import backfill_weekly_fits
    _write_guard(args, url)
    _actor(args)
    kw = {} if args.min_plays is None else {"min_plays": args.min_plays}
    _say(f"backfill-fits host={url_host(url) or '?'} from={args.from_season} to={args.to_season}")
    counts = backfill_weekly_fits(db, args.from_season, args.to_season, log=_say,
                                  max_seconds=args.max_seconds, **kw)
    db.rollback()
    _say("backfill done: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 1 if counts["failed"] > 0 else 0


def cmd_backtest(args, db, url) -> int:
    from src.core.resilience import redact_secrets
    from src.lab.backtest import run_backtest
    from src.lab.defaults import get_model
    from src.models import LabRun
    _write_guard(args, url)
    _actor(args)
    try:
        model = get_model(args.key)
    except ValueError:
        raise Refusal("unknown model key") from None
    if model.sport != "nfl" or (args.key not in NFL_BACKTEST_KEYS and model.live_only):
        raise Refusal("only NFL backtestable models can be run here")
    _say(f"backtest {model.key} first_test_season={args.first_test_season} host={url_host(url) or '?'}")
    started = time.monotonic()

    def tick(info: dict) -> None:
        _say(f"fold season={info.get('season')} week={info.get('week')}")

    try:
        run_id = run_backtest(db, model.key, first_test_season=args.first_test_season,
                              last_season=args.last_season, rating_min_plays=args.rating_min_plays,
                              min_train_rows=args.min_train_rows, created_by="cli", tick=tick)
    except Exception:
        db.rollback()
        run = db.query(LabRun).filter(LabRun.kind == "backtest", LabRun.model_key == model.key)             .order_by(LabRun.id.desc()).first()
        db.rollback()
        rid = run.id if run is not None else None
        err = redact_secrets(_short(run.error if run is not None else "", 200))
        print(f"ERROR: backtest run id={rid} failed: {err}", file=sys.stderr, flush=True)
        return 1
    status = db.get(LabRun, run_id).status
    db.rollback()
    _say(f"backtest run id={run_id} status={status} elapsed={time.monotonic() - started:.0f}s")
    return 0


def cmd_compare(args, db, url) -> int:
    from src.lab.nfl_candidates import rank_candidates
    from src.models import LabRun
    if len(args.run) < 1:
        raise Refusal("give at least one --run KEY=RUNID")
    pairs = []
    for spec in args.run:
        key, sep, rid = spec.partition("=")
        if not sep or not rid.strip().isdigit() or not key:
            raise Refusal("--run must look like KEY=RUNID")
        run = db.get(LabRun, int(rid))
        db.rollback()
        if run is None or run.kind != "backtest" or run.status != "done":
            raise Refusal(f"run {rid} is not a finished backtest")
        if run.model_key != key:
            raise Refusal(f"run {rid} belongs to a different model than {_short(key, 40)}")
        pairs.append((key, int(rid)))
    res = rank_candidates(db, pairs)
    db.rollback()

    def f(v, spec=".4f"):
        return "-" if v is None else format(v, spec)

    print("Pooled 2023-25 comparison")
    print(f"{'model':<24}{'run':>6}{'n':>6}{'acc':>8}{'brier':>8}{'mkt':>8}{'skill':>9}  skill CI / ECE")
    for r in res["table"]:
        ci = r.get("skill_ci") or [None, None]
        print(f"{r['model_key']:<24}{r['run_id']:>6}{r['n']:>6}{f(r['accuracy']):>8}"
              f"{f(r.get('brier_model')):>8}{f(r.get('brier_market')):>8}{f(r['skill'], '.4f'):>9}  "
              f"[{f(ci[0])}, {f(ci[1])}] / {f(r['calibration_error'])}")
    winner = res["winner"]
    if winner is None:
        print("Winner: none (no scored games)")
        return 0
    top = res["table"][0]
    second = res["table"][1] if len(res["table"]) > 1 else None
    reason = "skill"
    if second is not None and top["skill"] == second["skill"]:
        reason = "accuracy" if top["accuracy"] != second["accuracy"] else "calibration"
    print(f"Winner: {winner} (reason: {reason})")
    return 0


HANDLERS = {"lab-status": lambda args, db, url: lab_status(db, url), "freeze": cmd_freeze, "gate": cmd_gate,
            "publish": cmd_publish, "retire": cmd_retire,
            "backfill-fits": cmd_backfill_fits, "backtest": cmd_backtest, "compare": cmd_compare}


def run_lab_command(args, db, url: str) -> int:
    """Dispatch one lab command. Reads hold no transaction while printing."""
    try:
        return HANDLERS[args.command](args, db, url)
    except Refusal as exc:
        return _err(str(exc))
