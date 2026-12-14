import io

import numpy as np
import pandas as pd
from PIL import Image
from streamlit.testing.v1 import AppTest
from test_interactive_features import LapWeekend

from gridpulse.onboard.data import DriverLap, OnboardData
from gridpulse.onboard.duel import _live_gap, _visual_progress, build_track_duel, duel_player_html
from gridpulse.onboard.duel_gif import render_duel_gif
from gridpulse.pitwall import charts, quali_page
from gridpulse.quali.data import QualiData
from gridpulse.sources import openf1


def _circle_lap(driver: str, duration: float, color: str = "#3671C6") -> DriverLap:
    d = np.linspace(0, 3000, 121)
    angle = d / 3000 * 2 * np.pi
    tel = pd.DataFrame({
        "Distance": d,
        "Time": pd.to_timedelta(np.linspace(0, duration, 121), unit="s"),
        "Speed": np.full(121, 220.0),
        "Throttle": np.full(121, 100.0),
        "Brake": pd.Series([False] * 100 + [True] * 21, dtype="boolean"),
        "nGear": np.full(121, 6),
        "X": 1000 * np.cos(angle),
        "Y": 1000 * np.sin(angle),
        "Z": 50 * np.sin(angle),
    })
    return DriverLap(driver, "Team", pd.Timedelta(seconds=duration),
                     (pd.Timedelta(seconds=duration / 3),) * 3, "SOFT", 1, 1, tel, color)


def test_build_duel_player_and_gif_export():
    corners = pd.DataFrame({"Number": [1, 2], "Letter": ["", ""], "Angle": [0, 180],
                            "X": [0.0, 0.0], "Y": [1000.0, -1000.0], "Distance": [750.0, 2250.0]})
    data = OnboardData("2026 Test GP", "Qualifying", _circle_lap("VER", 80.0),
                       _circle_lap("NOR", 81.2, "#FF8000"), corners, 0.0)
    duel = build_track_duel(data, n_frames=40, display_names=("Max VERSTAPPEN", "Lando NORRIS"))
    assert duel is not None
    assert len(duel["times"]) == 40
    assert duel["gaps"][-1] > 1.0  # VER finished faster -> positive lead
    assert len(duel["world_track"]) > 20 and len(duel["world_track"][0]) == 3
    assert len(duel["ref"]["mx"]) == 40 and len(duel["ref"]["mz"]) == 40 and len(duel["ref"]["s"]) == 40
    assert len(duel["ref"]["heading"]) == 40 and np.ptp(duel["ref"]["mz"]) > 0
    assert len(duel["microsectors"]) == 28 and duel["zones"]
    assert all(z["type"] and z["driver"] in {"VER", "NOR"} for z in duel["zones"])
    step_spd = np.hypot(np.diff(duel["ref"]["mx"]), np.diff(duel["ref"]["my"])) / np.diff(duel["times"]) * 3.6
    assert np.diff(step_spd[:-1]).max() < 20  # smooth constant-speed lap must not surge or brake wildly
    html_doc = duel_player_html(duel, dark=True)
    assert "Max VERSTAPPEN" in html_doc and "requestAnimationFrame" in html_doc
    assert "3D Chase" in html_doc and "2D Chase" in html_doc and "Full Map" in html_doc
    assert "time gained" in html_doc and "time lost" in html_doc
    assert "0%" in html_doc
    gif_bytes = render_duel_gif(duel, max_frames=12)
    img = Image.open(io.BytesIO(gif_bytes))
    assert img.format == "GIF" and getattr(img, "n_frames", 1) == 12


def test_qualifying_model_uses_the_selected_laps_compound_and_number():
    ref = _circle_lap("LEC", 80)
    other = _circle_lap("ANT", 81)
    ref.racing_number = "16"
    other.compound = "INTERMEDIATE"
    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    data = OnboardData("Test GP", "Qualifying", ref, other, corners, 0.0)
    duel = build_track_duel(data, n_frames=40)
    assert (duel["ref"]["tyre"], duel["ref"]["tyre_color"], duel["ref"]["racing_number"]) == ("S", "#E62832", "16")
    assert duel["other"]["tyre"] == "I"
    assert duel["other"]["racing_number"] is None

    ref.compound = None
    assert build_track_duel(data, n_frames=40)["ref"]["tyre"] == "?"


def test_duel_preserves_historical_purples_on_laps_started_at_different_times(monkeypatch):
    from types import SimpleNamespace

    from gridpulse import snapshots
    from gridpulse.onboard.data import FastF1Weekend

    monkeypatch.setattr(snapshots, "offline", lambda: False)
    weekend = FastF1Weekend.__new__(FastF1Weekend)
    weekend._where = (2026, 20, "Q")
    weekend._openf1 = SimpleNamespace(laps=pd.DataFrame([
        {"name_acronym": "RUS", "lap_number": 21, "date_start": "2026-11-07T20:16:14.080Z",
         "segments_sector_2": [2049, 2051, 2051]},
        {"name_acronym": "NOR", "lap_number": 23, "date_start": "2026-11-07T17:17:25.586-03:00",
         "segments_sector_2": [2049, 2049, 2051]},
    ]))
    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    data = OnboardData("Test", "Qualifying", _circle_lap("NOR", 87.470), _circle_lap("RUS", 87.674),
                       corners, 0.0)
    data.ref.lap_number, data.other.lap_number = 23, 21
    weekend._enrich_timing_segments(data)
    duel = build_track_duel(data, n_frames=40)
    assert duel["ref"]["lap_start_utc"] == "20:17:25"
    assert duel["other"]["lap_start_utc"] == "20:16:14"
    assert duel["ref"]["timing_segments"][1][2] == duel["other"]["timing_segments"][1][2] == 2051
    assert duel["purple_holders"] == [{}, {2: 0}, {}]


def test_purple_ownership_uses_session_order_and_only_competes_within_a_loop():
    from gridpulse.mini_sectors import purple_holders

    splits = [20, 40, 30]
    early = (1000, splits, [[2051], [2051, 2049], []])
    late = (81000, splits, [[2048], [2051, 2051], []])
    assert purple_holders([early, late]) == [{}, {0: 1}, {}]
    assert purple_holders([late, early]) == [{}, {0: 0}, {}]
    assert purple_holders([early, late, (95000, splits, [[], [2051], []])])[1] == {0: 2}
    for uncertain in [None, float("nan"), 1000, 1001]:
        # Same start, missing clock or a change of order inside the sector.
        assert purple_holders([early, (uncertain, [20, 39, 30], [[], [2051], []])])[1] == {0: None}


def test_build_duel_rejects_missing_positions_and_keeps_minor_gap_caveat():
    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    ref = _circle_lap("VER", 80.0)
    broken = _circle_lap("NOR", 81.0)
    broken.telemetry["X"] = np.nan
    assert build_track_duel(OnboardData("2026 Test", "Qualifying", ref, broken, corners, 0.0)) is None

    minor_gap = _circle_lap("NOR", 81.0)
    minor_gap.timing_segments = ((2049, 2051), (), (None, 2050, 2048))
    minor_gap.telemetry.loc[10, "X"] = np.nan  # 1 interpolated coordinate should still animate with caveat
    duel = build_track_duel(OnboardData("2026 Test", "Qualifying", ref, minor_gap, corners, 0.0))
    assert duel is not None and duel["caveats"]
    assert duel["zones"] == [] and duel["microsectors"] == []
    assert duel["other"]["timing_segments"] == minor_gap.timing_segments

    desynced = _circle_lap("NOR", 81.0)
    desynced.telemetry["PositionOffsetS"] = 10.0  # 10 s GPS/telemetry offset flagged by comparison_issues
    duel_bad = build_track_duel(OnboardData("2026 Test", "Qualifying", ref, desynced, corners, 0.0))
    assert duel_bad is None  # No synchronized GPS line: do not substitute the shared road centre.


def test_identical_variable_speed_telemetry_has_zero_ghost_gap():
    t = np.linspace(0.0, 40.0, 201)
    speed = 190.0 + 110.0 * np.sin(2 * np.pi * t / 20.0)
    dist = np.concatenate(([0.0], np.cumsum(0.5 * (speed[:-1] + speed[1:]) / 3.6 * np.diff(t))))
    angle = dist / max(1.0, dist[-1]) * 2 * np.pi
    tel = pd.DataFrame({
        "Distance": dist,
        "Time": pd.to_timedelta(t, unit="s"),
        "Speed": speed,
        "Throttle": np.where(speed > 180.0, 100.0, 45.0),
        "Brake": pd.Series(speed < 120.0, dtype="boolean"),
        "nGear": np.clip((speed / 42).astype(int), 2, 8),
        "X": 1000 * np.cos(angle),
        "Y": 1000 * np.sin(angle),
        "Z": 40 * np.sin(angle),
    })
    lap_a = DriverLap("VER", "Red Bull", pd.Timedelta(seconds=40.0),
                      (pd.Timedelta(seconds=13.0), pd.Timedelta(seconds=13.0), pd.Timedelta(seconds=14.0)),
                      "SOFT", 1, 1, tel, "#3671C6")
    lap_b = DriverLap("PER", "Red Bull", pd.Timedelta(seconds=40.0),
                      (pd.Timedelta(seconds=13.0), pd.Timedelta(seconds=13.0), pd.Timedelta(seconds=14.0)),
                      "SOFT", 1, 2, tel.copy(), "#3671C6")
    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    duel = build_track_duel(OnboardData("2026 Test", "Qualifying", lap_a, lap_b, corners, 0.0), n_frames=120)
    assert duel is not None
    assert float(np.max(np.abs(duel["gaps"]))) == 0.0
    sep_m = np.hypot(np.subtract(duel["ref"]["mx"], duel["other"]["mx"]),
                     np.subtract(duel["ref"]["my"], duel["other"]["my"]))
    assert float(np.max(sep_m)) == 0.0


def test_duel_preserves_different_observed_driver_lines():
    ref = _circle_lap("VER", 80)
    other = _circle_lap("NOR", 80)
    angle = np.linspace(0, 2 * np.pi, len(other.telemetry))
    # An intentionally different, non-optimal GPS line at the same lap progress.
    offset = 6 * np.sin(2 * angle) ** 2
    other.telemetry["X"] += offset * np.cos(angle)
    other.telemetry["Y"] += offset * np.sin(angle)
    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    duel = build_track_duel(OnboardData("GPS lines", "Qualifying", ref, other, corners, 0))
    separation = np.hypot(np.subtract(duel["ref"]["mx"], duel["other"]["mx"]),
                          np.subtract(duel["ref"]["my"], duel["other"]["my"]))
    assert separation.max() > 2  # Shared-centreline rendering previously collapsed this to zero.
    ref_points = np.asarray(duel["ref"]["trajectory"]["points"])
    other_points = np.asarray(duel["other"]["trajectory"]["points"])
    assert not np.allclose(ref_points, other_points)
    assert len(duel["ref"]["trajectory"]["times"]) == len(ref.telemetry)


def test_gap_uses_displayed_positions_instead_of_previous_progress_model():
    times = np.linspace(0, 10, 101)
    track = [[0, 0, 0], [50, 0, 0], [100, 0, 0]]
    stations = [0, 50, 100]
    ref_progress = _visual_progress(times * 10, np.zeros(len(times)), track, stations, times * 8)
    other_progress = _visual_progress(times * 8, np.full(len(times), 2), track, stations, times * 10)
    gap = _live_gap(times, {"progress": ref_progress, "duration": 10},
                    {"progress": other_progress, "duration": 12.5})
    assert ref_progress[40] > other_progress[40]
    assert gap[40] > 0  # Reference is visually ahead; signed reference delta is therefore negative.
    assert gap[-1] == 2.5


def test_quali_progression_chart_plots_cutoffs_and_drivers():
    results = pd.DataFrame({
        "Position": [1, 2, 16],
        "Driver": ["VER", "NOR", "STR"],
        "Team": ["Red Bull", "McLaren", "Aston Martin"],
        "Q1": [84.5, 84.7, 85.4],
        "Q2": [84.1, 84.2, np.nan],
        "Q3": [83.6, 83.8, np.nan],
        "Out": ["", "", "Q1"],
    })
    fig = charts.quali_progression_chart(results, {"VER": "#3671C6", "NOR": "#FF8000", "STR": "#229971"}, ["VER", "NOR"])
    assert len(fig.data) == 3
    assert any("Q1 cut" in (a.text or "") for a in fig.layout.annotations)


def test_duel_view_and_quali_duel_selection_render_cleanly(monkeypatch):
    def render_duel_only(data):
        from gridpulse.pitwall import duel_view

        duel_view.render(data, ("Max VERSTAPPEN", "Sergio PEREZ"), key_prefix="t_duel")

    at = AppTest.from_function(render_duel_only, args=(LapWeekend().compare("VER", "PER", 10, 11),),
                               default_timeout=30).run()
    assert not at.exception
    at.button(key="t_duel_make_gif").click().run()
    assert not at.exception and len(at.get("download_button")) == 1

    q = QualiData(
        name="2026 Test GP", event_name="Test Grand Prix", session_name="Qualifying",
        year=2026, round_number=1, location="Testville", date=pd.Timestamp("2026-03-08"),
        source="OpenF1",
        results=pd.DataFrame({
            "Position": [1, 2], "Driver": ["VER", "PER"], "Team": ["Red Bull", "Red Bull"],
            "Q1": [84.5, 84.8], "Q2": [84.1, 84.4], "Q3": [83.7, 84.0], "Out": ["", ""],
        }),
        laps=pd.DataFrame({
            "Driver": ["VER", "PER"], "LapNumber": [10, 11], "LapTime": [83.7, 84.0],
            "S1": [27.0, 27.1], "S2": [28.0, 28.1], "S3": [28.7, 28.8],
            "Minute": [50.0, 51.0], "Deleted": [False, False], "Compound": ["SOFT", "SOFT"],
        }),
        team_colors={"VER": "#3671C6", "PER": "#3671C6"},
    )
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "0")
    monkeypatch.setattr(quali_page, "cached_races", lambda year: pd.DataFrame(
        [{"RoundNumber": 1, "EventName": "Test GP", "Location": "Testville", "EventFormat": "conventional"}]))
    monkeypatch.setattr(quali_page, "cached_quali", lambda *args: q)
    monkeypatch.setattr(quali_page, "_cached_duel_weekend", lambda *args: LapWeekend())
    monkeypatch.setattr(quali_page, "_cached_duel_compare", lambda weekend, key, a, b: weekend.compare(a, b))

    def render_quali():
        from gridpulse.pitwall import quali_page

        quali_page.render()

    q_at = AppTest.from_function(render_quali, default_timeout=60)
    q_at.session_state["q_year"] = 2026
    q_at.run()
    assert not q_at.exception
    assert q_at.selectbox(key="q_duel_a").value == "VER"
    assert q_at.selectbox(key="q_duel_b").value == "PER"
    assert q_at.session_state["selected_race"] == (2026, 1, "Q")
    assert any(c.key == "chart_progression" for c in q_at.get("plotly_chart"))
    q_at.button(key="q_duel_swap").click().run()
    assert not q_at.exception
    assert q_at.selectbox(key="q_duel_a").value == "PER"
    assert q_at.selectbox(key="q_duel_b").value == "VER"


def test_openf1_lap_telemetry_preserves_z_elevation(monkeypatch):
    def ts(sec: float) -> str:
        return (pd.Timestamp("2026-12-01T00:00:00Z") + pd.Timedelta(seconds=sec)).isoformat()

    car = [{"date": ts(t), "speed": 220, "throttle": 100, "brake": 0, "n_gear": 6, "drs": 0} for t in [0, 0.2, 0.4]]
    loc = [{"date": ts(t), "x": t * 100, "y": t * 20, "z": -150 + t * 30} for t in [0, 0.2, 0.4]]
    monkeypatch.setattr(openf1, "get", lambda endpoint, **kw: car if endpoint == "car_data" else loc)
    telemetry = openf1.lap_telemetry(1, 1, ts(0), 1)
    assert "Z" in telemetry.columns and telemetry["Z"].notna().all()


def test_build_duel_marks_missing_control_channels_unknown():
    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    ref = _circle_lap("VER", 80.0)
    partial = _circle_lap("NOR", 81.0)
    partial.telemetry = partial.telemetry.drop(columns=["Throttle", "Brake", "nGear"])
    duel = build_track_duel(OnboardData("2026 Test", "Qualifying", ref, partial, corners, 0.0), n_frames=40)
    assert duel is not None
    assert duel["ref"]["has_throttle"] and duel["ref"]["has_brake"] and duel["ref"]["has_gear"]
    assert not duel["other"]["has_throttle"] and not duel["other"]["has_brake"] and not duel["other"]["has_gear"]


def test_inferred_timing_plane_aligns_packet_endpoints_and_keeps_lateral_lines():
    from gridpulse.onboard.duel import _align_lap_gates, _observed_trajectory

    ref, other = _circle_lap("HAD", 80), _circle_lap("ANT", 80.12)
    # GPS packets arrive on either side of the timing line at different elapsed times.
    ref.telemetry = ref.telemetry.iloc[1:-1].copy()
    other.telemetry = other.telemetry.iloc[2:-2].copy()
    other.telemetry["X"] += 2
    a, b = _observed_trajectory(ref, 0, 1), _observed_trajectory(other, 0, 1)
    original = np.column_stack([b["x"], b["y"]])[30].copy()
    tangent = np.array([a["x"][1]-a["x"][0], a["y"][1]-a["y"][0]])
    tangent /= np.linalg.norm(tangent)
    end_tangent = np.array([a["x"][-1]-a["x"][-2], a["y"][-1]-a["y"][-2]])
    end_tangent /= np.linalg.norm(end_tangent)
    forward = tangent + end_tangent
    forward /= np.linalg.norm(forward)
    gate = _align_lap_gates((a, b), 1)
    assert gate is not None
    for line in (a, b):
        xy = np.column_stack([line["x"], line["y"]])
        assert abs((xy[0] - gate) @ forward) < 1e-6
        assert abs((xy[-1] - gate) @ forward) < 1e-6
        assert line["time"][0] == 0
        assert line["time"][-1] == line["motion_time"][-1]
    assert np.min(np.linalg.norm(np.column_stack([b["x"], b["y"]]) - original, axis=1)) < 1e-9
    assert np.linalg.norm([a["x"][0] - b["x"][0], a["y"][0] - b["y"][0]]) > 1


def test_evolution_focus_retains_slow_laps_and_full_range_restores_them():
    laps = pd.DataFrame({"Driver": ["HAD"] * 30, "LapTime": [84 + i / 30 for i in range(29)] + [89.5],
                         "Minute": range(30), "Deleted": False})
    focused = charts.quali_evolution_chart(laps, {"HAD": "#2288ff"}, ["HAD"])
    full = charts.quali_evolution_chart(laps, {"HAD": "#2288ff"}, ["HAD"], full_range=True)
    assert sum(len(t.x) for t in focused.data) == 30
    assert sum(len(t.x) for t in full.data) == 30
    assert focused.layout.yaxis.range[0] < 87
    assert full.layout.yaxis.range[0] > 89.5
    assert focused.layout.legend.y > 1 and focused.layout.margin.t >= 75


def test_sector_subset_uses_session_fastest_as_baseline():
    ideal = pd.DataFrame({"Driver": ["HAD", "PER"], "S1": [20, 19], "S2": [30, 31], "S3": [25, 26]})
    fig = charts.sector_gaps_chart(ideal, ["HAD"])
    assert list(fig.data[0].z[0]) == [1, 0, 0]
    assert list(fig.data[0].text[0]) == ["+1.000", "fastest<br>30.000", "fastest<br>25.000"]
    assert list(fig.data[0].customdata[0]) == ["20.000 s (+1.000)", "30.000 s (fastest)", "25.000 s (fastest)"]
