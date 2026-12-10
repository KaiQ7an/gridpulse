"""Independent OpenF1 acquisition process; Streamlit readers do not call the timing API."""

import json
import math
import os
import time
from contextlib import contextmanager
from hashlib import sha256

import pandas as pd

from gridpulse.live_store import SnapshotStore, session_key
from gridpulse.pitwall.data import SESSIONS, build_live_race
from gridpulse.sources import openf1


@contextmanager
def writer_lock(store, key):
    """One collector per session/store on this host; OS releases the lock after a crash."""
    try:
        import fcntl
    except ImportError:
        raise SystemExit("Live collection currently requires macOS or Linux file locking.") from None
    path = store.path.with_name(store.path.name + "." + sha256(key.encode()).hexdigest()[:16] + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A collector for this session and store is already running.") from None
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def collect_once(year, round_number, kind, start, laps, api_key, store, *, cursor: dict | None = None):
    begin = time.monotonic()
    kwargs = {"refresh": True, "live": True, "api_key": api_key}
    if cursor is not None:
        kwargs["cursor"] = cursor
    parts = openf1.race_parts(year, pd.Timestamp(start), SESSIONS[kind], **kwargs)
    parts.update(session_name=SESSIONS[kind], race_utc=pd.Timestamp(start))
    race = build_live_race(year, round_number, parts, scheduled_laps=laps)
    race.live_observed_at = pd.Timestamp.now(tz="UTC")
    published = store.publish(session_key(year, round_number, kind, start), race, time.monotonic() - begin)
    if cursor and "last_stats" in cursor:
        published.update(cursor["last_stats"])
    return published


def add_arguments(parser):
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--round", dest="round_number", type=int, required=True)
    parser.add_argument("--session", choices=list(SESSIONS), default="R")
    parser.add_argument("--start", required=True, help="Scheduled session start as an ISO UTC timestamp")
    parser.add_argument("--laps", type=int, help="Confirmed scheduled distance; omitted means no finish-dependent strategy")
    parser.add_argument("--interval", type=float, default=10, help="Seconds between completed collections, minimum 10")
    parser.add_argument("--once", action="store_true", help="Publish one snapshot and exit")


def run(args):
    token = os.environ.get("OPENF1_API_KEY", "").strip()
    if not token:
        raise SystemExit("Set OPENF1_API_KEY in the collector's environment before starting live collection.")
    if not math.isfinite(args.interval) or args.interval < 10 or args.laps is not None and args.laps < 1:
        raise SystemExit("Use an interval of at least 10 seconds and a positive confirmed lap count.")
    start = pd.Timestamp(args.start)
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    store = SnapshotStore()
    with writer_lock(store, session_key(args.year, args.round_number, args.session, start.isoformat())):
        _run_loop(args, start, token, store)


def _run_loop(args, start, token, store):
    cursor: dict | None = None if args.once else {}
    try:
        while True:
            try:
                result = collect_once(args.year, args.round_number, args.session, start.isoformat(),
                                      args.laps, token, store, cursor=cursor)
                print(json.dumps(result), flush=True)
            except Exception as exc:
                # Never echo request headers, tokens or raw provider responses.
                print(json.dumps({"error": type(exc).__name__, "published": False}), flush=True)
                if args.once:
                    raise SystemExit(1) from None
            if args.once:
                return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return
