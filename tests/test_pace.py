import pandas as pd
import pytest

from gridpulse.stints.pace import (
    MIN_LAPS_FOR_FIT,
    add_fuel_corrected_time,
    add_track_corrected_time,
    add_trend_corrected_time,
    separate_track_evolution,
    stint_degradation,
)


def make_stint(driver="AAA", stint=1, start_lap=2, n=10, base=80.0, deg=0.1, compound="MEDIUM"):
    tyre_life = list(range(1, n + 1))
    return pd.DataFrame(
        {
            "Driver": driver,
            "Team": "Team",
            "LapNumber": list(range(start_lap, start_lap + n)),
            "Stint": stint,
            "Compound": compound,
            "TyreLife": tyre_life,
            "LapTime": [base + deg * t for t in tyre_life],
        }
    )


def test_fuel_correction_is_zero_on_last_lap():
    laps = make_stint(start_lap=1, n=5)
    out = add_fuel_corrected_time(laps, total_laps=5, fuel_effect=0.06)
    last = out[out["LapNumber"] == 5].iloc[0]
    first = out[out["LapNumber"] == 1].iloc[0]
    assert last["LapTimeFuelCorr"] == pytest.approx(last["LapTime"])
    assert first["LapTime"] - first["LapTimeFuelCorr"] == pytest.approx(4 * 0.06)


def test_degradation_slope_recovers_known_rate():
    laps = pd.concat([make_stint(stint=1, deg=0.05), make_stint(stint=2, start_lap=20, deg=0.12, compound="HARD")])
    deg = stint_degradation(laps, time_col="LapTime").set_index("Stint")
    assert deg.loc[1, "DegPerLap"] == pytest.approx(0.05, abs=1e-3)
    assert deg.loc[2, "DegPerLap"] == pytest.approx(0.12, abs=1e-3)
    assert deg.loc[2, "Compound"] == "HARD"


def test_short_stints_are_skipped():
    laps = make_stint(n=MIN_LAPS_FOR_FIT - 1)
    assert stint_degradation(laps, time_col="LapTime").empty


def test_trend_correction_recovers_wear_under_strong_track_evolution():
    # Track evolution + fuel makes every car 0.12 s/lap quicker while tyre wears +0.08 s/lap.
    laps = make_stint(start_lap=2, n=12, deg=0.08)
    laps["LapTime"] = laps["LapTime"] - 0.12 * laps["LapNumber"]
    fuel_only = stint_degradation(add_fuel_corrected_time(laps, total_laps=20, fuel_effect=0.06))
    trend_adj = stint_degradation(add_trend_corrected_time(laps, total_laps=20, trend=-0.12),
                                  time_col="LapTimeTrendCorr")
    assert fuel_only.iloc[0]["DegPerLap"] < 0.05  # understates wear without track evolution
    assert trend_adj.iloc[0]["DegPerLap"] == pytest.approx(0.08, abs=1e-3)


def test_separate_track_evolution_recovers_nonlinear_rubbering_in_and_wear():
    # Six cars with staggered pit stops (laps 12..22), Medium -> Hard.
    # True wear: Medium +0.090 s/lap, Hard +0.045 s/lap.
    # True lap state: -0.060 s/lap fuel burn PLUS rapid early green-track rubbering-in (-0.055 s/lap extra).
    rows = []
    stop_laps = [12, 14, 16, 18, 20, 22]
    for idx, stop in enumerate(stop_laps):
        drv = f"D{idx}"
        base = 82.0 + 0.25 * idx
        for lap in range(2, 39):
            if lap == stop or lap == stop + 1:
                continue  # in/out laps dropped by clean_race_laps
            stint = 1 if lap < stop else 2
            cmp_name = "MEDIUM" if stint == 1 else "HARD"
            offset = 0.0 if cmp_name == "MEDIUM" else 0.35
            age = (lap - 1) if stint == 1 else (lap - stop)
            wear = 0.090 if cmp_name == "MEDIUM" else 0.045
            # Non-linear early track evolution + linear fuel burn:
            track_and_fuel = -0.105 * lap + 1.4 * (0.85 ** lap)
            rows.append(
                {
                    "Driver": drv,
                    "Team": f"T{idx // 2}",
                    "LapNumber": lap,
                    "Stint": stint,
                    "Compound": cmp_name,
                    "TyreLife": float(age),
                    "LapTime": base + offset + wear * age + track_and_fuel,
                }
            )
    clean = pd.DataFrame(rows)
    fit = separate_track_evolution(clean, fuel_effect=0.06, validate=True)
    assert fit.identifiable
    assert fit.compound_wear["MEDIUM"] == pytest.approx(0.090, abs=0.004)
    assert fit.compound_wear["HARD"] == pytest.approx(0.045, abs=0.004)
    assert fit.track_evolution < -0.035  # detects strong rubbering-in beyond 0.060 fuel burn
    assert fit.overlapping_laps >= 20
    assert fit.cv_rmse_separated is not None and fit.cv_rmse_fuel_only is not None
    assert fit.cv_rmse_separated < fit.cv_rmse_fuel_only * 0.5

    # Track-corrected per-stint slopes recover pure wear even on early green-track stints!
    corr = add_track_corrected_time(clean, fit, total_laps=40)
    stint_deg = stint_degradation(corr, time_col="LapTimeTrackCorr")
    med_slopes = stint_deg[stint_deg["Compound"] == "MEDIUM"]["DegPerLap"]
    hard_slopes = stint_deg[stint_deg["Compound"] == "HARD"]["DegPerLap"]
    assert med_slopes.median() == pytest.approx(0.090, abs=0.005)
    assert hard_slopes.median() == pytest.approx(0.045, abs=0.005)


def test_lockstep_pit_stops_report_unidentifiable_rather_than_guessing():
    # Every car starts on Medium and pits on the exact same lap 18 under Safety Car -> zero same-lap age spread.
    rows = []
    for idx in range(6):
        drv = f"L{idx}"
        for lap in range(2, 35):
            if lap in (18, 19):
                continue
            stint = 1 if lap < 18 else 2
            cmp_name = "MEDIUM" if stint == 1 else "HARD"
            age = (lap - 1) if stint == 1 else (lap - 18)
            rows.append(
                {
                    "Driver": drv,
                    "Team": "Team",
                    "LapNumber": lap,
                    "Stint": stint,
                    "Compound": cmp_name,
                    "TyreLife": float(age),
                    "LapTime": 80.0 + 0.2 * idx + 0.07 * age - 0.09 * lap,
                }
            )
    fit = separate_track_evolution(pd.DataFrame(rows))
    assert not fit.identifiable
    assert fit.overlapping_laps == 0
    assert fit.compound_wear == {}
