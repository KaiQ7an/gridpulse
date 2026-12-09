"""Live-mode data pipeline, uncached OpenF1 fallback, and simulated live pit wall."""

from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from gridpulse import snapshots
from gridpulse.pitwall import app, live
from gridpulse.pitwall.data import build_live_race, live_slice
from gridpulse.pitwall.timing import timing_tower
from gridpulse.sources import openf1

APP = str(Path(app.__file__))


def test_openf1_live_race_parts_handles_empty_session_result_and_bearer_auth(monkeypatch):
    seen_headers = []
    seen_cache = []

    def fake_get(endpoint, cache=True, refresh=False, api_key=None, **params):
        seen_headers.append(openf1.request_headers(api_key))
        seen_cache.append((endpoint, cache, refresh))
        if endpoint == "sessions":
            return [{"session_key": 9999, "meeting_key": 1200, "date_start": "2026-03-08T04:00:00+00:00",
                     "location": "Melbourne", "circuit_key": 10}]
        if endpoint == "meetings":
            return [{"meeting_name": "Australian Grand Prix"}]
        if endpoint == "drivers":
            return [
                {"driver_number": 1, "name_acronym": "VER", "team_name": "Red Bull Racing", "team_colour": "3671C6",
                 "first_name": "Max", "last_name": "Verstappen"},
                {"driver_number": 12, "name_acronym": "ANT", "team_name": "Mercedes", "team_colour": "27F4D2",
                 "first_name": "Kimi", "last_name": "Antonelli"},
            ]
        if endpoint == "laps":
            return [
                {"driver_number": 1, "lap_number": 1, "date_start": "2026-03-08T04:03:00+00:00", "lap_duration": 85.0,
                 "duration_sector_1": 28.0, "duration_sector_2": 29.0, "duration_sector_3": 28.0, "is_pit_out_lap": False},
                {"driver_number": 12, "lap_number": 1, "date_start": "2026-03-08T04:03:00+00:00", "lap_duration": 84.5,
                 "duration_sector_1": 27.8, "duration_sector_2": 28.9, "duration_sector_3": 27.8, "is_pit_out_lap": False},
            ]
        if endpoint == "position":
            return [
                {"driver_number": 12, "date": "2026-03-08T04:04:24+00:00", "position": 1},
                {"driver_number": 1, "date": "2026-03-08T04:04:25+00:00", "position": 2},
            ]
        return []

    monkeypatch.setattr(openf1, "get", fake_get)
    parts = openf1.race_parts(2026, pd.Timestamp("2026-03-08T04:00:00Z"), "Race",
                              refresh=True, live=True, api_key="secret-token")
    assert all(h.get("Authorization") == "Bearer secret-token" for h in seen_headers)
    assert dict((e, c) for e, c, _ in seen_cache)["laps"] is False
    assert parts["results"].sort_values("Position")["Abbreviation"].tolist() == ["ANT", "VER"]
    live_race = build_live_race(2026, 1, parts, scheduled_laps=58)
    assert live_race.is_live and live_race.total_laps == 58 and live_race.live_lap == 1
    assert not live_race.retired


def test_live_slice_is_strictly_causal_and_keeps_active_cars_running():
    parts = snapshots.load_race(2025, 14, "R")
    lap = 18
    sliced = live_slice(parts, lap)
    assert int(sliced["laps"]["LapNumber"].max()) == lap
    live_race = build_live_race(2025, 14, sliced, scheduled_laps=parts["total_laps"], completed_lap=lap)
    assert live_race.is_live and live_race.total_laps == parts["total_laps"]
    assert "LEC" not in live_race.retired and "PIA" not in live_race.retired

    mutated = {**parts, "laps": parts["laps"].copy()}
    mutated["laps"].loc[mutated["laps"]["LapNumber"] > lap, "LapTime"] *= 0.5
    other = build_live_race(2025, 14, live_slice(mutated, lap),
                            scheduled_laps=parts["total_laps"], completed_lap=lap)
    pd.testing.assert_frame_equal(
        timing_tower(live_race.laps, lap, live_race.retired, live_race.entrants, official=False, stops=live_race.stops),
        timing_tower(other.laps, lap, other.retired, other.entrants, official=False, stops=other.stops),
    )


def test_simulated_live_mode_and_race_control_filters_render(monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    live._base_parts.clear()
    at = AppTest.from_file(APP, default_timeout=90)
    at.query_params.update(year="2025", round="14", lap="18", drivers="LEC,PIA", view="Messages", mode="replay")
    at.run()
    assert not at.exception
    at.segmented_control(key="feed_mode").set_value("Live sim").run()
    assert not at.exception
    assert at.toggle(key="no_spoilers").value is True
    markup = "".join(h.proto.body for h in at.get("html"))
    assert "SIMULATED LIVE" in markup and "pl-live-bar" in markup
    at.pills(key="rc_filter").set_value("Flags").run()
    assert not at.exception


def test_real_live_mode_wires_active_openf1_session(monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    monkeypatch.setenv("OPENF1_API_KEY", "test-live-key")
    parts = snapshots.load_race(2025, 14, "R")
    live_race = build_live_race(2025, 14, live_slice(parts, 12), scheduled_laps=parts["total_laps"], completed_lap=12)
    session = {
        "year": 2025, "round": 14, "kind": "R", "event_name": "Hungarian Grand Prix",
        "location": "Budapest", "race_utc_iso": "2025-08-03T13:00:00+00:00", "scheduled_laps": 70,
    }
    monkeypatch.setattr(live, "active_live_session", lambda now=None: session)
    monkeypatch.setattr(live, "latest_live_race", lambda *args, **kwargs: live_race)

    at = AppTest.from_file(APP, default_timeout=90)
    at.query_params.update(year="2025", round="14", view="Gaps", mode="replay")
    at.run()
    assert not at.exception
    assert "Live" in at.segmented_control(key="feed_mode").options
    at.segmented_control(key="feed_mode").set_value("Live").run()
    assert not at.exception
    markup = "".join(h.proto.body for h in at.get("html"))
    assert "OpenF1 · shared collector snapshots" in markup
    assert at.slider(key="lap").value == 12
