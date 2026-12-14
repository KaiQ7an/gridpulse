"""Unit tests for engineer analytics and wet-weather duel flags."""

import numpy as np
import pandas as pd

from gridpulse import engineering
from gridpulse.onboard.data import DriverLap, OnboardData
from gridpulse.onboard.duel import build_track_duel, sector_benchmarks_from_laps


def test_delta_breakdown_sums_to_total_lap_delta():
    dist = np.arange(0.0, 505.0, 5.0)
    n = len(dist)
    ref_t = dist / 50.0
    oth_t = ref_t + np.linspace(0.0, 0.42, n)
    aligned = pd.DataFrame({
        "Distance": dist,
        "RefTime": ref_t,
        "OtherTime": oth_t,
        "Delta": oth_t - ref_t,
        "RefSpeed": np.where(dist < 120, 260 - dist, np.where(dist < 220, 130.0, 130 + (dist - 220) * 0.5)),
        "OtherSpeed": np.where(dist < 120, 258 - dist, np.where(dist < 220, 128.0, 128 + (dist - 220) * 0.5)),
        "RefThrottle": np.where(dist < 120, 0.0, np.where(dist < 220, 45.0, np.where(dist < 340, 82.0, 100.0))),
        "OtherThrottle": np.where(dist < 120, 0.0, np.where(dist < 220, 42.0, np.where(dist < 340, 80.0, 100.0))),
        "RefBrake": np.where((dist >= 20) & (dist < 110), 1.0, 0.0),
        "OtherBrake": np.where((dist >= 15) & (dist < 115), 1.0, 0.0),
        "RefnGear": np.where(dist < 220, 3.0, 7.0),
        "OthernGear": np.where(dist < 220, 2.0, 7.0),
    })
    bd = engineering.delta_breakdown(aligned)
    assert list(bd["Phase"]) == ["Braking", "Mid-corner", "Traction", "Full throttle"]
    assert abs(bd["Gain"].sum() - 0.42) < 1e-6
    assert abs(bd["Share"].sum() - 1.0) < 1e-6

    g = engineering.longitudinal_g(aligned)
    summary = engineering.g_summary(g, "Ref")
    assert summary["PeakBrake"] < -1.0
    assert summary["PeakTraction"] > 0.2

    corners = pd.DataFrame([{"Number": 1, "Letter": "", "Distance": 150.0}])
    cg = engineering.corner_min_gear(aligned, corners)
    assert int(cg.iloc[0]["RefGear"]) == 3 and int(cg.iloc[0]["OtherGear"]) == 2


def test_gear_usage_stint_fits_and_track_evolution():
    tel = pd.DataFrame({
        "Time": pd.to_timedelta([0.0, 0.5, 1.0, 1.5, 2.0], unit="s"),
        "nGear": [3, 3, 4, 5, 5],
    })
    gears = engineering.gear_usage(tel)
    by_g = dict(zip(gears["Gear"], gears["Seconds"]))
    assert abs(by_g[3] - 1.0) < 1e-6 and abs(by_g[4] - 0.5) < 1e-6 and abs(by_g[5] - 0.5) < 1e-6

    clean = pd.DataFrame({
        "Driver": ["VER"] * 6,
        "Stint": [1] * 6,
        "Compound": ["MEDIUM"] * 6,
        "TyreLife": [2, 3, 4, 5, 6, 7],
        "LapTimeFuelCorr": [90.2, 90.3, 90.4, 90.5, 90.6, 90.7],
    })
    fits = engineering.stint_fits(clean, ["VER"])
    assert len(fits) == 1 and abs(fits.iloc[0]["Slope"] - 0.10) < 1e-4

    laps = pd.DataFrame({
        "Driver": ["VER", "VER", "VER", "NOR", "NOR", "NOR"],
        "Minute": [10.0, 30.0, 50.0, 12.0, 32.0, 52.0],
        "LapTime": [85.0, 84.6, 84.2, 85.4, 85.0, 84.6],
        "Deleted": [False] * 6,
    })
    evo, _ = engineering.track_evolution(laps)
    assert evo is not None and abs(evo - (-0.20)) < 1e-3


def test_duel_wet_flag_enables_on_intermediate_tyres_or_rain_sensor():
    angles = np.linspace(0, 2 * np.pi, 120)
    t = np.linspace(0, 80.0, 120)

    def make_lap(code: str, compound: str) -> DriverLap:
        tel = pd.DataFrame({
            "Time": pd.to_timedelta(t, unit="s"),
            "Distance": np.linspace(0, 4800.0, len(t)),
            "Speed": np.full(len(t), 216.0),
            "Throttle": np.full(len(t), 100.0),
            "Brake": np.zeros(len(t), dtype=bool),
            "nGear": np.full(len(t), 7),
            "X": 760.0 * np.cos(angles),
            "Y": 760.0 * np.sin(angles),
        })
        return DriverLap(code, "Mercedes", pd.Timedelta(seconds=80.0),
                         (pd.Timedelta(seconds=26), pd.Timedelta(seconds=27), pd.Timedelta(seconds=27)),
                         compound, 2.0, 5, tel, "#00D7B6")

    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    dry_data = OnboardData("Test GP", "Qualifying", make_lap("RUS", "SOFT"), make_lap("ANT", "SOFT"), corners, 0.0)
    assert build_track_duel(dry_data, n_frames=40)["wet"] is False
    assert build_track_duel(dry_data, n_frames=40, wet=True, weather_note="Rain in Q3")["wet"] is True

    inter_data = OnboardData("Test GP", "Qualifying", make_lap("RUS", "INTERMEDIATE"), make_lap("ANT", "SOFT"), corners, 0.0)
    inter_duel = build_track_duel(inter_data, n_frames=40)
    assert inter_duel["wet"] is True
    assert "Wet / Intermediate" in inter_duel["weather_note"]


def test_sector_benchmarks_purple_green_yellow():
    t = np.linspace(0, 80, 161)
    angles = np.linspace(0, 2 * np.pi, len(t))
    tel = pd.DataFrame({
        "Time": pd.to_timedelta(t, unit="s"),
        "Distance": np.linspace(0, 4800.0, len(t)),
        "Speed": np.full(len(t), 216.0),
        "Throttle": np.full(len(t), 100.0),
        "Brake": np.zeros(len(t), dtype=bool),
        "nGear": np.full(len(t), 7),
        "X": 760.0 * np.cos(angles),
        "Y": 760.0 * np.sin(angles),
    })
    ref = DriverLap("HAD", "Red Bull", pd.Timedelta(seconds=80.0),
                    (pd.Timedelta(seconds=25.800), pd.Timedelta(seconds=27.150), pd.Timedelta(seconds=27.050)),
                    "SOFT", 2.0, 18, tel, "#3671C6")
    other = DriverLap("ANT", "Mercedes", pd.Timedelta(seconds=80.2),
                      (pd.Timedelta(seconds=25.920), pd.Timedelta(seconds=26.950), pd.Timedelta(seconds=27.330)),
                      "SOFT", 2.0, 19, tel, "#00D7B6")
    corners = pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"])
    data = OnboardData("2026 Test GP", "Qualifying", ref, other, corners, 0.0)

    session_laps = pd.DataFrame([
        # VER holds overall S3 fastest (26.900); HAD holds overall S1 fastest (25.800); ANT holds overall S2 fastest (26.950)
        {"Driver": "VER", "S1": 25.850, "S2": 27.010, "S3": 26.900, "Part": "Q3", "Deleted": False},
        {"Driver": "HAD", "S1": 25.950, "S2": 27.080, "S3": 27.050, "Part": "Q3", "Deleted": False},
        {"Driver": "HAD", "S1": 25.800, "S2": 27.150, "S3": 27.050, "Part": "Q3", "Deleted": False},
        {"Driver": "ANT", "S1": 25.920, "S2": 27.120, "S3": 27.180, "Part": "Q3", "Deleted": False},
        {"Driver": "ANT", "S1": 25.920, "S2": 26.950, "S3": 27.330, "Part": "Q3", "Deleted": False},
    ])
    bench = sector_benchmarks_from_laps(session_laps, "HAD", "ANT", part="Q3")
    duel = build_track_duel(data, n_frames=40, sector_benchmarks=bench)

    # HAD: S1 overall fastest (purple), S2 slower than own Q3 PB 27.080 (yellow), S3 matches own PB 27.050 (green)
    assert duel["ref"]["sector_colors"] == ["purple", "yellow", "green"]
    # ANT: S1 matches own PB 25.920 (green), S2 overall fastest (purple), S3 slower than own PB 27.180 (yellow)
    assert duel["other"]["sector_colors"] == ["green", "purple", "yellow"]


def test_measured_acceleration_and_gear_intervals_preserve_gaps_and_peaks():
    tel = pd.DataFrame({"Time": [0., .2, .4, 2., 2.2], "Speed": [0, 36, 72, 120, 120],
                        "nGear": [1, 1, 2, 3, 3], "Throttle": [100, 90, 100, np.nan, 100]})
    accel = engineering.acceleration_trace(tel.Time, tel.Speed)
    assert accel.G.iloc[0] > 5 and pd.isna(accel.G.iloc[2])
    gears = engineering.gear_usage(tel).set_index("Gear")
    assert np.isclose(gears.loc[1, "FullThrottle"], .2)
    assert pd.isna(gears.loc[3, "FullThrottle"])


def test_missing_stage_benchmark_never_assigns_a_session_or_opponent_colour():
    from gridpulse.onboard.duel import _classify_sector_colors
    laps = pd.DataFrame([dict(Driver="A", Part="Q1", S1=30, S2=31, S3=32)])
    assert sector_benchmarks_from_laps(laps, "A", "B", part="Q3") is None
    assert _classify_sector_colors([30.0]*3, [31.0]*3)[0] == [None]*3


def test_fresh_tyre_crossover_reports_extrapolation_from_measured_stints():
    fits = pd.DataFrame([
        dict(Driver="A", Stint=1, Compound="HARD", Intercept=90, Slope=.20, AgeMin=2, AgeMax=7),
        dict(Driver="A", Stint=2, Compound="SOFT", Intercept=90, Slope=.10, AgeMin=1, AgeMax=5),
    ])
    current = pd.DataFrame([dict(Driver="A", Stint=2, TyreLife=5)])
    row = engineering.tyre_crossovers(fits, current).iloc[0]
    assert row["Laps ahead"] == 3 and row["Extrapolated"]


def test_load_quali_minisectors_and_duel_delta_chart(monkeypatch, tmp_path):
    from gridpulse import snapshots
    from gridpulse.onboard.charts import quali_duel_delta_chart, track_map
    from gridpulse.onboard.compare import align, minisectors
    from gridpulse.quali.data import QualiData, load_quali_minisectors
    from gridpulse.sources import openf1

    monkeypatch.setattr(snapshots, "offline", lambda: False)
    monkeypatch.setattr(openf1, "CACHE", tmp_path / "cache")

    def fake_get(endpoint, **params):
        if endpoint == "sessions":
            return [{"session_key": 77, "session_name": "Qualifying", "date_start": "2026-12-05T14:00:00Z"}]
        if endpoint == "drivers":
            return [{"driver_number": 6, "name_acronym": "HAD"}, {"driver_number": 12, "name_acronym": "ANT"}]
        if endpoint == "laps":
            return [
                {"driver_number": 6, "lap_number": 11, "lap_duration": 84.0,
                 "date_start": "2026-12-05T14:55:00Z",
                 "duration_sector_1": 17.1, "duration_sector_2": 36.0, "duration_sector_3": 30.9,
                 "segments_sector_1": [2049, 2051, 2049],
                 "segments_sector_2": [2049, 2051, 2049, 2049],
                 "segments_sector_3": [2051, 2051, 2048]},
                {"driver_number": 12, "lap_number": 19, "lap_duration": 84.2,
                 "duration_sector_1": 17.2, "duration_sector_2": 35.9, "duration_sector_3": 31.1,
                 "segments_sector_1": [2048, 2049, 2048],
                 "segments_sector_2": [2051, 2049, 2049, 2049],
                 "segments_sector_3": [2049, 2048, 2048]},
            ]
        return []

    monkeypatch.setattr(openf1, "get", fake_get)
    q = QualiData(
        "2026 Abu Dhabi Grand Prix", "Abu Dhabi Grand Prix", "Qualifying", 2026, 23, "Yas Marina",
        pd.Timestamp("2026-12-05T14:00:00Z"), "OpenF1",
        pd.DataFrame({"Position": [1, 2], "Driver": ["HAD", "ANT"], "Q1": [85.0, 85.1], "Q2": [84.5, 84.6],
                      "Q3": [84.0, 84.2], "Out": ["", ""]}),
        pd.DataFrame({"Driver": ["HAD", "ANT"], "LapNumber": [11, 19], "LapTime": [84.0, 84.2],
                      "S1": [17.1, 17.2], "S2": [36.0, 35.9], "S3": [30.9, 31.1],
                      "Minute": [55.0, 56.0], "Deleted": [False, False], "Part": ["Q3", "Q3"]}),
        {"HAD": "#3671C6", "ANT": "#00D7B6"},
    )
    ms = load_quali_minisectors(q, "Q", stage="Q3")
    assert list(ms["Driver"]) == ["HAD", "ANT"]
    assert ms.at[0, "LapStartUTC"] == "14:55:00"
    assert pd.isna(ms.at[1, "LapStartUTC"])
    assert int(ms.loc[ms["Driver"] == "HAD", "PurpleCount"].iloc[0]) == 4
    assert int(ms.loc[ms["Driver"] == "ANT", "PurpleCount"].iloc[0]) == 1

    t = np.linspace(0, 80, 161)
    angles = np.linspace(0, 2 * np.pi, len(t))
    tel = pd.DataFrame({
        "Time": pd.to_timedelta(t, unit="s"),
        "Distance": np.linspace(0, 5000.0, len(t)),
        "Speed": 220.0 + 40.0 * np.sin(angles),
        "Throttle": np.full(len(t), 100.0),
        "Brake": np.zeros(len(t), dtype=bool),
        "nGear": np.full(len(t), 7),
        "X": 800.0 * np.cos(angles),
        "Y": 800.0 * np.sin(angles),
    })
    ref = DriverLap("HAD", "Red Bull", pd.Timedelta(seconds=80.0),
                    (pd.Timedelta(seconds=26), pd.Timedelta(seconds=27), pd.Timedelta(seconds=27)),
                    "SOFT", 2.0, 11, tel, "#3671C6")
    other = DriverLap("ANT", "Mercedes", pd.Timedelta(seconds=80.2),
                      (pd.Timedelta(seconds=26.1), pd.Timedelta(seconds=26.9), pd.Timedelta(seconds=27.2)),
                      "SOFT", 2.0, 19, tel, "#00D7B6")
    data = OnboardData("2026 Test GP", "Qualifying", ref, other,
                       pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"]), 0.0)
    aligned = align(ref.telemetry, other.telemetry)
    fig_delta = quali_duel_delta_chart(data, aligned, [1650.0, 3350.0])
    fig_map = track_map(data, minisectors(aligned, n=25), sector_marks=[1650.0, 3350.0], height=455)
    assert len(fig_delta.data) >= 4
    assert len(fig_map.data) >= 2
