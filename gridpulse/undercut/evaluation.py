"""Offline replay diagnostics. Outcomes select cases, never the pace fit."""

import json
from pathlib import Path
from time import perf_counter

import numpy as np

from gridpulse.pitwall.data import load_race
from gridpulse.undercut.analysis import pit_loss_now
from gridpulse.undercut.calibration import adjust, fit_temperature
from gridpulse.undercut.simulation import Car, Conditions, simulate
from gridpulse.undercut.window import DRY, backtest, fit_tyre_model

REPORT = Path(__file__).with_name("evaluation.json")


def scores(values):
    a = np.asarray(values)
    return dict(n=len(a), mae=float(abs(a).mean()), rmse=float(np.sqrt((a * a).mean())))


def calibration(samples):
    rows = []
    for i in range(5):
        group = [(p, y) for p, y in samples if min(4, int(p * 5)) == i]
        if group:
            p, y = np.array(group).T
            rows.append(
                dict(bin=f"{20 * i}–{20 * i + 20}%", n=len(p), predicted=float(p.mean()), actual=float(y.mean()))
            )
    return rows


def evaluate(year, rounds, temperature=None):
    pace, naive, stops, split, cases, times = [], [], [], [], [], []
    for rnd in range(1, rounds + 1):
        race = load_race(year, rnd)
        window = backtest(race)
        stops.extend(window.Error)
        split.extend(window.EvenSplitError)
        # Test the next clean lap at fixed five-lap checkpoints, against last clean time.
        for lap in range(10, race.total_laps, 5):
            known = race.clean_through(lap)
            model = fit_tyre_model(known)
            if model is None:
                continue
            last = known[known.LapNumber == lap].set_index("Driver")
            for row in race.clean_laps[race.clean_laps.LapNumber == lap + 1].itertuples():
                d = row.Driver
                if d not in last.index or d not in model.base or row.Compound not in DRY:
                    continue
                prev = last.loc[d]
                if prev.Stint != row.Stint or prev.Compound != row.Compound:
                    continue
                pred = model.lap_time(d, prev.Compound, prev.TyreLife + 1) + model.trend * (lap + 1)
                pace.append(pred - row.LapTime)
                naive.append(prev.LapTime - row.LapTime)
        for b in race.battles.itertuples():
            lap = int(b.Lap) - 1
            end = int(b.RivalStopLap) + 1
            if b.GapBefore <= 0 or any(race.lap_status.get(k) != "Green" for k in range(lap, end + 1)):
                continue
            model = fit_tyre_model(race.clean_through(lap))
            if model is None:
                continue
            current = race.laps[race.laps.LapNumber == lap].set_index("Driver")
            cars = []
            for d in (b.Rival, b.FirstStop):
                actual = race.stops[(race.stops.Driver == d) & race.stops.Lap.between(lap + 1, end)]
                if len(actual) != 1 or d not in current.index or d not in model.base:
                    break
                r = current.loc[d]
                tyre = actual.To.iloc[0]
                if r.Compound not in DRY or tyre not in DRY or not np.isfinite(r.TyreLife):
                    break
                cars.append(Car(d, r.Compound, r.TyreLife, tyre))
            if len(cars) != 2:
                continue
            loss, _ = pit_loss_now(race.stops_through(lap), "Green", race.pit_loss_ref)
            start = perf_counter()
            margin = simulate(
                model,
                *cars,
                b.GapBefore,
                end - lap - 1,
                (1,),
                end - lap,
                Conditions(loss=loss or 21.0),
                seed=len(cases),
            )[1]
            times.append((perf_counter() - start) * 1000)
            cases.append((float((margin > 0).mean()), int(b.GapAfter < 0)))
        print(year, rnd, len(cases), flush=True)
    if temperature is None:
        temperature = fit_temperature(cases)
    raw, outcomes = np.asarray(cases).T
    adjusted = adjust(raw, temperature)
    return dict(
        year=year,
        rounds=rounds,
        temperature=temperature,
        adjusted_brier=float(np.mean((adjusted - outcomes) ** 2)),
        adjusted_bins=calibration(list(zip(adjusted, outcomes))),
        original_top_bin_adjusted=float(adjusted[raw >= 0.8].mean()) if (raw >= 0.8).any() else None,
        pace=scores(pace),
        last=scores(naive),
        pit=scores(stops),
        split=scores(split),
        battles=len(cases),
        brier=float(np.mean([(p - y) ** 2 for p, y in cases])),
        calibration=calibration(cases),
        p95=float(np.percentile(times, 95)),
    )


if __name__ == "__main__":
    training = evaluate(2024, 24)
    reports = [training, evaluate(2025, 24, training["temperature"]), evaluate(2026, 23, training["temperature"])]
    REPORT.write_text(json.dumps(reports, indent=2, allow_nan=False) + "\n")
