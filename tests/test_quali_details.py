import json

import pandas as pd
from streamlit.testing.v1 import AppTest
from test_interactive_features import LapWeekend

from gridpulse import snapshots
from gridpulse.pitwall.quali_page import duel_selection
from gridpulse.quali.data import QualiData, enrich_cached_phases, lap_part, phase_windows
from gridpulse.sources import openf1


def example():
    return QualiData("2026 Test", "Test", "Qualifying", 2026, 1, "Test", pd.Timestamp("2026-01-01T12:00Z"),
                     "OpenF1", pd.DataFrame({"Driver": ["VER", "PER"], "Q1": [82., 84.],
                                            "Q2": [81., 84.], "Q3": [80., None]}),
                     pd.DataFrame({"Driver": ["VER", "VER"], "LapNumber": [1, 2], "LapTime": [82., 80.],
                                   "Minute": [3., 41.], "Part": ["Q1", "Q3"]}), {})


def test_phase_intervals_preserve_red_flag_pauses_and_ignore_duplicate_starts():
    events = pd.DataFrame({"Minute": [0, 0.01, 18, 25, 31, 38, 47, 54, 67],
                           "Status": ["Started", "Started", "Finished", "Started", "Aborted", "Started",
                                      "Finished", "Started", "Finished"]})
    assert phase_windows(events) == [
        {"part": "Q1", "start": 0., "end": 18.}, {"part": "Q2", "start": 25., "end": 31.},
        {"part": "Q2", "start": 38., "end": 47.}, {"part": "Q3", "start": 54., "end": 67.}]
    assert phase_windows(events.iloc[:-1])[-1]["part"] == "Q2"  # Do not invent an unfinished part's end.
    partial = pd.DataFrame({"Minute": [25., 40.], "Status": ["SESSION STARTED", "SESSION FINISHED"], "Phase": [2, 2]})
    assert phase_windows(partial) == [{"part": "Q2", "start": 25., "end": 40.}]


def test_lap_part_requires_matching_time_or_an_unambiguous_classified_best():
    q = example()
    assert lap_part(q, "VER", 2, 80.) == "Q3"
    assert lap_part(q, "VER", 99, 81.) == "Q2"
    assert lap_part(q, "PER", 99, 84.) is None  # Same best time in Q1 and Q2.
    assert lap_part(q, "VER", 1, 80.) == "Q3"  # Different sources can number the selected lap differently.
    assert lap_part(q, "MISSING", 1, 80.) is None


def test_cached_stage_upgrade_never_fetches_network_and_snapshots_keep_intervals(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setattr(openf1, "CACHE", cache)
    monkeypatch.setattr(openf1, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    (cache / "sessions").mkdir(parents=True)
    (cache / "race_control").mkdir()
    (cache / "sessions" / "local.json").write_text(json.dumps([
        {"session_key": 12, "session_name": "Qualifying", "date_start": "2026-01-01T12:00:00Z"}]))
    import hashlib
    key = hashlib.sha1(json.dumps(["race_control", {"session_key": 12}], sort_keys=True).encode()).hexdigest()[:16]
    (cache / "race_control" / f"{key}.json").write_text(json.dumps([
        {"date": "2026-01-01T12:00:00Z", "message": "SESSION STARTED", "qualifying_phase": 1},
        {"date": "2026-01-01T12:18:00Z", "message": "SESSION FINISHED", "qualifying_phase": 1}]))
    q = example()
    q.laps = q.laps.drop(columns="Part")
    upgraded = enrich_cached_phases(q, "Q")
    assert upgraded.phase_windows == [{"part": "Q1", "start": 0., "end": 18.}]
    assert upgraded.laps.Part.iloc[0] == "Q1" and pd.isna(upgraded.laps.Part.iloc[1])
    legacy = example()
    legacy.source = "F1 live timing"
    legacy.laps = legacy.laps.drop(columns="Part")
    assert enrich_cached_phases(legacy, "Q").phase_windows == []
    assert legacy.laps.Part.isna().all()  # Unknown FastF1 clock offsets cannot reuse UTC control timing.
    monkeypatch.setattr(snapshots, "SNAPSHOT_DIR", tmp_path / "saved")
    snapshots.save_quali(q, "Q")
    assert snapshots.load_quali(2026, 1, "Q").phase_windows == upgraded.phase_windows


def test_row_links_apply_once_and_preserve_direct_selection():
    state = {}
    order = ["HAD", "ANT", "VER"]
    assert duel_selection(order, (2026, 23, "Q"), state, ["HAD", "VER"]) == ("HAD", "VER")
    state["q_duel_b"] = "ANT"
    assert duel_selection(order, (2026, 23, "Q"), state, ["HAD", "VER"]) == ("HAD", "ANT")
    assert duel_selection(order, (2026, 23, "Q"), state, ["VER", "HAD"]) == ("VER", "HAD")
    assert duel_selection(order, (2026, 23, "Q"), state, ["<script>", "BAD"]) == ("VER", "HAD")
    assert duel_selection(order, (2025, 1, "Q"), state, []) == ("HAD", "ANT")


def test_gps_missing_duel_keeps_time_and_available_controls():
    data = LapWeekend().compare("VER", "PER", 10, 11)
    data.other.telemetry["X"] = float("nan")
    data.other.telemetry = data.other.telemetry.drop(columns=["Throttle"])

    def render(value):
        from gridpulse.pitwall.duel_view import render
        render(value, ("Verstappen", "Perez"), key_prefix="fallback", parts=("Q3", "Q2"))

    app = AppTest.from_function(render, args=(data,), default_timeout=30).run()
    assert not app.exception
    assert any("do not imply track position" in item.value for item in app.info)
    assert any("Q3" in item.value for item in app.caption)
    assert len(app.get("plotly_chart")) == 1
    spec = json.loads(app.get("plotly_chart")[0].proto.spec)
    assert len(spec["data"]) == 7  # One missing channel stays absent.
    assert spec["layout"]["hovermode"] == "x unified"


def test_evolution_marks_actual_running_windows_and_includes_lap_context():
    from gridpulse.pitwall.charts import quali_evolution_chart
    q = example()
    windows = [{"part": "Q1", "start": 0., "end": 18.},
               {"part": "Q2", "start": 25., "end": 31.},
               {"part": "Q2", "start": 38., "end": 47.},
               {"part": "Q3", "start": 54., "end": 67.}]
    q.laps["Deleted"] = False
    fig = quali_evolution_chart(q.laps, {}, ["VER"], phase_windows=windows)
    assert [(s.x0, s.x1) for s in fig.layout.shapes] == [(0., 18.), (25., 31.), (38., 47.), (54., 67.)]
    assert [a.text for a in fig.layout.annotations] == ["Q1", "Q2", "Q3"]
    assert all(a.yref == "paper" and a.y > 1 and a.yanchor == "bottom" for a in fig.layout.annotations)
    assert fig.layout.legend.y > max(a.y for a in fig.layout.annotations)
    assert "Q3" in fig.data[1].text[1] and "L2" in fig.data[1].text[1]


def test_fastf1_stage_windows_use_the_same_elapsed_clock_as_laps(monkeypatch):
    from types import SimpleNamespace

    from gridpulse.quali import data

    seconds = lambda values: pd.to_timedelta(values, unit="s")
    session = SimpleNamespace(
        date=pd.Timestamp("2026-01-01T12:00Z"), event={"EventName": "Test", "Location": "Test"},
        results=pd.DataFrame({"Position": [1], "Abbreviation": ["VER"], "TeamName": ["Team"],
                              "TeamColor": ["2288ff"], "Q1": seconds([82]), "Q2": seconds([81]), "Q3": seconds([80])}),
        laps=pd.DataFrame({"Driver": ["VER"], "LapNumber": [5], "LapTime": seconds([81]),
                           "Sector1Time": seconds([27]), "Sector2Time": seconds([27]), "Sector3Time": seconds([27]),
                           "Time": seconds([74*60]), "Deleted": [False], "Compound": ["SOFT"]}),
        session_status=pd.DataFrame({"Time": seconds([45*60, 63*60, 70*60, 85*60]),
                                     "Status": ["Started", "Finished", "Started", "Finished"]}))
    monkeypatch.setattr(data, "load_session", lambda *args: session)
    q = data._from_fastf1(2026, 1, "Q")
    assert q.phase_windows[0]["start"] == 45
    assert q.laps.Part.iloc[0] == "Q2"
