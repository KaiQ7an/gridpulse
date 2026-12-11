"""Engineering analytics derived only from measured timing and telemetry.

Nothing here invents a sensor the public feeds don't publish: longitudinal g
is differentiated from the measured speed trace, phases come from measured
throttle/brake, and race/qualifying trends are fitted to measured lap times.
"""

import numpy as np
import pandas as pd

G = 9.80665
PHASES = ("Braking", "Mid-corner", "Traction", "Full throttle")


# ---------------------------------------------------------------- onboard


def delta_breakdown(aligned: pd.DataFrame) -> pd.DataFrame:
    """Split the lap-time delta into braking, mid-corner, traction and full-throttle phases.

    Each 5 m grid segment is classified from both drivers' measured inputs:
    braking if either car brakes, full throttle if both are at >=98%,
    traction if the reference car is accelerating, otherwise mid-corner.
    `Gain` > 0 means the reference driver gained time in that phase.
    """
    need = {"Distance", "Delta", "RefSpeed", "RefThrottle", "OtherThrottle", "RefBrake", "OtherBrake"}
    if not need <= set(aligned.columns) or len(aligned) < 3:
        return pd.DataFrame(columns=["Phase", "Gain", "Metres", "Share"])
    a = aligned.reset_index(drop=True)
    step = a["Delta"].diff().fillna(0.0).to_numpy()
    seg = a["Distance"].diff().fillna(0.0).to_numpy()
    brake = np.maximum(a["RefBrake"].astype(float), a["OtherBrake"].astype(float)) > 0.5
    full = np.minimum(a["RefThrottle"].astype(float), a["OtherThrottle"].astype(float)) >= 98
    accel = a["RefSpeed"].astype(float).diff().fillna(0.0) > 0.4
    phase = np.where(brake, "Braking", np.where(full, "Full throttle", np.where(accel, "Traction", "Mid-corner")))
    numeric = a[list(need)].apply(pd.to_numeric, errors="coerce")
    measured = np.isfinite(numeric).all(axis=1)
    valid = (measured & measured.shift(fill_value=False) & (seg > 0)).to_numpy()
    if not valid.any():
        return pd.DataFrame(columns=["Phase", "Gain", "Metres", "Share"])
    total_m = float(seg[valid].sum())
    rows = []
    for name in PHASES:
        mask = (phase == name) & valid
        rows.append({"Phase": name, "Gain": float(step[mask].sum()), "Metres": float(seg[mask].sum()),
                     "Share": float(seg[mask].sum()) / total_m})
    return pd.DataFrame(rows)


def _seconds(values: pd.Series) -> np.ndarray:
    if pd.api.types.is_timedelta64_dtype(values):
        return values.dt.total_seconds().to_numpy()
    return pd.to_numeric(values, errors="coerce").to_numpy(dtype=float)


def acceleration_trace(time: pd.Series, speed: pd.Series) -> pd.DataFrame:
    """Interval average dv/dt at the midpoint of each pair of valid speed samples."""
    t = _seconds(time)
    v = pd.to_numeric(speed, errors="coerce").to_numpy(dtype=float) / 3.6
    dt = np.diff(t)
    valid = (dt > 0) & (dt <= 1) & np.isfinite(v[:-1]) & np.isfinite(v[1:]) & (v[:-1] >= 0) & (v[1:] >= 0)
    accel = np.divide(np.diff(v), G * dt, out=np.full(len(dt), np.nan), where=valid)
    return pd.DataFrame({"Time": (t[1:] + t[:-1]) * 0.5, "G": accel})


def longitudinal_g(aligned: pd.DataFrame) -> pd.DataFrame:
    """Compare dv/dt for each lap on the common distance grid."""
    cols = ["Distance", "RefG", "OtherG"]
    if not {"Distance", "RefTime", "OtherTime", "RefSpeed", "OtherSpeed"} <= set(aligned):
        return pd.DataFrame(columns=cols)
    d = aligned["Distance"].to_numpy()
    return pd.DataFrame({"Distance": (d[1:] + d[:-1]) * 0.5, **{
        k + "G": acceleration_trace(aligned[k + "Time"], aligned[k + "Speed"]).G for k in ("Ref", "Other")
    }})


def g_summary(g: pd.DataFrame, prefix: str) -> dict:
    col = f"{prefix}G"
    if g.empty or col not in g or g[col].isna().all():
        return {"PeakBrake": np.nan, "PeakTraction": np.nan, "MeanBrake": np.nan}
    s = g[col]
    braking = s[s < -1.0]
    return {"PeakBrake": float(s.min()), "PeakTraction": float(s.max()),
            "MeanBrake": float(braking.mean()) if len(braking) else np.nan}


def gear_usage(telemetry: pd.DataFrame, max_gap: float = 1.0) -> pd.DataFrame:
    """Seconds spent in each gear over the lap (sample intervals over `max_gap` are not bridged)."""
    if not {"Time", "nGear"} <= set(telemetry.columns) or len(telemetry) < 2:
        return pd.DataFrame(columns=["Gear", "Seconds", "FullThrottle"])
    gear = pd.to_numeric(telemetry["nGear"], errors="coerce").to_numpy()[:-1]
    dt = np.diff(_seconds(telemetry["Time"]))
    ok = np.isin(gear, np.arange(1, 9)) & (dt > 0) & (dt <= max_gap)
    full = np.full(len(dt), np.nan)
    if "Throttle" in telemetry:
        throttle = pd.to_numeric(telemetry["Throttle"], errors="coerce").to_numpy()[:-1]
        known = np.isfinite(throttle)
        full[known] = dt[known] * (throttle[known] >= 98)
    frame = pd.DataFrame({"Gear": gear[ok].astype(int), "Seconds": dt[ok], "FullThrottle": full[ok]})
    return frame.groupby("Gear", as_index=False).sum(min_count=1)


def corner_min_gear(aligned: pd.DataFrame, corners: pd.DataFrame, window: float = 60.0) -> pd.DataFrame:
    """Lowest gear each driver selected within `window` metres of every corner apex."""
    cols = ["Corner", "Distance", "RefGear", "OtherGear"]
    if corners is None or corners.empty or "Distance" not in corners or not {"RefnGear", "OthernGear"} <= set(aligned.columns):
        return pd.DataFrame(columns=cols)
    rows = []
    for c in corners.dropna(subset=["Distance"]).itertuples():
        near = aligned[(aligned["Distance"] - c.Distance).abs() <= window]
        if near.empty:
            continue
        letter = getattr(c, "Letter", "") or ""
        rows.append({"Corner": f"T{int(c.Number)}{letter if isinstance(letter, str) else ''}",
                     "Distance": float(c.Distance),
                     "RefGear": int(near["RefnGear"].min()) if near["RefnGear"].notna().any() else np.nan,
                     "OtherGear": int(near["OthernGear"].min()) if near["OthernGear"].notna().any() else np.nan})
    return pd.DataFrame(rows, columns=cols)


# ---------------------------------------------------------------- race


def stint_fits(clean: pd.DataFrame, drivers: list[str], time_col: str = "LapTimeFuelCorr",
               min_laps: int = 4) -> pd.DataFrame:
    """Per driver and stint: least-squares slope (s per lap of tyre age) of fuel-corrected pace."""
    cols = ["Driver", "Stint", "Compound", "Laps", "Slope", "Intercept", "AgeMin", "AgeMax"]
    if clean.empty or not {"Driver", "TyreLife", time_col} <= set(clean.columns):
        return pd.DataFrame(columns=cols)
    rows = []
    sub = clean[clean["Driver"].isin(drivers)].dropna(subset=["TyreLife", time_col])
    key = ["Driver", "Stint"] if "Stint" in sub else ["Driver"]
    for group, d in sub.groupby(key):
        if len(d) < min_laps or d["TyreLife"].nunique() < 3:
            continue
        x = d["TyreLife"].astype(float).to_numpy()
        y = (d[time_col].dt.total_seconds() if pd.api.types.is_timedelta64_dtype(d[time_col]) else d[time_col]).astype(float).to_numpy()
        slope, intercept = np.polyfit(x, y, 1)
        group = group if isinstance(group, tuple) else (group,)
        rows.append({"Driver": group[0], "Stint": group[1] if len(group) > 1 else 1,
                     "Compound": str(d["Compound"].iloc[0]) if "Compound" in d else "",
                     "Laps": len(d), "Slope": float(slope), "Intercept": float(intercept),
                     "AgeMin": float(x.min()), "AgeMax": float(x.max())})
    return pd.DataFrame(rows, columns=cols)


# ---------------------------------------------------------------- qualifying


def track_evolution(laps: pd.DataFrame, push: float = 1.02) -> tuple[float | None, pd.DataFrame]:
    """Session-wide track evolution in seconds per 10 minutes.

    Uses each driver's push laps (within `push` of their own best) and removes
    the driver-to-driver pace offset (within-driver demeaning) before a single
    least-squares slope. Negative = the track got quicker.
    """
    cols = ["Driver", "Minute", "Residual", "LapTime"]
    if laps.empty or not {"Driver", "LapTime", "Minute"} <= set(laps.columns):
        return None, pd.DataFrame(columns=cols)
    valid = laps.dropna(subset=["Driver", "Minute", "LapTime"]).copy()
    valid = valid[np.isfinite(valid["Minute"]) & np.isfinite(valid["LapTime"]) & (valid["LapTime"] > 0)]
    for col, target in (("Deleted", False), ("IsAccurate", True), ("TrackStatus", "1")):
        if col in valid:
            valid = valid[valid[col].eq(target)]
    for col in ("PitInTime", "PitOutTime"):
        if col in valid:
            valid = valid[valid[col].isna()]
    groups = [c for c in ("Driver", "Part", "Compound") if c in valid]
    best = valid.groupby(groups, dropna=False)["LapTime"].transform("min")
    pushed = valid[valid["LapTime"] <= best * push].copy()
    count = pushed.groupby(groups, dropna=False)["LapTime"].transform("size")
    pushed = pushed[count >= 2].copy()
    if len(pushed) < 6 or pushed["Driver"].nunique() < 2:
        return None, pd.DataFrame(columns=cols)
    means = pushed.groupby(groups, dropna=False)[["Minute", "LapTime"]].transform("mean")
    pushed["x"] = pushed["Minute"] - means["Minute"]
    pushed["Residual"] = pushed["LapTime"] - means["LapTime"]
    denom = float((pushed["x"] ** 2).sum())
    if denom <= 0:
        return None, pd.DataFrame(columns=cols)
    slope = float((pushed["x"] * pushed["Residual"]).sum() / denom)
    return slope * 10.0, pushed[cols].reset_index(drop=True)


# ---------------------------------------------------------------- season


def saturday_sunday(season, min_races: int = 3) -> pd.DataFrame:
    """Per driver: median qualifying gap to teammate (s, negative = quicker) vs average places gained in Grands Prix."""
    cols = ["Driver", "FullName", "Team", "QualiGap", "Gained", "Races", "FinishRate", "Points"]
    results = season.results
    if results.empty or season.quali.empty:
        return pd.DataFrame(columns=cols)
    gp = results[results["Kind"] == "R"]
    gp = gp[~gp["Status"].str.fullmatch("DNS|Did not start|Withdrawn|Did not qualify", case=False, na=False)]
    gaps = {}
    for _, pair in season.quali.groupby(["Round", "Team"]):
        if len(pair) != 2 or pair.Driver.nunique() != 2:
            continue
        for stage in ("Q3", "Q2", "Q1"):
            times = pair[stage].to_numpy(dtype=float)
            if np.isfinite(times).all() and (times > 0).all():
                for driver, diff in zip(pair.Driver, times - times[::-1]):
                    gaps.setdefault(driver, []).append(diff)
                break
    rows = []
    for driver, d in gp.sort_values("Round").groupby("Driver"):
        finishes = d[d["Classified"] & d["Position"].notna() & (d["Grid"] > 0)]
        if len(d) < min_races or len(gaps.get(driver, [])) < min_races or finishes.empty:
            continue
        rows.append({"Driver": driver, "FullName": d.iloc[-1].FullName, "Team": d.iloc[-1].Team,
                     "QualiGap": float(np.median(gaps[driver])), "Gained": float((finishes.Grid - finishes.Position).mean()),
                     "Races": len(d), "FinishRate": float(d.Classified.mean()),
                     "Points": float(results.loc[results.Driver == driver, "Points"].sum())})
    return pd.DataFrame(rows, columns=cols)


def tyre_crossovers(fits: pd.DataFrame, latest: pd.DataFrame) -> pd.DataFrame:
    """Compare staying on the current set with a hypothetical age-one alternative.

    Flag estimates outside the observed age ranges of either stint.
    """
    rows = []
    for lap in latest.itertuples():
        same = fits[fits.Driver == lap.Driver]
        current = same[same.Stint == lap.Stint]
        if current.empty or pd.isna(lap.TyreLife) or not np.isfinite(lap.TyreLife):
            continue
        old = current.iloc[0]
        for fresh in same[same.Compound != old.Compound].itertuples():
            slope = old.Slope - fresh.Slope
            if abs(slope) < 1e-9:
                continue
            t = (fresh.Intercept + fresh.Slope - old.Intercept - old.Slope * lap.TyreLife) / slope
            if 0 <= t <= 10:
                observed = old.AgeMin <= lap.TyreLife + t <= old.AgeMax and fresh.AgeMin <= 1 + t <= fresh.AgeMax
                rows.append({"Driver": lap.Driver, "Current set": old.Compound, "Alternative": fresh.Compound,
                             "Reference stint": fresh.Stint, "Laps ahead": round(t, 1), "Extrapolated": not observed})
    return pd.DataFrame(rows)
