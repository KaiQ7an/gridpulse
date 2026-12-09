"""Live timing pipeline: shared OpenF1 TTL polling and causal simulated live streams."""

import os
import sqlite3
from collections import deque
from copy import deepcopy
from threading import Lock

import pandas as pd
import streamlit as st

from gridpulse import snapshots
from gridpulse.live_store import SnapshotStore, session_key
from gridpulse.pitwall.data import (
    RaceData,
    build_live_race,
    fetch_race_parts,
    live_slice,
    with_extras,
)
from gridpulse.session import TimingUnavailable


class LiveFeedPending(TimingUnavailable):
    pass


def utc_now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


class LiveBuffer:
    """Bounded, process-shared snapshots stamped when polling completed.

    This adds a minimum display delay to the upstream feed; it cannot remove
    source latency. Readers get copies so one visitor cannot mutate another's view.
    """

    def __init__(self):
        self._snapshots = deque(maxlen=32)
        self._lock = Lock()

    def select(self, race: RaceData, delay: int, now: pd.Timestamp) -> RaceData | None:
        if not 0 <= delay <= 60:
            raise ValueError("display delay must be between 0 and 60 seconds")
        now = pd.Timestamp(now)
        if now.tzinfo is None:
            now = now.tz_localize("UTC")
        observed = race.live_observed_at
        if observed is None:
            observed = now  # Unknown receipt time must never be backdated.
        observed = pd.Timestamp(observed)
        if observed.tzinfo is None:
            observed = observed.tz_localize("UTC")
        cutoff = now - pd.Timedelta(seconds=delay)
        with self._lock:
            if not self._snapshots or observed > self._snapshots[-1][0]:
                snapshot = deepcopy(race)
                snapshot.live_observed_at = observed
                self._snapshots.append((observed, snapshot))
                # Keep two minutes and one boundary snapshot, within a hard count cap.
                oldest = observed - pd.Timedelta(seconds=120)
                while len(self._snapshots) > 1 and self._snapshots[1][0] < oldest:
                    self._snapshots.popleft()
            for stamp, snapshot in reversed(self._snapshots):
                if stamp <= cutoff:
                    return deepcopy(snapshot)
        return None


@st.cache_resource(show_spinner=False, max_entries=4)
def _live_buffer(year: int, round_number: int, session: str, start: str) -> LiveBuffer:
    return LiveBuffer()


def delayed_live_race(race: RaceData, delay: int, now: pd.Timestamp | None = None) -> RaceData | None:
    if not 0 <= delay <= 60:
        raise ValueError("display delay must be between 0 and 60 seconds")
    if key := getattr(race, "_live_store_key", None):
        return SnapshotStore().read(key, (utc_now() if now is None else now) - pd.Timedelta(seconds=delay))
    buffer = _live_buffer(race.year, race.round_number, race.session_name, str(race.start_utc))
    return buffer.select(race, delay, utc_now() if now is None else now)


def openf1_api_key() -> str | None:
    token = os.environ.get("OPENF1_API_KEY", "").strip()
    if token:
        return token
    try:
        secret = st.secrets.get("OPENF1_API_KEY", "")
    except Exception:
        return None
    return str(secret).strip() or None


@st.cache_data(ttl=60, show_spinner=False)
def _schedule(year: int) -> pd.DataFrame:
    import fastf1

    from gridpulse.session import enable_cache

    enable_cache()
    return fastf1.get_event_schedule(year, include_testing=False)


def active_live_session(now: pd.Timestamp | None = None) -> dict | None:
    """Return the active F1 race/sprint metadata when `OPENF1_API_KEY` is configured and a session is live."""
    if snapshots.offline():
        return None
    current = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    if current.tzinfo is None:
        current = current.tz_localize("UTC")
    current = current.tz_convert("UTC")
    try:
        stored = SnapshotStore().active(current)
    except (sqlite3.Error, ValueError):
        stored = None
    if stored:
        return stored
    if not openf1_api_key():
        return None
    try:
        schedule = _schedule(int(current.year))
    except Exception:
        return None
    for row in schedule.itertuples():
        for kind, col in (("R", "Session5DateUtc"), ("S", "Session3DateUtc")):
            start = getattr(row, col, None)
            if pd.isna(start):
                continue
            ts = pd.Timestamp(start)
            ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
            if kind == "S" and "sprint" not in str(getattr(row, "EventFormat", "")):
                continue
            if ts - pd.Timedelta(minutes=30) <= current <= ts + pd.Timedelta(hours=4):
                return {
                    "year": int(current.year),
                    "round": int(row.RoundNumber),
                    "kind": kind,
                    "event_name": str(row.EventName),
                    "location": str(row.Location),
                    "race_utc_iso": ts.isoformat(),
                    "scheduled_laps": None,
                }
    return None


@st.cache_resource(show_spinner=False, max_entries=4)
def _base_parts(year: int, round_number: int, kind: str, revision: tuple) -> dict:
    parts = snapshots.load_race(year, round_number, kind)
    if parts is None:
        parts = with_extras(year, fetch_race_parts(year, round_number, kind))
    return parts


def simulated_live_race(year: int, round_number: int, kind: str, lap: int) -> RaceData:
    """Serve any saved race strictly through `lap` using the unfinished `build_live_race` builder."""
    parts = _base_parts(year, round_number, kind, snapshots.revision(year))
    scheduled = int(parts.get("total_laps") or lap)
    return build_live_race(
        year,
        round_number,
        live_slice(parts, lap),
        scheduled_laps=scheduled,
        completed_lap=lap,
    )


def latest_live_race(
    year: int,
    round_number: int,
    kind: str,
    race_utc_iso: str,
    scheduled_laps: int | None,
) -> RaceData:
    """Read a worker-published snapshot; this function never requests timing data."""
    key = session_key(year, round_number, kind, race_utc_iso)
    race = SnapshotStore().read(key, utc_now())
    if race is None:
        raise LiveFeedPending("Live collector has not published a snapshot yet. Replay and Live sim are available.")
    race._live_store_key = key
    return race
