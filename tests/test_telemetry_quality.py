
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_interactive_features import LapWeekend

from gridpulse.onboard.quality import comparison_issues
from gridpulse.pitwall import onboard_page
from gridpulse.sources import openf1


def timestamp(second):
    return (pd.Timestamp("2026-12-01T00:00:00Z") + pd.Timedelta(seconds=second)).isoformat()


@pytest.mark.parametrize("positions,issues", [([0], True), ([10, 11], True), ([0, 0.2, 0.4, 0.6], False)])
def test_position_tolerance_and_duplicate_car_samples_keep_controls(monkeypatch, positions, issues):
    car = [{"date": timestamp(t), "speed": 200, "throttle": 100, "brake": 0, "n_gear": 7, "drs": 0}
           for t in [0, 0.2, 0.2, 0.4, 0.6]]
    loc = [{"date": timestamp(t), "x": t * 100, "y": 10} for t in positions]
    monkeypatch.setattr(openf1, "get", lambda endpoint, **kw: car if endpoint == "car_data" else loc)
    telemetry = openf1.lap_telemetry(1, 1, timestamp(0), 1)
    assert len(telemetry) == 4 and not telemetry.Time.duplicated().any()
    assert bool(comparison_issues(telemetry)) is issues


def test_quality_fallback_renders_available_traces_without_spatial_conclusions(monkeypatch):
    weekend = LapWeekend()
    original = weekend.compare

    def compare(*args):
        data = original(*args)
        data.ref.telemetry = data.ref.telemetry.drop(index=range(30, 40)).reset_index(drop=True)
        return data

    weekend.compare = compare
    monkeypatch.setattr(onboard_page, "cached_races", lambda year: pd.DataFrame(
        [{"RoundNumber": 1, "EventName": "Test GP"}]))
    monkeypatch.setattr(onboard_page, "cached_weekend", lambda *args: weekend)
    page = AppTest.from_string("from gridpulse.pitwall.onboard_page import render\nrender()", default_timeout=30)
    page.query_params.update(year="2026", round="1", session="R", drivers="VER,PER")
    page.run()
    assert any("Showing official sectors" in w.value for w in page.warning)
    assert any(c.key == "ob_tel_raw" for c in page.get("plotly_chart"))
    assert not any(c.key == "ob_map" for c in page.get("plotly_chart"))
    markup = "".join(h.proto.body for h in page.get("html"))
    assert "Sector 1" in markup and "quicker than" in markup


def test_raw_figure_shows_sectors_and_export_drops_empty_drs():
    from io import StringIO

    from gridpulse.onboard.charts import raw_telemetry_figure

    data = LapWeekend().compare("VER", "VER", 10, 12)
    data.ref.telemetry["DRS"] = float("nan")
    data.other.telemetry["DRS"] = float("nan")
    raw = raw_telemetry_figure(data)
    assert any("S1 | S2" in (a.text or "") for a in raw.layout.annotations)
    exported = pd.read_csv(StringIO(onboard_page.telemetry_export(data)))
    assert "DRS" not in exported.columns


def test_load_session_converts_auth_prompt_or_error_to_timing_unavailable(monkeypatch):
    from types import SimpleNamespace

    import fastf1
    from fastf1.exceptions import F1AuthError

    from gridpulse import session

    def fake_load(**_kwargs):
        try:
            input("F1 account email: ")
        except EOFError as exc:
            raise F1AuthError("No F1 account credentials entered.") from exc

    fake_session = SimpleNamespace(event={"EventName": "Test GP"}, name="Qualifying", load=fake_load)
    monkeypatch.setattr(session, "enable_cache", lambda: None)
    monkeypatch.setattr(fastf1, "get_session", lambda *args: fake_session)
    monkeypatch.delenv("F1_USERNAME", raising=False)
    monkeypatch.delenv("F1_PASSWORD", raising=False)
    with pytest.raises(session.TimingUnavailable, match="Test GP"):
        session.load_session(2026, 23, "Q", telemetry=True)
