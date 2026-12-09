from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse import snapshots
from gridpulse.pitwall import app, live
from gridpulse.pitwall.data import build_live_race, live_slice

ZERO = pd.Timestamp("2026-12-09T08:00:00Z")


def snapshot(seconds, lap=12):
    return SimpleNamespace(live_observed_at=ZERO + pd.Timedelta(seconds=seconds),
                           live_lap=lap, messages=[f"message-{lap}"], radio=[f"radio-{lap}"],
                           laps=[lap], stops=[lap], weather=[lap], clean_laps=[lap])


def test_delay_selects_one_whole_snapshot_and_waits_without_history():
    buffer = live.LiveBuffer()
    old, new = snapshot(0), snapshot(30, 13)
    assert buffer.select(old, 30, ZERO) is None
    selected = buffer.select(new, 30, ZERO + pd.Timedelta(seconds=30))
    assert selected.live_lap == 12
    assert selected.messages == ["message-12"] and selected.radio == ["radio-12"]
    assert selected.laps == selected.stops == selected.weather == selected.clean_laps == [12]
    assert buffer.select(new, 0, ZERO + pd.Timedelta(seconds=30)).live_lap == 13
    assert buffer.select(new, 60, ZERO + pd.Timedelta(seconds=30)) is None


def test_duplicate_and_out_of_order_polls_do_not_retimestamp_future_data():
    buffer = live.LiveBuffer()
    old, new = snapshot(0), snapshot(30, 13)
    buffer.select(old, 0, ZERO)
    buffer.select(new, 0, ZERO + pd.Timedelta(seconds=30))
    assert buffer.select(old, 0, ZERO + pd.Timedelta(seconds=31)).live_lap == 13
    assert buffer.select(new, 30, ZERO + pd.Timedelta(seconds=59)).live_lap == 12
    assert buffer.select(new, 30, ZERO + pd.Timedelta(seconds=60)).live_lap == 13


def test_snapshots_are_isolated_from_producer_and_reader_mutations():
    buffer = live.LiveBuffer()
    original = snapshot(0)
    selected = buffer.select(original, 0, ZERO)
    original.messages.append("future")
    selected.radio.append("reader edit")
    again = buffer.select(original, 0, ZERO)
    assert again.messages == ["message-12"] and again.radio == ["radio-12"]


def test_retention_is_bounded_and_retains_maximum_delay():
    buffer = live.LiveBuffer()
    for second in range(0, 600, 10):
        latest = snapshot(second, second)
        buffer.select(latest, 0, ZERO + pd.Timedelta(seconds=second))
    assert len(buffer._snapshots) <= 32
    assert buffer.select(latest, 60, ZERO + pd.Timedelta(seconds=590)).live_lap == 530


def test_buffer_is_thread_safe_for_multiple_viewers():
    buffer = live.LiveBuffer()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: buffer.select(snapshot(0), 0, ZERO), range(24)))
    assert all(r.live_lap == 12 for r in results) and len(buffer._snapshots) == 1


@pytest.mark.parametrize("delay", [-1, 61])
def test_invalid_delays_are_rejected(delay):
    with pytest.raises(ValueError):
        live.LiveBuffer().select(snapshot(0), delay, ZERO)


def test_session_buffers_are_separate():
    live._live_buffer.clear()
    assert live._live_buffer(2026, 1, "Race", "start-a") is not live._live_buffer(2026, 1, "Sprint", "start-b")


def test_live_slider_buffers_then_renders_only_delayed_lap(monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    monkeypatch.setenv("OPENF1_API_KEY", "test-live-key")
    live._live_buffer.clear()
    parts = snapshots.load_race(2025, 14, "R")
    races = []
    for lap, second in ((12, 0), (13, 31)):
        race = build_live_race(2025, 14, live_slice(parts, lap), scheduled_laps=70, completed_lap=lap)
        race.live_observed_at = ZERO + pd.Timedelta(seconds=second)
        races.append(race)
    current = {"race": races[0], "now": ZERO}
    session = {"year": 2025, "round": 14, "kind": "R", "race_utc_iso": str(races[0].start_utc),
               "scheduled_laps": 70}
    monkeypatch.setattr(live, "active_live_session", lambda now=None: session)
    monkeypatch.setattr(live, "utc_now", lambda: current["now"])
    monkeypatch.setattr(live, "latest_live_race", lambda *args, **kwargs: current["race"])
    at = AppTest.from_file(str(Path(app.__file__)), default_timeout=90)
    at.query_params.update(year="2025", round="14", view="Gaps", mode="replay")
    at.run()
    at.segmented_control(key="feed_mode").set_value("Live").run()
    assert not at.exception and at.slider(key="lap").value == 12
    at.slider(key="live_delay").set_value(30).run()
    assert not at.exception and any("Buffering 30 s" in i.value for i in at.info)
    assert not at.get("plotly_chart") and not at.get("audio")
    assert not any(s.key == "lap" for s in at.slider)
    current.update(race=races[1], now=ZERO + pd.Timedelta(seconds=31))
    at.run()
    assert not at.exception and at.slider(key="lap").value == 12
    current["now"] = ZERO + pd.Timedelta(seconds=62)
    at.run()
    assert not at.exception and at.slider(key="lap").value == 13


@pytest.mark.parametrize("failure", ["ended", "changed", "poll failed"])
def test_fragment_never_falls_back_to_fresh_page_input_when_live_fails(monkeypatch, failure):
    monkeypatch.setenv("OPENF1_API_KEY", "test-live-key")
    parts = snapshots.load_race(2025, 14, "R")
    race = build_live_race(2025, 14, live_slice(parts, 13), scheduled_laps=70, completed_lap=13)
    session = {"year": 2025, "round": 15 if failure == "changed" else 14, "kind": "R",
               "race_utc_iso": str(race.start_utc), "scheduled_laps": 70}
    monkeypatch.setattr(live, "active_live_session", lambda: None if failure == "ended" else session)

    def failed_poll(*args, **kwargs):
        raise RuntimeError("sensitive provider details")

    monkeypatch.setattr(live, "latest_live_race", failed_poll)

    def fragment(race):
        import streamlit as st

        from gridpulse.pitwall.app import race_view

        st.session_state.update(speed="2×", playing=False, feed_mode="Live", timer=(False, 1.0, "Live"))
        race_view(race)

    at = AppTest.from_function(fragment, args=(race,)).run()
    assert not at.exception and not at.get("plotly_chart") and not at.get("audio")
    assert len(at.warning) + len(at.info) == 1
    assert all("sensitive" not in item.value for item in at.warning)


def test_missing_receipt_timestamp_is_not_backdated():
    race = snapshot(0)
    race.live_observed_at = None
    now = ZERO + pd.Timedelta(seconds=9)
    assert live.LiveBuffer().select(race, 5, now) is None
