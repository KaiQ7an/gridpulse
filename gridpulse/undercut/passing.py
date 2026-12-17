"""Circuit-specific passing sensitivity from earlier seasons' close dry lap crossings."""

import json
from pathlib import Path

import numpy as np

from gridpulse import snapshots
from gridpulse.undercut.window import DRY

PROFILE = Path(__file__).with_name("passing.json")
BASE = 0.65
PRIOR = 150


def exchanges(laps):
    """Count adjacent gaps up to 1s followed by a reversal on the next clean lap.

    Pair before filtering so a pitting car cannot create an artificial neighbour.
    Both drivers must cross both times under green on the same stint.
    """
    data = laps.sort_values(["LapNumber", "Time"]).copy()
    data["seconds"] = data.Time.dt.total_seconds()
    green = data.TrackStatus.astype(str).eq("1").groupby(data.LapNumber).transform("all")
    data["valid"] = (
        green
        & data.LapNumber.gt(1)
        & data.Compound.isin(DRY)
        & data.PitInTime.isna()
        & data.PitOutTime.isna()
        & data.IsAccurate.fillna(False)
    )
    ahead = data.groupby("LapNumber")[["Driver", "seconds", "valid", "Stint"]].shift()
    next_lap = data.set_index(["LapNumber", "Driver"])
    next_index = data.LapNumber + 1

    def following(drivers):
        return next_lap.reindex(list(zip(next_index, drivers))).reset_index(drop=True)

    leader = following(ahead.Driver)
    chaser = following(data.Driver)
    data = data.reset_index(drop=True)
    ahead = ahead.reset_index(drop=True)
    gap = data.seconds - ahead.seconds
    valid = (
        gap.gt(0)
        & gap.le(1)
        & data.valid
        & ahead.valid.eq(True)
        & leader.valid.eq(True)
        & chaser.valid.eq(True)
        & leader.Stint.eq(ahead.Stint)
        & chaser.Stint.eq(data.Stint)
        & leader.seconds.notna()
        & chaser.seconds.notna()
    )
    return int(valid.sum()), int((valid & chaser.seconds.lt(leader.seconds)).sum())


def estimate(history, year, key):
    past = [r for r in history if r["year"] < year]
    local = [r for r in past if r["key"] == key and key is not None]
    n = sum(r["n"] for r in local)
    flips = sum(r["flips"] for r in local)
    rate = sum(r["flips"] for r in past) / max(1, sum(r["n"] for r in past))
    ease = BASE
    if n and rate:
        pooled = (flips + PRIOR * rate) / (n + PRIOR)
        ease = float(np.clip(BASE * pooled / rate, 0.15, 0.95))
    return dict(n=n, flips=flips, global_rate=rate, ease=ease, years=[r["year"] for r in local if r["n"]])


def build():
    rows = []
    for year, count in [(2023, 22), (2024, 24), (2025, 24), (2026, 23)]:
        for rnd in range(1, count + 1):
            data = snapshots.load_race(year, rnd, "R")
            n, flips = exchanges(data["laps"])
            rows.append(dict(year=year, key=data["circuit_key"], location=data["location"], n=n, flips=flips))
    PROFILE.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    build()
