"""Live timing pipeline: shared OpenF1 TTL polling and causal simulated live streams."""

import os

import pandas as pd
import streamlit as st

from gridpulse import snapshots
from gridpulse.pitwall.data import (
    SESSIONS,
    RaceData,
    build_live_race,
    fetch_race_parts,
    live_slice,
    with_extras,
)
from gridpulse.sources import openf1


def openf1_api_key() -> str | None:
    token = os.environ.get("OPENF1_API_KEY", "").strip()
    if token:
        return token
    try:
        secret = st.secrets.get("OPENF1_API_KEY", "")
    except Exception:
        return None
    return str(secret).strip() or None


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


@st.cache_data(ttl=10, show_spinner=False)
def poll_openf1_live(
    year: int,
    round_number: int,
    kind: str,
    race_utc_iso: str,
    scheduled_laps: int | None,
    api_key: str,
) -> RaceData:
    """Shared server-side poll of an active OpenF1 session (at most once per 10 seconds across visitors)."""
    parts = openf1.race_parts(
        year,
        pd.Timestamp(race_utc_iso),
        SESSIONS[kind],
        refresh=True,
        live=True,
        api_key=api_key,
    )
    parts["session_name"] = SESSIONS[kind]
    parts["race_utc"] = pd.Timestamp(race_utc_iso)
    return build_live_race(year, round_number, parts, scheduled_laps=scheduled_laps)
