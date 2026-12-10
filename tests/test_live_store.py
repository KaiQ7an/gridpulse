import json
import subprocess
import sys
from dataclasses import fields, replace

import pandas as pd
import pytest

from gridpulse import snapshots
from gridpulse.collector import collect_once, writer_lock
from gridpulse.live_store import SnapshotStore, decode, encode, session_key
from gridpulse.pitwall import live
from gridpulse.pitwall.data import RaceData, build_live_race, live_slice
from gridpulse.sources import openf1

ZERO = pd.Timestamp("2026-12-09T09:00:00Z")


@pytest.fixture
def race():
    parts = snapshots.load_race(2025, 14, "R")
    race = build_live_race(2025, 14, live_slice(parts, 12), scheduled_laps=70, completed_lap=12)
    race.live_observed_at = ZERO
    return race


def test_safe_round_trip_preserves_all_tables_series_and_metadata(race):
    result = decode(encode(race))
    for field in fields(RaceData):
        before, after = getattr(race, field.name), getattr(result, field.name)
        if isinstance(before, pd.DataFrame):
            # Parquet normalizes object-column null sentinels; missingness and dtypes must survive.
            pd.testing.assert_frame_equal(before.where(before.notna(), None), after.where(after.notna(), None))
        elif isinstance(before, pd.Series):
            pd.testing.assert_series_equal(before, after)
    assert result.live_lap == 12 and result.retired == race.retired
    assert result.live_observed_at == ZERO and result.start_utc == race.start_utc


def test_delayed_reads_are_atomic_across_processes(tmp_path, race):
    store = SnapshotStore(tmp_path / "live.sqlite3")
    key = session_key(2025, 14, "R", str(race.start_utc))
    store.publish(key, race, 0.3)
    newer = replace(race, live_lap=13, live_observed_at=ZERO + pd.Timedelta(seconds=30))
    store.publish(key, newer, 0.4)
    assert store.read(key, ZERO - pd.Timedelta(seconds=1)) is None
    assert store.read(key, ZERO + pd.Timedelta(seconds=15)).live_lap == 12
    script = """
import json, sys
import pandas as pd
from pathlib import Path
from gridpulse.live_store import SnapshotStore
r = SnapshotStore(Path(sys.argv[1])).read(sys.argv[2], pd.Timestamp(sys.argv[3]))
print(json.dumps({'lap': r.live_lap, 'radio_rows': len(r.radio)}))
"""
    result = subprocess.run([sys.executable, "-c", script, str(store.path), key, str(ZERO + pd.Timedelta(seconds=31))],
                            capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(result.stdout) == {"lap": 13, "radio_rows": len(race.radio)}


def test_readers_do_not_contact_the_timing_api_and_delay_uses_worker_history(tmp_path, monkeypatch, race):
    monkeypatch.setenv("GRIDPULSE_LIVE_DB", str(tmp_path / "live.sqlite3"))
    key = session_key(2025, 14, "R", str(race.start_utc))
    store = SnapshotStore()
    store.publish(key, race, 0.1)
    newer = replace(race, live_lap=13, live_observed_at=ZERO + pd.Timedelta(seconds=30))
    store.publish(key, newer, 0.1)
    monkeypatch.setattr(live, "utc_now", lambda: ZERO + pd.Timedelta(seconds=31))

    def forbidden(*args, **kwargs):
        raise AssertionError("A web reader must never acquire timing data")

    monkeypatch.setattr(openf1, "race_parts", forbidden)
    for _ in range(10):
        current = live.latest_live_race(2025, 14, "R", str(race.start_utc), 70)
        assert current.live_lap == 13
        assert live.delayed_live_race(current, 30).live_lap == 12
        assert live.delayed_live_race(current, 60) is None


def test_fresh_worker_metadata_is_available_without_frontend_token(tmp_path, monkeypatch, race):
    monkeypatch.setenv("GRIDPULSE_LIVE_DB", str(tmp_path / "live.sqlite3"))
    monkeypatch.delenv("GRIDPULSE_OFFLINE", raising=False)
    key = session_key(2025, 14, "R", str(race.start_utc))
    SnapshotStore().publish(key, race, 0.2)
    monkeypatch.setattr(live, "openf1_api_key", lambda: None)
    active = live.active_live_session(ZERO)
    assert active["round"] == 14 and active["scheduled_laps"] == 70
    assert live.active_live_session(ZERO + pd.Timedelta(seconds=121)) is None


def test_one_writer_lock_is_released_on_exit(tmp_path):
    store = SnapshotStore(tmp_path / "live.sqlite3")
    with writer_lock(store, "session"):
        with pytest.raises(SystemExit, match="already running"):
            with writer_lock(store, "session"):
                pass
    with writer_lock(store, "session"):
        pass


def test_collector_publishes_one_measured_cycle(tmp_path, monkeypatch):
    parts = snapshots.load_race(2025, 14, "R")
    parts = live_slice(parts, 12)
    monkeypatch.setattr(openf1, "race_parts", lambda *args, **kwargs: parts)
    store = SnapshotStore(tmp_path / "live.sqlite3")
    result = collect_once(2025, 14, "R", str(parts["race_utc"]), 70, "test-token", store)
    assert result["snapshot_bytes"] > 0 and result["duration_s"] >= 0
    assert store.active(pd.Timestamp.now(tz="UTC"))["round"] == 14


def test_retention_is_bounded(tmp_path, race):
    store = SnapshotStore(tmp_path / "live.sqlite3")
    key = session_key(2025, 14, "R", str(race.start_utc))
    for second in range(0, 400, 10):
        store.publish(key, replace(race, live_observed_at=ZERO + pd.Timedelta(seconds=second)), 0.1)
    assert store.read(key, ZERO) is None
    assert store.read(key, ZERO + pd.Timedelta(seconds=330)) is not None


def test_collector_uses_incremental_cursors_without_duplicating_rows(tmp_path, monkeypatch):
    from test_openf1_race import T0, at, fake_api

    calls = []
    phase = {"step": 1}

    def tracking_api(endpoint, cache=True, refresh=False, api_key=None, **params):
        calls.append((endpoint, dict(params)))
        if endpoint == "session_result":
            return []
        if phase["step"] == 1:
            rows = fake_api(endpoint, **params)
            if endpoint == "laps":
                rows.append({"driver_number": 1, "lap_number": 6, "date_start": at(510),
                             "lap_duration": None, "duration_sector_1": None,
                             "duration_sector_2": None, "duration_sector_3": None, "is_pit_out_lap": False})
            elif endpoint == "position":
                return [{"driver_number": 1, "date": at(100), "position": 1},
                        {"driver_number": 44, "date": at(100), "position": 2}]
            elif endpoint == "race_control":
                return [{"date": at(60), "category": "Flag", "flag": "GREEN", "scope": "Track",
                         "sector": None, "message": "GREEN LIGHT", "lap_number": 1}]
            return rows
        if phase["step"] == 2:
            if endpoint == "laps":
                assert params.get("lap_number>") == 5
                return [
                    {"driver_number": 1, "lap_number": 6, "date_start": at(510),
                     "lap_duration": 89.5, "duration_sector_1": 29.5,
                     "duration_sector_2": 30.0, "duration_sector_3": 30.0, "is_pit_out_lap": False},
                    {"driver_number": 44, "lap_number": 6, "date_start": at(511),
                     "lap_duration": 90.5, "duration_sector_1": 30.0,
                     "duration_sector_2": 30.2, "duration_sector_3": 30.3, "is_pit_out_lap": False},
                ]
            if endpoint == "position":
                assert "date>" in params
                return [
                    {"driver_number": 1, "date": at(100), "position": 1},  # 1s overlap duplicate
                    {"driver_number": 44, "date": at(550), "position": 1},
                    {"driver_number": 1, "date": at(550), "position": 2},
                ]
            if endpoint == "race_control":
                assert "date>" in params
                return [{"date": at(60), "category": "Flag", "flag": "GREEN", "scope": "Track",
                         "sector": None, "message": "GREEN LIGHT", "lap_number": 1}]
            return fake_api(endpoint, **params) if endpoint in ("stints",) else []
        return fake_api(endpoint, **params) if endpoint == "stints" else []

    monkeypatch.setattr(openf1, "get", tracking_api)
    store = SnapshotStore(tmp_path / "live.sqlite3")
    cursor = {}

    first = collect_once(2026, 1, "R", str(T0), 58, "tok", store, cursor=cursor)
    assert first["incremental"] is False

    phase["step"] = 2
    calls.clear()
    second = collect_once(2026, 1, "R", str(T0), 58, "tok", store, cursor=cursor)
    assert second["incremental"] is True
    fetched_endpoints = [ep for ep, _ in calls]
    assert "drivers" not in fetched_endpoints and "meetings" not in fetched_endpoints
    assert "starting_grid" not in fetched_endpoints

    phase["step"] = 3  # empty delta cycle must preserve already accumulated race state
    third = collect_once(2026, 1, "R", str(T0), 58, "tok", store, cursor=cursor)
    assert third["incremental"] is True
    race = store.read(session_key(2026, 1, "R", str(T0)), pd.Timestamp.now(tz="UTC") + pd.Timedelta(seconds=1))
    assert race.live_lap == 6
    assert len(race.messages) == 1
    assert race.laps[race.laps["LapNumber"] == 6]["Position"].notna().all()


def test_cursor_get_laps_does_not_skip_trailing_driver_laps(monkeypatch):
    seen_queries = []
    poll = {"step": 1}

    def fake_get(endpoint, cache=False, refresh=True, api_key=None, **params):
        seen_queries.append(dict(params))
        if poll["step"] == 1:
            return [
                {"driver_number": 1, "lap_number": 10, "lap_duration": 89.2},
                {"driver_number": 44, "lap_number": 8, "lap_duration": 91.5},
                {"driver_number": 99, "lap_number": 2, "lap_duration": 95.0},
            ]
        # Second poll arrives with trailing driver's lap 9 and leader's lap 11
        return [
            {"driver_number": 44, "lap_number": 9, "lap_duration": 91.1},
            {"driver_number": 1, "lap_number": 11, "lap_duration": 89.4},
        ]

    monkeypatch.setattr(openf1, "get", fake_get)
    bucket = {"retired_drivers": {99}}
    rows1, _, inc1 = openf1._cursor_get_laps(1, bucket, api_key=None)
    assert inc1 is False and len(rows1) == 3

    poll["step"] = 2
    seen_queries.clear()
    rows2, _, inc2 = openf1._cursor_get_laps(1, bucket, api_key=None)
    assert inc2 is True
    # Leader is on lap 10, retired #99 stopped at 2, trailing active #44 finished lap 8 -> query must include lap 9 (>=9, i.e. lap_number> == 8)
    assert seen_queries[0].get("lap_number>") == 8
    assert {(r["driver_number"], r["lap_number"]) for r in rows2} >= {(1, 10), (1, 11), (44, 8), (44, 9)}
