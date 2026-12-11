"""Usable lap summaries and recovery even when a spatial comparison is withheld."""

from io import StringIO

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_interactive_features import LapWeekend

from gridpulse.pitwall import onboard_page


def page_for(monkeypatch, weekend):
    monkeypatch.setattr(onboard_page, "cached_races", lambda year: pd.DataFrame(
        [{"RoundNumber": 1, "EventName": "Test GP"}]))
    monkeypatch.setattr(onboard_page, "cached_weekend", lambda *args: weekend)
    # A fresh fake session on each test must not share Streamlit's cached comparison.
    monkeypatch.setattr(onboard_page, "cached_compare", lambda weekend, key, *args, **kw: weekend.compare(*args))
    page = AppTest.from_string("from gridpulse.pitwall.onboard_page import render\nrender()", default_timeout=30)
    page.query_params.update(year="2025", round="1", session="R", drivers="VER,PER")
    return page


@pytest.mark.parametrize("gaps", [False, True])
def test_summary_and_lap_switch_are_available_with_or_without_spatial_alignment(monkeypatch, gaps):
    weekend = LapWeekend()
    compare = weekend.compare

    def with_gaps(*args):
        data = compare(*args)
        if gaps:
            data.ref.telemetry = data.ref.telemetry.drop(index=range(30, 40))
        data.other.tyre_life = float("nan")
        return data

    weekend.compare = with_gaps
    page = page_for(monkeypatch, weekend).run()
    assert not page.exception
    text = "".join(h.proto.body for h in page.get("html"))
    assert "Lap time difference" in text and "Level" in text
    assert "tyre age unavailable" in text and "nan laps" not in text
    assert len(page.get("download_button")) == 1
    if gaps:
        assert not any(c.key == "ob_map" for c in page.get("plotly_chart"))
    page.button(key="ob_choose_laps").click().run()
    assert not page.exception
    assert page.selectbox(key="ob_ref_lap").value is None
    assert page.selectbox(key="ob_other_lap").value is None
    page.selectbox(key="ob_other_lap").set_value(12).run()
    assert not page.exception and page.query_params["lap_b"] == "12"
    text = "".join(h.proto.body for h in page.get("html"))
    assert "2.000 s" in text and "Max Verstappen · L10 faster" in text
    assert "by " in text and " s (" in text
    page.button(key="ob_swap").click().run()
    assert not page.exception
    assert page.selectbox(key="ob_a").value == "PER" and page.selectbox(key="ob_b").value == "VER"
    assert page.selectbox(key="ob_ref_lap").value == 12 and page.selectbox(key="ob_other_lap").value is None


def test_failed_telemetry_can_be_retried_without_changing_the_selection(monkeypatch):
    weekend = LapWeekend()
    compare = weekend.compare
    attempts = []

    def transient(*args):
        attempts.append(args)
        if len(attempts) == 1:
            raise ValueError("Temporary telemetry outage")
        return compare(*args)

    weekend.compare = transient
    page = page_for(monkeypatch, weekend).run()
    assert any("Temporary telemetry outage" in w.value for w in page.warning)
    page.button(key="ob_retry").click().run()
    assert not page.exception and len(attempts) == 2 and attempts[0] == attempts[1]
    assert any(c.key == "ob_tel" for c in page.get("plotly_chart"))


def test_export_keeps_sample_timing_and_unknown_controls_without_mutating_data():
    data = LapWeekend().compare("VER", "VER", 10, 12)
    data.ref.telemetry.loc[10, "Speed"] = float("nan")
    data.ref.telemetry = data.ref.telemetry.drop(columns="Brake")
    original = data.ref.telemetry.copy(deep=True)
    csv = pd.read_csv(StringIO(onboard_page.telemetry_export(data)))
    ref = csv[csv.Role == "Reference"]
    other = csv[csv.Role == "Comparison"]
    assert len(csv) == len(data.ref.telemetry) + len(data.other.telemetry)
    assert ref.Lap.eq(10).all() and other.Lap.eq(12).all()
    assert ref.Brake.isna().all() and pd.isna(ref.iloc[10].Speed)
    assert ref.ElapsedSeconds.iloc[-1] == 120 and other.ElapsedSeconds.iloc[-1] == 122
    assert csv.Driver.eq("VER").all() and csv.Source.eq(data.source).all()
    pd.testing.assert_frame_equal(data.ref.telemetry, original)


def test_2026_onboard_renders_energy_overlay_toggle(monkeypatch):
    weekend = LapWeekend()
    page = page_for(monkeypatch, weekend)
    page.query_params["year"] = "2026"
    page.run()
    assert not page.exception
    toggle = page.toggle(key="ob_energy_overlay")
    assert toggle.value is True
    toggle.set_value(False).run()
    assert not page.exception and page.toggle(key="ob_energy_overlay").value is False
    assert page.session_state["selected_race"] == (2026, 1, "R")
    assert any(b.proto.label == "Race replay" for b in page.get("link_button"))
    page.selectbox(key="ob_session").set_value("Q").run()
    assert not page.exception
    assert page.session_state["selected_race"] == (2026, 1, "Q")
    assert any(b.proto.label == "Qualifying board" for b in page.get("link_button"))
