"""Compare two drivers' laps along the track, metre by metre.

Inputs are FastF1 lap telemetry frames (Distance in metres, Time since the
start of the lap, Speed, Throttle, Brake, nGear, X, Y). Both laps are put on
one distance grid so their times, speeds and inputs can be compared at the
same point on track.
"""

import numpy as np
import pandas as pd

# Bound the two floating-point search buffers to about 2 MiB per batch (or
# one search window if wider), independently of the number of telemetry rows.
_PROJECTION_CANDIDATES = 131_072


def to_seconds(time) -> np.ndarray:
    """Convert a timedelta Series or numeric time sequence into float64 seconds."""
    if pd.api.types.is_timedelta64_dtype(time):
        return time.dt.total_seconds().to_numpy(dtype=float)
    return pd.to_numeric(time, errors="coerce").to_numpy(dtype=float)


_seconds = to_seconds


def project_onto(ref: pd.DataFrame, other: pd.DataFrame, window: float = 0.08) -> np.ndarray:
    """Where along `ref`'s lap each `other` sample is, found by position on track.

    Each car's Distance is integrated from its own speed trace, so it drifts by
    tens of metres over a lap. At a slow corner that's half a second of fake
    gap. Matching each of `other`'s X/Y points to the nearest point of `ref`'s
    path (searching near where it should be, so hairpins that pass close to
    another part of the track can't confuse it) gives both laps one distance
    scale.
    """
    ref_d = ref["Distance"].to_numpy(dtype=float)
    path_d = np.arange(0.0, ref_d.max(), 1.0)  # densify ref's path to 1 m
    path_x = np.interp(path_d, ref_d, ref["X"].astype(float))
    path_y = np.interp(path_d, ref_d, ref["Y"].astype(float))

    own_d = other["Distance"].to_numpy(dtype=float)
    ox, oy = other["X"].to_numpy(dtype=float), other["Y"].to_numpy(dtype=float)
    progress = own_d / own_d.max()
    half = int(window * len(path_d))
    centres = (progress * (len(path_d) - 1)).astype(np.intp)
    if half < 0 or np.any(centres + half < 0):
        raise ValueError("The projection search window contains no reference points")
    # A larger window already covers the entire path. Telemetry can start just
    # before distance zero, so include that negative progress when capping it.
    half = min(half, len(path_d) - 1 - min(0, int(centres.min())))
    left_pad = half - min(0, int(centres.min()))
    width = 2 * half + 1
    # Repeating edge points preserves the clipped search and its earliest-point
    # tie break. These are views; only the current batch's windows are copied.
    windows_x = np.lib.stride_tricks.sliding_window_view(np.pad(path_x, (left_pad, half), mode="edge"), width)
    windows_y = np.lib.stride_tricks.sliding_window_view(np.pad(path_y, (left_pad, half), mode="edge"), width)
    rows = centres + left_pad - half
    batch_size = max(1, _PROJECTION_CANDIDATES // width)
    nearest_d = np.empty(len(ox))
    for start in range(0, len(ox), batch_size):
        end = start + batch_size
        dx, dy = windows_x[rows[start:end]], windows_y[rows[start:end]]
        dx -= ox[start:end, None]
        dy -= oy[start:end, None]
        np.square(dx, out=dx)
        np.square(dy, out=dy)
        dx += dy
        nearest = np.clip(centres[start:end] - half + dx.argmin(axis=1), 0, len(path_d) - 1)
        nearest_d[start:end] = path_d[nearest]

    # GPS points are only good to a few metres, so taken one by one they'd make
    # the gap trace jitter. Distance drift builds up slowly, so keep the car's
    # own (smooth) distance and only correct it by the smoothed difference.
    correction = pd.Series(nearest_d - own_d).rolling(31, center=True, min_periods=1).median()
    correction = correction.rolling(15, center=True, min_periods=1).mean().to_numpy()
    return np.maximum.accumulate(own_d + correction)  # a car never goes backwards along the lap


def aligned_distance(ref: pd.DataFrame, other: pd.DataFrame) -> np.ndarray:
    """Place `other`'s telemetry samples onto `ref`'s lap-distance scale."""
    ref_d = ref["Distance"].to_numpy(dtype=float)
    if {"X", "Y"} <= set(ref.columns) and {"X", "Y"} <= set(other.columns):
        return project_onto(ref, other)
    return other["Distance"].to_numpy(dtype=float) * (ref_d.max() / other["Distance"].max())


def align(ref: pd.DataFrame, other: pd.DataFrame, step: float = 5.0) -> pd.DataFrame:
    """Both laps on a common distance grid, with the time delta between them.

    With X/Y positions, `other` is placed on `ref`'s distance scale by position
    on track (see `project_onto`); without them its distance is scaled to
    `ref`'s lap length. Delta > 0 means `other` is behind `ref` at that point.
    """
    ref_d = ref["Distance"].to_numpy(dtype=float)
    other_d = aligned_distance(ref, other)
    grid = np.arange(0.0, ref_d.max(), step)

    out = pd.DataFrame({"Distance": grid})
    out["RefTime"] = np.interp(grid, ref_d, _seconds(ref["Time"]))
    out["OtherTime"] = np.interp(grid, other_d, _seconds(other["Time"]))
    out["Delta"] = out["OtherTime"] - out["RefTime"]
    for col in ("Speed", "Throttle", "Brake", "nGear"):
        if col in ref and col in other:
            if col == "nGear":
                # Gear is a sampled state. Do not invent intermediate gears during alignment.
                for prefix, distances, lap in (("Ref", ref_d, ref), ("Other", other_d, other)):
                    indexes = np.clip(np.searchsorted(distances, grid, side="right") - 1, 0, len(lap) - 1)
                    out[f"{prefix}{col}"] = lap[col].to_numpy(dtype=float)[indexes]
            else:
                out[f"Ref{col}"] = np.interp(grid, ref_d, ref[col].astype(float))
                out[f"Other{col}"] = np.interp(grid, other_d, other[col].astype(float))
    return out


def minisectors(aligned: pd.DataFrame, n: int = 25) -> pd.DataFrame:
    """Split the lap into `n` equal-length sectors and time each driver through them."""
    edges = np.linspace(0, aligned["Distance"].max(), n + 1)
    ref_t = np.interp(edges, aligned["Distance"], aligned["RefTime"])
    other_t = np.interp(edges, aligned["Distance"], aligned["OtherTime"])
    out = pd.DataFrame(
        {
            "Sector": np.arange(1, n + 1),
            "Start": edges[:-1],
            "End": edges[1:],
            "RefTime": np.diff(ref_t),
            "OtherTime": np.diff(other_t),
        }
    )
    out["Gain"] = out["OtherTime"] - out["RefTime"]  # > 0: ref was quicker here
    out["Faster"] = np.where(out["Gain"] >= 0, "ref", "other")
    return out


def _corner_inputs(aligned: pd.DataFrame, apex: float, prefix: str) -> tuple[int | None, int | None]:
    """Metres before apex where braking starts, and metres after min-speed to reach 98% throttle."""
    brake_col, throttle_col, speed_col = f"{prefix}Brake", f"{prefix}Throttle", f"{prefix}Speed"
    brake_m = throttle_m = None
    if brake_col in aligned:
        approach = aligned[(aligned["Distance"] >= apex - 250.0) & (aligned["Distance"] <= apex + 20.0)]
        braking = approach[approach[brake_col] >= 0.5]
        if not braking.empty:
            brake_m = round(float(apex - braking["Distance"].iloc[0]))
    if throttle_col in aligned and speed_col in aligned:
        local = aligned[(aligned["Distance"] >= apex - 60.0) & (aligned["Distance"] <= apex + 60.0)]
        if not local.empty:
            min_d = float(local.loc[local[speed_col].idxmin(), "Distance"])
            exit_part = aligned[(aligned["Distance"] >= min_d) & (aligned["Distance"] <= min_d + 200.0)]
            full = exit_part[exit_part[throttle_col] >= 98.0]
            if not full.empty:
                throttle_m = round(float(full["Distance"].iloc[0] - min_d))
    return brake_m, throttle_m


def corner_speeds(ref: pd.DataFrame, other: pd.DataFrame, corners: pd.DataFrame, window: float = 60.0) -> pd.DataFrame:
    """Minimum speed, braking approach, throttle exit and time gained around every corner.

    `corners` is FastF1's circuit info (Number, Letter, Distance). The window
    is +/- `window` metres around the corner's apex marker.
    """
    aligned = align(ref, other, step=2.0)
    rows = []
    for _, c in corners.iterrows():
        lo, hi = c["Distance"] - window, c["Distance"] + window
        part = aligned[(aligned["Distance"] >= lo) & (aligned["Distance"] <= hi)]
        if part.empty:
            continue
        ref_brake, ref_throttle = _corner_inputs(aligned, float(c["Distance"]), "Ref")
        other_brake, other_throttle = _corner_inputs(aligned, float(c["Distance"]), "Other")
        rows.append(
            {
                "Corner": f"{int(c['Number'])}{c.get('Letter') or ''}",
                "Distance": round(float(c["Distance"])),
                "RefMinSpeed": round(float(part["RefSpeed"].min())),
                "OtherMinSpeed": round(float(part["OtherSpeed"].min())),
                "RefBrakeM": ref_brake,
                "OtherBrakeM": other_brake,
                "RefThrottleM": ref_throttle,
                "OtherThrottleM": other_throttle,
                # Change in the gap across the corner window: > 0, ref gained time.
                "Gain": round(float(part["Delta"].iloc[-1] - part["Delta"].iloc[0]), 3),
            }
        )
    cols = ["Corner", "Distance", "RefMinSpeed", "OtherMinSpeed",
            "RefBrakeM", "OtherBrakeM", "RefThrottleM", "OtherThrottleM", "Gain"]
    out = pd.DataFrame(rows, columns=cols)
    out["SpeedDiff"] = out["RefMinSpeed"] - out["OtherMinSpeed"]
    return out


def rotate(x, y, degrees: float) -> tuple[np.ndarray, np.ndarray]:
    """Rotate track coordinates so the map matches the official orientation."""
    a = np.radians(degrees)
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    return x * np.cos(a) - y * np.sin(a), x * np.sin(a) + y * np.cos(a)


def sector_distances(lap_telemetry: pd.DataFrame, sector_times) -> list[float]:
    """Distances (m) along the lap where sectors 1 and 2 end, from the official sector times."""
    t = _seconds(lap_telemetry["Time"])
    d = lap_telemetry["Distance"].to_numpy(dtype=float)
    s = [pd.Timedelta(x).total_seconds() for x in sector_times[:2]]
    if any(pd.isna(x) for x in s):
        return []
    return [float(np.interp(s[0], t, d)), float(np.interp(s[0] + s[1], t, d))]


def summarise(ref: str, other: str, lap_gap: float, sector_gaps: list[float], corners: pd.DataFrame) -> str:
    """One or two plain sentences on where the lap was won.

    `lap_gap` and `sector_gaps` are other minus ref, in seconds; corner
    `Gain` is time ref gained through each corner.
    """
    faster, slower = (ref, other) if lap_gap >= 0 else (other, ref)
    parts = [f"{faster} was {abs(lap_gap):.3f} s quicker than {slower}."]

    won = {ref: [], other: []}
    for n, g in enumerate(sector_gaps, start=1):
        if pd.notna(g) and g != 0:
            won[ref if g > 0 else other].append((n, abs(g)))
    if won[faster] and won[slower]:
        f_secs = " and ".join(str(n) for n, _ in won[faster])
        s_best = max(won[slower], key=lambda x: x[1])
        parts.append(f"{faster} took sector{'s' if len(won[faster]) > 1 else ''} {f_secs}; "
                     f"{slower} was {s_best[1]:.3f} s faster in sector {s_best[0]}.")
    elif won[faster]:
        parts.append(f"{faster} was faster in every sector.")

    if not corners.empty:
        def best(driver, sign):
            g = corners[corners["Gain"] * sign > 0.02].assign(abs_gain=lambda c: c["Gain"].abs())
            return [f"T{c}" for c in g.nlargest(2, "abs_gain")["Corner"]]

        notes = [f"{d}'s biggest gains came at {' and '.join(b)}" for d, b in ((ref, best(ref, 1)), (other, best(other, -1))) if b]
        if notes:
            parts.append("; ".join(notes) + ".")
    return " ".join(parts)


def corner_distances(corners: pd.DataFrame, lap_telemetry: pd.DataFrame) -> np.ndarray:
    """Distance along the lap of each corner marker: the nearest point of the lap's path."""
    x = lap_telemetry["X"].to_numpy(dtype=float)
    y = lap_telemetry["Y"].to_numpy(dtype=float)
    d = lap_telemetry["Distance"].to_numpy(dtype=float)
    out = []
    for cx, cy in zip(corners["X"], corners["Y"]):
        out.append(d[np.argmin((x - cx) ** 2 + (y - cy) ** 2)])
    return np.array(out)
