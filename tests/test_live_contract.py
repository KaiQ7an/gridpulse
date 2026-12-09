"""Exercise raw OpenF1 payloads through the live builder and page, not saved replay objects."""

from types import SimpleNamespace

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_openf1_race import T0, at, fake_api

from gridpulse.pitwall import app, explain, live
from gridpulse.pitwall.data import build_live_race
from gridpulse.pitwall.timing import timing_tower
from gridpulse.sources import openf1


@pytest.fixture
def raw_parts(monkeypatch):
    def api(endpoint, **params):
        if endpoint == "session_result":
            return []
        if endpoint == "team_radio":
            return [{"driver_number": 1, "date": at(110), "recording_url": "https://example.test/clip.mp3"}]
        rows = fake_api(endpoint, **params)
        if endpoint == "laps":
            for number in (1, 44):
                rows.append({"driver_number": number, "lap_number": 6, "date_start": at(510),
                             "lap_duration": None, "duration_sector_1": None, "duration_sector_2": None,
                             "duration_sector_3": None, "is_pit_out_lap": False})
        return rows

    monkeypatch.setattr(openf1, "get", api)
    parts = openf1.race_parts(2026, T0, live=True)
    parts.update(track=None, pit_loss_ref=None, rain_mm=None, race_utc=T0)
    return parts


def test_unfinished_lap_does_not_advance_live_timing_or_make_a_winner(raw_parts):
    race = build_live_race(2026, 1, raw_parts)
    assert race.live_lap == 5
    assert race.laps.LapNumber.max() == 5 and race.laps.Time.notna().all()
    assert not race.distance_known  # observed progress does not establish scheduled distance
    assert not race.events.Kind.eq("FLAG").any()
    assert not race.events.Text.str.contains(" wins", na=False).any()
    assert "Lap" not in raw_parts["radio"]  # the builder does not mutate the input
    assert race.radio.Lap.tolist() == [1]
    tower = timing_tower(race.laps, 5, race.retired, race.entrants, official=False)
    assert "race distance unknown" in explain.situation(race, tower, 5)


def test_confirmed_distance_is_independent_of_progress(raw_parts):
    race = build_live_race(2026, 1, raw_parts, scheduled_laps=58)
    assert race.distance_known and race.total_laps == 58 and race.live_lap == 5
    # Even reaching a scheduled lap does not prove a live session has finished.
    race = build_live_race(2026, 1, raw_parts, scheduled_laps=5)
    assert not race.events.Kind.eq("FLAG").any()


def test_radio_schema_is_present_even_without_clips(raw_parts):
    raw_parts["radio"] = raw_parts["radio"].iloc[:0]
    race = build_live_race(2026, 1, raw_parts)
    assert "Lap" in race.radio


def test_no_completed_lap_reports_zero_progress(raw_parts):
    raw_parts["laps"] = raw_parts["laps"].query("LapNumber == 6")
    race = build_live_race(2026, 1, raw_parts)
    assert race.live_lap == 0 and race.laps.empty
    assert not race.events.Kind.eq("FLAG").any()


def test_missing_race_control_does_not_establish_green_running(raw_parts):
    assert raw_parts["laps"].TrackStatus.eq("Unknown").all()
    assert build_live_race(2026, 1, raw_parts).clean_laps.empty


@pytest.mark.parametrize("is_live,expected", [(False, True), (True, False)])
def test_old_cache_schema_is_migrated_conservatively(is_live, expected):
    old = SimpleNamespace(is_live=is_live)
    assert app.compatible_race(old).distance_known is expected
    assert app.compatible_race(old) is old


def test_unknown_distance_disables_finish_dependent_plan(raw_parts):
    race = build_live_race(2026, 1, raw_parts)
    tower = timing_tower(race.laps, 5, race.retired, race.entrants, official=False)
    assert explain.plan(race, tower, 5, "VER", explain.StrategyContext(20, "reference", None)) == (None, None)


def test_legacy_live_instance_cannot_inherit_a_new_true_class_default(raw_parts):
    race = build_live_race(2026, 1, raw_parts)
    del race.distance_known
    assert race.distance_known is True  # new dataclass default, absent from the old instance
    assert app.compatible_race(race).distance_known is False


def test_raw_openf1_live_contract_renders_strategy_and_radio(monkeypatch, raw_parts):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    monkeypatch.setenv("OPENF1_API_KEY", "test-live-key")
    race = build_live_race(2026, 1, raw_parts)
    race.live_observed_at = pd.Timestamp.now(tz="UTC")
    session = {"year": 2026, "round": 1, "kind": "R", "race_utc_iso": str(T0), "scheduled_laps": None}
    live._live_buffer.clear()
    monkeypatch.setattr(app, "cached_race", lambda *args: race)
    monkeypatch.setattr(live, "active_live_session", lambda now=None: session)
    monkeypatch.setattr(live, "latest_live_race", lambda *args: race)
    page = AppTest.from_file(str(app.__file__), default_timeout=60)
    page.query_params.update(year="2026", round="1", view="Strategy", mode="replay")
    page.run()
    page.segmented_control(key="feed_mode").set_value("Live").run()
    assert not page.exception and page.slider(key="lap").value == 5
    assert any("Race distance is not confirmed" in message.value for message in page.info)
    markup = "".join(item.proto.body for item in page.get("html"))
    assert "no status received" in markup and " wins" not in markup
    page.selectbox(key="view_more").set_value("Radio").run()
    assert not page.exception
