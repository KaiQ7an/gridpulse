"""Next-lap neutralisation risk from earlier GPs, plus conditional tyre crossover clocks."""

import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from gridpulse import snapshots
from gridpulse.pitwall.events import lap_status

REPORT = Path(__file__).with_name("conditions.json")


def observation(weather, clock):
    if weather is None or weather.empty or pd.isna(clock):
        return None, None
    rows = weather[weather.Time.le(clock) & weather.Time.ge(clock - pd.Timedelta(minutes=3))]
    if rows.empty:
        return None, None
    row = rows.sort_values("Time").iloc[-1]
    rain = row.get("Rainfall")
    temp = row.get("TrackTemp")
    return (None if pd.isna(rain) else bool(rain), None if pd.isna(temp) else float(temp))


def features(lap, total, rain, temp):
    phase = min(2, 3 * lap // total)
    return (
        phase,
        ("unknown" if rain is None else "rain" if rain else "dry"),
        ("unknown" if temp is None else "cool" if temp < 25 else "hot" if temp >= 40 else "mild"),
    )


def samples(data):
    laps = data["laps"]
    flags = lap_status(laps)
    times = laps.groupby("LapNumber").Time.min()
    for lap in range(1, data["total_laps"]):
        following = flags.get(lap + 1)
        if flags.get(lap) != "Green" or following in (None, "Unknown"):
            continue
        rain, temp = observation(data["weather"], times.get(lap))
        yield (
            features(lap, data["total_laps"], rain, temp),
            (1 if following == "Safety car" else 2 if following == "VSC" else 0),
        )


def counts(records, year):
    table = Counter()
    for r in records:
        if r["year"] >= year:
            continue
        for phase, rain, temp, outcome, n in r["cells"]:
            for name, val in [("all", 0), ("phase", phase), ("rain", rain), ("temp", temp), ("track", r["key"])]:
                table[name, val, outcome] += n
    return table


def estimate(table, key, inputs):
    def group(name, val):
        return np.array([table[name, val, i] for i in range(3)], float)

    overall = group("all", 0)
    if not overall.sum():
        return None
    baseline = overall / overall.sum()
    forecasts = []
    for name, val in zip(("phase", "rain", "temp", "track"), (*inputs, key)):
        if val is None or val == "unknown":
            continue
        cell = group(name, val)
        forecasts.append((cell + 100 * baseline) / (cell.sum() + 100))
    return np.mean(forecasts, axis=0), baseline, int(overall.sum()), int(group("track", key).sum())


def crossover(left, loss, arrival, duration, wet_gain, dry_loss):
    """Time relative to staying on the starting tyre. Wet window starts on step arrival."""
    if not (
        1 <= arrival <= left
        and 1 <= duration <= left - arrival + 1
        and np.isfinite([loss, wet_gain, dry_loss]).all()
        and min(loss, wet_gain, dry_loss) >= 0
    ):
        raise ValueError("Invalid crossover scenario")
    end = arrival + duration
    laps = np.arange(1, left + 1)
    per_lap = np.where((laps >= arrival) & (laps < end), -wet_gain, dry_loss)
    rows = [((), 0.0)]
    for first in sorted({1, max(1, arrival - 1), arrival, arrival + 1}):
        if first >= min(end - 1, left):
            continue
        rows.append(((first,), float(loss + per_lap[first:].sum())))
        if end <= left:
            rows.append(((first, end - 1), float(2 * loss + per_lap[first : end - 1].sum())))
    return sorted(rows, key=lambda r: r[1])


def build():
    records = []
    scores = []
    for year, size in [(2023, 22), (2024, 24), (2025, 24), (2026, 23)]:
        table = counts(records, year)
        errors = []
        for rnd in range(1, size + 1):
            data = snapshots.load_race(year, rnd, "R")
            cells = Counter()
            for inputs, outcome in samples(data):
                cells[(*inputs, outcome)] += 1
                prediction = estimate(table, data["circuit_key"], inputs)
                if prediction:
                    risk, baseline, *_ = prediction
                    errors.append(
                        [
                            outcome != 0,
                            (risk[1:].sum() - (outcome != 0)) ** 2,
                            (baseline[1:].sum() - (outcome != 0)) ** 2,
                        ]
                    )
            records.append(dict(year=year, key=data["circuit_key"], cells=[[*k, n] for k, n in cells.items()]))
        if errors:
            outcomes, model, base = np.asarray(errors).T
            scores.append(
                dict(
                    year=year,
                    n=len(errors),
                    events=int(outcomes.sum()),
                    brier=float(model.mean()),
                    baseline=float(base.mean()),
                )
            )
    REPORT.write_text(json.dumps(dict(records=records, scores=scores), allow_nan=False) + "\n")


if __name__ == "__main__":
    build()
