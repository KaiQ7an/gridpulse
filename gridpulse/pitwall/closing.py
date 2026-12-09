"""Conservative lap-end closing trends, using only laps known at the replay cursor."""

import math

import numpy as np
import pandas as pd

COLUMNS = ["Driver", "Ahead", "Gap", "ClosingPerLap", "LapsToOneSecond"]
REQUIRED = {"Driver", "LapNumber", "Time", "LapTime", "TrackStatus", "PitInTime", "PitOutTime"}


def closing_trends(laps: pd.DataFrame, tower: pd.DataFrame, lap: int,
                   focus: list[str], window: int = 3) -> pd.DataFrame:
    """Measure adjacent lead-lap cars over consecutive clean green laps.

    Positive ClosingPerLap means the following car is gaining. LapsToOneSecond
    is a constant-rate illustration, not an overtake or DRS prediction.
    Missing timing, pit visits, neutralisations and order changes suppress a pair.
    """
    empty = pd.DataFrame(columns=COLUMNS)
    if window < 1:
        raise ValueError("window must be at least one lap")
    if lap <= window or not REQUIRED.issubset(laps.columns) or tower.empty:
        return empty
    # Bound the input before inspecting quality: future records cannot affect a result.
    known = laps[laps["LapNumber"].between(lap - window, lap)].copy()
    if known.empty:
        return empty
    order = tower.sort_values("Pos")
    rows = []
    for ahead, follower in zip(order.iloc[:-1].itertuples(), order.iloc[1:].itertuples()):
        if follower.Driver not in focus or ahead.Out or follower.Out:
            continue
        if ahead.LapsDown != 0 or follower.LapsDown != 0:
            continue
        pair = known[known["Driver"].isin([ahead.Driver, follower.Driver])]
        expected = pd.Index(range(lap - window, lap + 1))
        samples = []
        for driver in (ahead.Driver, follower.Driver):
            mine = pair[pair["Driver"] == driver].set_index("LapNumber").sort_index()
            if mine.index.has_duplicates or not mine.index.equals(expected):
                break
            valid = (mine["Time"].notna() & mine["LapTime"].notna()
                     & mine["TrackStatus"].eq("1")
                     & mine["PitInTime"].isna() & mine["PitOutTime"].isna())
            if "IsAccurate" in mine:
                valid &= mine["IsAccurate"].eq(True)
            if "Deleted" in mine:
                valid &= ~mine["Deleted"].eq(True)
            if not valid.fillna(False).all():
                break
            samples.append(mine["Time"].dt.total_seconds().to_numpy())
        if len(samples) != 2:
            continue
        gaps = samples[1] - samples[0]
        # No extrapolation across a pass, corrupt timestamp or reconstructed lap.
        if not np.isfinite(gaps).all() or (gaps <= 0).any():
            continue
        if any((np.diff(times) <= 0).any() for times in samples):
            continue
        closing = float((gaps[0] - gaps[-1]) / window)
        gap = float(gaps[-1])
        horizon = 0 if gap <= 1 else math.ceil((gap - 1) / closing) if closing > 0.01 else None
        rows.append({"Driver": follower.Driver, "Ahead": ahead.Driver, "Gap": gap,
                     "ClosingPerLap": closing, "LapsToOneSecond": horizon})
    return pd.DataFrame(rows, columns=COLUMNS)
