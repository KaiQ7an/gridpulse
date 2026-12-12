"""Time-synchronized 3D & 2D virtual ghost-car track duel player and animated GIF renderer."""

import io
import json
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from gridpulse.onboard.compare import align, aligned_distance, minisectors, rotate
from gridpulse.onboard.data import DriverLap, OnboardData
from gridpulse.onboard.duel_player import read_asset
from gridpulse.onboard.quality import comparison_issues

TYRE_RING = {"SOFT": "#E62832", "MEDIUM": "#FACC15", "HARD": "#F8FAFC",
             "INTERMEDIATE": "#22C55E", "WET": "#3B82F6"}


def _seconds(series) -> np.ndarray:
    if pd.api.types.is_timedelta64_dtype(series):
        return series.dt.total_seconds().to_numpy(dtype=float)
    return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)


def _lap_health(lap: DriverLap) -> tuple[bool, list[str]]:
    tel = lap.telemetry
    if len(tel) < 20 or not {"Time", "X", "Y", "Speed"}.issubset(tel.columns):
        return False, ["Insufficient telemetry samples or missing coordinates."]
    secs = _seconds(tel["Time"])
    diffs = np.diff(secs)
    if not np.isfinite(secs).all() or (diffs <= 0).any():
        return False, ["Invalid or non-monotonic timestamps."]
    xy_ok = np.isfinite(pd.to_numeric(tel["X"], errors="coerce")) & np.isfinite(pd.to_numeric(tel["Y"], errors="coerce"))
    coverage = float(xy_ok.mean())
    if xy_ok.sum() < 20 or coverage < 0.85:
        return False, ["Too few synchronized track position points for animation."]
    max_gap = float(diffs.max()) if len(diffs) else 0.0
    if max_gap > 4.0:
        return False, [f"Sampling gap too large ({max_gap:.2f} s) for continuous animation."]
    caveats = []
    if max_gap > 1.0:
        caveats.append(f"{lap.driver}: sampling gap up to {max_gap:.2f} s (positions interpolated between packets).")
    if coverage < 1.0:
        missing = int((~xy_ok).sum())
        caveats.append(f"{lap.driver}: {missing} position point{'s' if missing > 1 else ''} interpolated.")
    return True, caveats


@dataclass
class _Bounds:
    cx: float
    cy: float
    scale: float
    aspect: float

    def map_points(self, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        nx = 0.5 + (xs - self.cx) * self.scale
        ny = 0.5 + (ys - self.cy) * self.scale * self.aspect
        return np.round(nx, 4), np.round(ny, 4)


def _fit_bounds(xs: np.ndarray, ys: np.ndarray, aspect: float = 16 / 9) -> _Bounds:
    x0, x1 = float(xs.min()), float(xs.max())
    y0, y1 = float(ys.min()), float(ys.max())
    span_x = max(x1 - x0, 1.0)
    span_y = max(y1 - y0, 1.0)
    scale = min(0.84 / span_x, 0.84 / (span_y * aspect))
    return _Bounds((x0 + x1) / 2, (y0 + y1) / 2, scale, aspect)


def _smooth_track_path(ref_tel: pd.DataFrame, rotation: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build a C2-smooth, arc-length-parameterized 3D circuit path from reference telemetry."""
    rx, ry = rotate(pd.to_numeric(ref_tel["X"], errors="coerce"),
                    pd.to_numeric(ref_tel["Y"], errors="coerce"), rotation)
    ry = -ry
    if "Z" in ref_tel:
        rz = pd.to_numeric(ref_tel["Z"], errors="coerce").interpolate(limit_direction="both").to_numpy(dtype=float)
    else:
        rz = np.zeros(len(rx), dtype=float)
    ok = np.isfinite(rx) & np.isfinite(ry) & np.isfinite(rz)
    vx, vy, vz = rx[ok], ry[ok], rz[ok]
    if len(vx) >= 13:
        sx, sy, sz = vx.copy(), vy.copy(), vz.copy()
        for _ in range(2):
            sx = pd.Series(sx).rolling(5, center=True, min_periods=1).mean().to_numpy(copy=True)
            sy = pd.Series(sy).rolling(5, center=True, min_periods=1).mean().to_numpy(copy=True)
            sz = pd.Series(sz).rolling(7, center=True, min_periods=1).mean().to_numpy(copy=True)
        sx[0], sy[0], sz[0] = vx[0], vy[0], vz[0]
        sx[-1], sy[-1], sz[-1] = vx[-1], vy[-1], vz[-1]
    else:
        sx, sy, sz = vx, vy, vz
    arc = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(sx), np.diff(sy)))])
    keep = np.concatenate([[True], np.diff(arc) > 1e-6])
    arc, sx, sy, sz = arc[keep], sx[keep], sy[keep], sz[keep]
    s_grid = np.linspace(0.0, float(arc[-1]), 600)
    return s_grid, np.interp(s_grid, arc, sx), np.interp(s_grid, arc, sy), np.interp(s_grid, arc, sz)


def _smoothed_headings(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    raw = np.unwrap(np.arctan2(np.gradient(y), np.gradient(x)))
    return pd.Series(raw).rolling(7, center=True, min_periods=1).mean().to_numpy()


def _observed_trajectory(lap: DriverLap, rotation: float, metres_per_unit: float) -> dict | None:
    """Keep this driver's GPS line, with bounded local denoising rather than a shared racing line."""
    tel = lap.telemetry.copy()
    times = _seconds(tel["PositionTime"] if "PositionTime" in tel else tel["Time"])
    xy = tel[["X", "Y"]].apply(pd.to_numeric, errors="coerce").to_numpy(float)
    valid = np.isfinite(times) & np.isfinite(xy).all(axis=1)
    if "PositionOffsetS" in tel:
        valid &= tel.PositionOffsetS.fillna(float("inf")).to_numpy(float) <= 0.5
    points = pd.DataFrame({"t": times[valid], "x": xy[valid, 0], "y": xy[valid, 1]})
    points = points.sort_values("t").drop_duplicates("t", keep="last")
    if len(points) < 20 or points.t.diff().max() > 4:
        return None
    t = points.t.to_numpy(float)
    coords = points[["x", "y"]].to_numpy(float)
    smooth = coords.copy()
    for i, ti in enumerate(t):
        mask = np.abs(t - ti) <= 0.45
        if mask.sum() < 3:
            continue
        dt = t[mask] - ti
        design = np.column_stack([np.ones(len(dt)), dt, dt * dt])
        weights = np.exp(-0.5 * (dt / 0.25) ** 2)
        # Work relative to this GPS point to keep the local fit numerically well scaled.
        fitted = np.linalg.lstsq(design * weights[:, None],
                                 (coords[mask] - coords[i]) * weights[:, None], rcond=None)[0][0]
        max_shift = 1.0 / max(metres_per_unit, 1e-9)
        smooth[i] += fitted * min(1.0, max_shift / max(np.linalg.norm(fitted), 1e-9))
    x, y = rotate(smooth[:, 0], smooth[:, 1], rotation)
    control_t = _seconds(tel["Time"])
    control_v = pd.to_numeric(tel["Speed"], errors="coerce").to_numpy(float)
    usable = np.isfinite(control_t) & np.isfinite(control_v)
    if usable.sum() < 2:
        return None
    controls = pd.DataFrame({"t": control_t[usable], "v": control_v[usable]}).sort_values("t")
    controls = controls.drop_duplicates("t", keep="last")
    duration = lap.lap_time.total_seconds()
    motion_t = np.unique(np.r_[0.0, controls.t[(controls.t > 0) & (controls.t < duration)], duration])
    motion_v = np.maximum(0, np.interp(motion_t, controls.t, controls.v)) / 3.6
    motion_d = np.r_[0.0, np.cumsum(np.diff(motion_t) * (motion_v[1:] + motion_v[:-1]) / 2)]
    if motion_d[-1] <= 0:
        return None
    return {"time": t, "x": x, "y": -y, "motion_time": motion_t, "motion_distance": motion_d,
            "motion_speed": motion_v}



def _align_lap_gates(lines: tuple[dict, dict], metres_per_unit: float) -> np.ndarray | None:
    """Infer one shared timing plane; GPS packet endpoints are not timing-line crossings."""
    ref = lines[0]
    xy = np.column_stack([ref["x"], ref["y"]])
    forward0 = xy[1] - xy[0]
    forward1 = xy[-1] - xy[-2]
    forward0 /= max(np.linalg.norm(forward0), 1e-9)
    forward1 /= max(np.linalg.norm(forward1), 1e-9)
    if np.linalg.norm(xy[-1] - xy[0]) * metres_per_unit > 120 or forward0 @ forward1 < 0.8:
        return None  # Open/incomplete traces must not be forced into a circuit.
    md, mt = ref["motion_distance"], ref["motion_time"]
    before = np.interp(max(0.0, ref["time"][0]), mt, md) / metres_per_unit
    after = (md[-1] - np.interp(ref["time"][-1], mt, md)) / metres_per_unit
    gate = (xy[0] - forward0 * before + xy[-1] + forward1 * after) / 2
    forward = forward0 + forward1
    forward /= np.linalg.norm(forward)
    prepared = []
    for line in lines:
        points = np.column_stack([line["x"], line["y"]])
        along = (points - gate) @ forward
        n = len(points)
        start = next((i for i in range(min(n // 8, 20)) if along[i] >= 0), 0)
        end = next((i for i in range(n - 1, max(n * 7 // 8, n - 21), -1) if along[i] <= 0), n - 1)
        a = points[min(start + 1, end)] - points[start]
        b = points[end] - points[max(start, end - 1)]
        a /= max(np.linalg.norm(a), 1e-9)
        b /= max(np.linalg.norm(b), 1e-9)
        if min(a @ forward, b @ forward) < 0.7:
            return None
        first = points[start] - a * along[start] / (a @ forward)
        last = points[end] - b * along[end] / (b @ forward)
        duration = line["motion_time"][-1]
        interior = np.arange(start, end + 1)
        interior = interior[(line["time"][interior] > 1e-6) & (line["time"][interior] < duration - 1e-6)]
        # Preserve lateral racing-line differences; only the timing-plane crossings are added/trimmed.
        keep = (np.linalg.norm(points[interior] - first, axis=1) > 0.01 / metres_per_unit)
        keep &= np.linalg.norm(points[interior] - last, axis=1) > 0.01 / metres_per_unit
        interior = interior[keep]
        prepared.append((line, np.vstack([first, points[interior], last]),
                         np.r_[0.0, line["time"][interior], duration]))
    for line, points, times in prepared:
        line["x"], line["y"], line["time"] = points[:, 0], points[:, 1], times
    return gate


def _sample_lap(lap: DriverLap, s_grid: np.ndarray, path_x: np.ndarray, path_y: np.ndarray,
                path_z: np.ndarray, path_heading: np.ndarray, grid_t: np.ndarray,
                track_d: np.ndarray | None = None) -> dict:
    tel = lap.telemetry.drop_duplicates("Time", keep="last").sort_values("Time").reset_index(drop=True)
    secs = _seconds(tel["Time"])
    dur = float(lap.lap_time.total_seconds()) if pd.notna(lap.lap_time) else float(secs[-1])
    clamped = np.minimum(grid_t, secs[-1])

    def interp_channel(col: str, default: float = 0.0) -> tuple[np.ndarray, bool]:
        if col not in tel:
            return np.full_like(clamped, default), False
        vals = pd.to_numeric(tel[col], errors="coerce").to_numpy(dtype=float)
        ok = np.isfinite(vals)
        return (np.interp(clamped, secs[ok], vals[ok]), True) if ok.any() else (np.full_like(clamped, default), False)

    speed, _ = interp_channel("Speed")
    dt = np.diff(grid_t, prepend=grid_t[0])
    active = (grid_t <= dur) & (grid_t > 0)
    v_mid = np.empty_like(speed)
    v_mid[0] = 0.0
    if len(speed) > 1:
        v_mid[1:] = 0.5 * (speed[:-1] + speed[1:])
    integrated = np.cumsum(np.where(active, (v_mid / 3.6) * dt, 0.0))
    total_arc = float(s_grid[-1]) or 1.0
    speed_arc = integrated * (total_arc / (float(integrated[-1]) or 1.0))

    dist_raw, _ = interp_channel("Distance")
    if track_d is not None and len(track_d) == len(secs):
        d_arr = np.asarray(track_d, dtype=float)
        d_zero = np.maximum.accumulate(np.nan_to_num(d_arr - d_arr[0], nan=0.0))
        d_span = float(d_zero[-1]) or 1.0
        gps_arc = np.interp(clamped, secs, d_zero) * (total_arc / d_span)
        delta_corr = pd.Series(gps_arc - speed_arc).rolling(19, center=True, min_periods=1).mean().to_numpy()
        progress = np.clip(np.maximum.accumulate(speed_arc + delta_corr), 0.0, total_arc)
        progress[0] = 0.0
        progress[grid_t >= dur - 1e-6] = total_arc
    else:
        progress = np.clip(speed_arc, 0.0, total_arc)
        progress[0] = 0.0
        progress[grid_t >= dur - 1e-6] = total_arc

    x = np.interp(progress, s_grid, path_x)
    y = np.interp(progress, s_grid, path_y)
    z = np.interp(progress, s_grid, path_z)
    heading = np.interp(progress, s_grid, path_heading)

    throttle_raw, has_throttle = interp_channel("Throttle")
    throttle = np.clip(throttle_raw, 0.0, 100.0)
    has_brake = False
    if "Brake" in tel:
        raw_b = pd.to_numeric(tel["Brake"], errors="coerce").to_numpy(dtype=float)
        raw_b = np.where(np.isfinite(raw_b) & (raw_b <= 1.0), raw_b * 100.0, raw_b)
        ok = np.isfinite(raw_b)
        if ok.any():
            has_brake = True
            brake = np.clip(np.interp(clamped, secs[ok], raw_b[ok]), 0.0, 100.0)
        else:
            brake = np.zeros_like(clamped)
    else:
        brake = np.zeros_like(clamped)

    has_gear = False
    if "nGear" in tel:
        raw_g = pd.to_numeric(tel["nGear"], errors="coerce")
        if raw_g.notna().any():
            has_gear = True
            gears = raw_g.ffill().bfill().fillna(0).to_numpy(dtype=int)
            idx = np.clip(np.searchsorted(secs, clamped, side="right") - 1, 0, len(gears) - 1)
            gear = gears[idx]
        else:
            gear = np.zeros(len(clamped), dtype=int)
    else:
        gear = np.zeros(len(clamped), dtype=int)

    return {
        "x": x,
        "y": y,
        "z": z,
        "heading": heading,
        "speed": np.round(speed, 0).astype(int),
        "throttle": np.round(throttle, 0).astype(int),
        "brake": np.round(brake, 0).astype(int),
        "gear": gear.astype(int),
        "has_throttle": has_throttle,
        "has_brake": has_brake,
        "has_gear": has_gear,
        "distance": np.round(dist_raw, 0).astype(int),
        "progress": progress,
        "duration": dur,
        "finished": grid_t >= dur - 1e-6,
    }


def _visual_progress(x: np.ndarray, y: np.ndarray, track: list[list[float]],
                     track_s: list[float], expected: np.ndarray) -> np.ndarray:
    """Locate the displayed GPS line on the shared track before comparing arrival times."""
    path = np.asarray(track, dtype=float)[:, :2]
    stations = np.asarray(track_s, dtype=float)
    vectors = np.diff(path, axis=0)
    lengths2 = np.maximum(np.sum(vectors * vectors, axis=1), 1e-12)
    window = max(12, int(len(path) * 0.08))
    progress = []
    for point, guess in zip(np.column_stack([x, y]), expected):
        centre = int(np.searchsorted(stations, guess))
        lo, hi = max(0, centre - window), min(len(vectors), centre + window)
        v = vectors[lo:hi]
        fraction = np.clip(np.sum((point - path[lo:hi]) * v, axis=1) / lengths2[lo:hi], 0, 1)
        nearest = path[lo:hi] + fraction[:, None] * v
        i = int(np.argmin(np.sum((nearest - point) ** 2, axis=1)))
        progress.append(stations[lo + i] + fraction[i] * (stations[lo + i + 1] - stations[lo + i]))
    return np.maximum.accumulate(progress)


def _live_gap(times: np.ndarray, ref_s: dict, other_s: dict) -> np.ndarray:
    """Gap in seconds (>0 means ref is ahead) at every animation frame."""
    ref_p, other_p = np.maximum.accumulate(ref_s["progress"]), np.maximum.accumulate(other_s["progress"])
    other_at_ref = np.interp(ref_p, other_p, times)
    raw = other_at_ref - times
    final_gap = other_s["duration"] - ref_s["duration"]
    first_finish = min(ref_s["duration"], other_s["duration"])
    smooth = pd.Series(raw).rolling(5, center=True, min_periods=1).mean().to_numpy()
    gap = np.where(times >= first_finish, final_gap, smooth)
    gap[(times < first_finish) & np.isclose(ref_p, other_p, atol=1e-6)] = 0
    gap[0] = 0.0
    return np.round(gap, 3)


def _track_advantage_zones(ref_tel: pd.DataFrame, other_tel: pd.DataFrame, s_grid: np.ndarray,
                           path_heading: np.ndarray, track: list[list[float]], world_track: list[list[float]],
                           m_per_unit: float, corners: list[dict], ref_code: str,
                           other_code: str) -> tuple[list[dict], list[dict]]:
    """Build F1-broadcast micro-sector advantage lines and top corner/straight gain/loss callouts."""
    aligned = align(ref_tel, other_tel, step=8.0)
    if aligned.empty or len(track) < 8 or float(aligned["Distance"].max()) <= 0:
        return [], []

    ms = minisectors(aligned, n=28)
    track_m = s_grid * m_per_unit
    n_pts = len(track)
    microsectors: list[dict] = []
    for row in ms.itertuples():
        s0, s1, gain = float(row.Start), float(row.End), float(row.Gain)
        i0 = int(np.clip(np.searchsorted(track_m, s0, side="left"), 0, n_pts - 2))
        i1 = int(np.clip(np.searchsorted(track_m, s1, side="right"), i0 + 1, n_pts - 1))
        who = "even" if abs(gain) < 0.004 else ("ref" if gain > 0 else "other")
        microsectors.append({"i0": i0, "i1": i1, "s0": round(s0, 1), "s1": round(s1, 1),
                             "who": who, "gain": round(gain, 3), "ref_start": round(float(np.interp(s0, aligned.Distance, aligned.RefTime)), 3)})

    # Group adjacent micro-sectors with the same advantage owner (capped so long stretches still name features).
    runs: list[list[dict]] = []
    for seg in microsectors:
        if seg["who"] == "even":
            continue
        if runs and runs[-1][0]["who"] == seg["who"] and len(runs[-1]) < 5:
            runs[-1].append(seg)
        else:
            runs.append([seg])

    ang_u = np.unwrap(path_heading)
    curv = np.abs(np.gradient(ang_u)) / np.maximum(1.0, np.gradient(track_m))
    tx_arr = np.array([p[0] for p in track], dtype=float)
    ty_arr = np.array([p[1] for p in track], dtype=float)
    cx_mid, cy_mid = float(tx_arr.mean()), float(ty_arr.mean())

    candidates: list[dict] = []
    for grp in runs:
        s0, s1 = grp[0]["s0"], grp[-1]["s1"]
        i0, i1 = grp[0]["i0"], grp[-1]["i1"]
        gain = sum(g["gain"] for g in grp)
        if abs(gain) < 0.012:
            continue
        who = "ref" if gain > 0 else "other"
        mask = (aligned["Distance"] >= s0) & (aligned["Distance"] <= s1)
        sub = aligned.loc[mask]
        if sub.empty:
            continue
        if "RefSpeed" in sub and "OtherSpeed" in sub:
            spd_both = pd.concat([sub["RefSpeed"], sub["OtherSpeed"]])
            min_spd = float(spd_both.min())
        else:
            min_spd = 180.0
        peak_curv = float(curv[i0 : i1 + 1].max())
        mean_curv = float(curv[i0 : i1 + 1].mean())

        near_corners = [c for c in corners if (s0 - 45.0) <= float(c["d"]) <= (s1 + 45.0)]
        c_lbl = near_corners[len(near_corners) // 2]["label"] if near_corners else ""
        if peak_curv < 0.0045 or (mean_curv < 0.003 and min_spd >= 225.0):
            z_type = "Straight"
        elif min_spd >= 180.0:
            z_type = f"High-speed ({c_lbl})" if c_lbl else "High-speed"
        elif min_spd >= 115.0:
            z_type = f"Medium corner ({c_lbl})" if c_lbl else "Medium corner"
        else:
            z_type = f"Slow corner ({c_lbl})" if c_lbl else "Slow corner"

        i_mid = (i0 + i1) // 2
        ax, ay = float(tx_arr[i_mid]), float(ty_arr[i_mid])
        mx_, my_ = float(world_track[i_mid][0]), float(world_track[i_mid][1])
        dx, dy = ax - cx_mid, ay - cy_mid
        norm = math.hypot(dx, dy) or 1.0
        candidates.append({
            "i0": i0,
            "i1": i1,
            "s0": s0,
            "s1": s1,
            "who": who,
            "driver": ref_code if who == "ref" else other_code,
            "gain": round(gain, 3),
            "type": z_type,
            "x": round(ax, 4),
            "y": round(ay, 4),
            "mx": round(mx_, 2),
            "my": round(my_, 2),
            "nx": round(dx / norm, 3),
            "ny": round(dy / norm, 3),
        })

    # Keep top callouts balanced across both drivers when both gained meaningfully, with clean spatial separation.
    candidates.sort(key=lambda z: abs(z["gain"]), reverse=True)
    picked: list[dict] = []
    for side in ("ref", "other"):
        best_side = next((z for z in candidates if z["who"] == side), None)
        if best_side and all(math.hypot(best_side["x"] - p["x"], best_side["y"] - p["y"]) >= 0.16 for p in picked):
            picked.append(best_side)
    for z in candidates:
        if len(picked) >= 5:
            break
        if z in picked:
            continue
        if all(math.hypot(z["x"] - p["x"], z["y"] - p["y"]) >= 0.18 for p in picked):
            picked.append(z)
    picked.sort(key=lambda z: z["s0"])
    return microsectors, picked


def sector_benchmarks_from_laps(laps: pd.DataFrame | None, ref_driver: str, other_driver: str, *,
                                part: str | None = None) -> dict | None:
    """Compute official F1 session/stage fastest (Purple) and driver personal-best (Green/Yellow) sector benchmarks."""
    if laps is None or laps.empty:
        return None
    drv_col = "Driver" if "Driver" in laps.columns else ("name_acronym" if "name_acronym" in laps.columns else None)
    if drv_col is None:
        return None
    df = laps.copy()
    if "Deleted" in df.columns:
        df = df[~df["Deleted"].fillna(False).astype(bool)]
    if df.empty:
        return None

    sec_cols: list[pd.Series] = []
    for idx in (1, 2, 3):
        if f"S{idx}" in df.columns:
            s = pd.to_numeric(df[f"S{idx}"], errors="coerce")
        elif f"Sector{idx}Time" in df.columns:
            s = pd.to_timedelta(df[f"Sector{idx}Time"], errors="coerce").dt.total_seconds()
        elif f"duration_sector_{idx}" in df.columns:
            s = pd.to_numeric(df[f"duration_sector_{idx}"], errors="coerce")
        else:
            return None
        sec_cols.append(s.where(s > 1.0))
    work = pd.DataFrame({"Driver": df[drv_col].astype(str), "S1": sec_cols[0], "S2": sec_cols[1], "S3": sec_cols[2]})
    if "Part" in df.columns:
        work["Part"] = df["Part"]

    norm_part = f"Q{part[-1]}" if part and part.upper() in ("Q1", "Q2", "Q3", "SQ1", "SQ2", "SQ3") else None
    if norm_part:
        if "Part" not in work:
            return None
        work = work[work["Part"].isin([norm_part, "S" + norm_part])]
    if work.empty:
        return None

    def best(rows):
        return [float(rows[col].min()) if rows[col].notna().any() else None for col in ("S1", "S2", "S3")]

    overall_best = best(work)
    def driver_pb(code):
        return best(work[work["Driver"] == code])

    return {
        "overall_best": overall_best,
        "ref_pb": driver_pb(ref_driver),
        "other_pb": driver_pb(other_driver),
        "scope": norm_part or "session",
    }


def _classify_sector_colors(ref_secs: list[float | None], other_secs: list[float | None],
                            benchmarks: dict | None = None) -> tuple[list[str | None], list[str | None]]:
    """Assign official F1 'purple', 'green', or 'yellow' status to each driver's three sectors."""
    overall = (benchmarks or {}).get("overall_best") or [None, None, None]
    ref_pb = (benchmarks or {}).get("ref_pb") or [None, None, None]
    oth_pb = (benchmarks or {}).get("other_pb") or [None, None, None]

    def pick(own: list[float | None], pbs: list[float | None]) -> list[str | None]:
        colors: list[str | None] = []
        for j in range(3):
            v = own[j] if j < len(own) else None
            if v is None:
                colors.append(None)
                continue
            ov = overall[j] if j < len(overall) else None
            pb = pbs[j] if j < len(pbs) else None
            if ov is not None and round(v, 3) == round(ov, 3):
                colors.append("purple")
            elif pb is not None:
                colors.append("green" if round(v, 3) <= round(pb, 3) else "yellow")
            else:
                colors.append(None)
        return colors

    return pick(ref_secs, ref_pb), pick(other_secs, oth_pb)


def build_track_duel(data: OnboardData, *, n_frames: int = 320,
                     display_names: tuple[str, str] | None = None,
                     wet: bool = False, weather_note: str = "",
                     sector_benchmarks: dict | None = None) -> dict | None:
    """Build normalized keyframes and 3D metric chase coordinates for a two-car track duel."""
    ok_ref, cav_ref = _lap_health(data.ref)
    ok_other, cav_other = _lap_health(data.other)
    if not (ok_ref and ok_other):
        return None

    ref_q = comparison_issues(data.ref.telemetry)
    other_q = comparison_issues(data.other.telemetry)
    spatial_ok = not (ref_q or other_q)
    caveats = list(cav_ref + cav_other)
    for lap, q_issues in ((data.ref, ref_q), (data.other, other_q)):
        for issue in q_issues:
            entry = f"{lap.driver}: {issue}."
            dup_gap = any(issue.lower() in c.lower() for c in caveats)
            dup_interp = "unsynchronised position" in issue.lower() and any(
                f"{lap.driver}:" in c and "interpolated" in c.lower() for c in caveats
            )
            if not dup_gap and not dup_interp:
                caveats.append(entry)
    if not spatial_ok:
        caveats.append("Spatial advantage lines disabled while telemetry quality checks report gaps or offset.")

    ref_tel = data.ref.telemetry.drop_duplicates("Time", keep="last").sort_values("Time").reset_index(drop=True)
    other_tel = data.other.telemetry.drop_duplicates("Time", keep="last").sort_values("Time").reset_index(drop=True)
    for frame in (ref_tel, other_tel):
        for col in ("X", "Y", "Distance"):
            if col in frame:
                frame[col] = pd.to_numeric(frame[col], errors="coerce").interpolate(limit_direction="both")

    ref_d = ref_tel["Distance"].to_numpy(dtype=float) if "Distance" in ref_tel else None
    other_d = other_tel["Distance"].to_numpy(dtype=float) if "Distance" in other_tel else None
    if spatial_ok and ref_d is not None and other_d is not None:
        same_path = (
            len(ref_tel) == len(other_tel)
            and np.allclose(ref_tel["X"], other_tel["X"], equal_nan=True)
            and np.allclose(ref_tel["Y"], other_tel["Y"], equal_nan=True)
            and np.allclose(ref_d, other_d, equal_nan=True)
        )
        other_track_d = ref_d.copy() if same_path else aligned_distance(ref_tel, other_tel)
    elif ref_d is not None and other_d is not None:
        ref_span = float(ref_d[-1] - ref_d[0]) or 1.0
        oth_span = float(other_d[-1] - other_d[0]) or 1.0
        other_track_d = (other_d - other_d[0]) * (ref_span / oth_span) + ref_d[0]
    else:
        other_track_d = other_d

    s_grid, path_x, path_y, path_z = _smooth_track_path(ref_tel, data.rotation)
    path_heading = _smoothed_headings(path_x, path_y)

    max_t = max(float(data.ref.lap_time.total_seconds()), float(data.other.lap_time.total_seconds()))
    times = np.linspace(0.0, max_t, n_frames)
    ref_s = _sample_lap(data.ref, s_grid, path_x, path_y, path_z, path_heading, times, track_d=ref_d)
    other_s = _sample_lap(data.other, s_grid, path_x, path_y, path_z, path_heading, times, track_d=other_track_d)
    bounds = _fit_bounds(path_x, path_y)

    path_raw_len = float(s_grid[-1]) or 1.0
    lap_m = float(ref_tel["Distance"].max()) or path_raw_len
    m_per_unit = lap_m / path_raw_len
    z_base = float(path_z.min())
    ref_line = _observed_trajectory(data.ref, data.rotation, m_per_unit)
    other_line = _observed_trajectory(data.other, data.rotation, m_per_unit)
    if ref_line is None or other_line is None:
        return None
    gate = _align_lap_gates((ref_line, other_line), m_per_unit)
    if gate is not None:
        # Build one closed road, rather than overlapping two extrapolated end caps.
        road = np.column_stack([path_x, path_y, path_z])
        join = np.r_[gate, (path_z[0] + path_z[-1]) / 2]
        road = np.vstack([join, road, join])
        keep = np.r_[True, np.linalg.norm(np.diff(road[:, :2], axis=0), axis=1) > 1e-6]
        road = road[keep]
        road[-1] = road[0]
        arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(road[:, :2], axis=0), axis=1))]
        s_grid = arc / arc[-1] * path_raw_len
        path_x, path_y, path_z = road.T
        path_heading = _smoothed_headings(path_x, path_y)
        caveats.append("Start/finish crossings share one inferred timing plane. Post-finish motion is illustrative, using the last measured speed.")
    for sample, line in ((ref_s, ref_line), (other_s, other_line)):
        arc = np.r_[0, np.cumsum(np.hypot(np.diff(line["x"]), np.diff(line["y"])))]
        progress = np.interp(times, line["motion_time"], line["motion_distance"])
        distance = progress / line["motion_distance"][-1] * arc[-1]
        sample["x"] = np.interp(distance, arc, line["x"])
        sample["y"] = np.interp(distance, arc, line["y"])
        sample["heading"] = np.interp(distance, arc, _smoothed_headings(line["x"], line["y"]))
        if gate is not None:
            rollout = np.maximum(0, times - line["motion_time"][-1]) * line["motion_speed"][-1]
            rollout *= arc[-1] / line["motion_distance"][-1]
            finished = times > line["motion_time"][-1]
            u = np.clip(rollout * m_per_unit / 100, 0, 1)
            fade = 1 - 3 * u * u + 2 * u * u * u
            for axis in ("x", "y"):
                continued = np.interp(rollout, arc, line[axis]) + (line[axis][-1] - line[axis][0]) * fade
                sample[axis][finished] = continued[finished]
            sample["heading"][finished] = np.interp(rollout, arc, _smoothed_headings(line["x"], line["y"]))[finished]
    caveats.append("Each car follows its own observed GPS line with local denoising (at most 1 m per point). "
                   "Motion uses measured-speed integration with one whole-lap length calibration, not GPS packet velocity. "
                   "Gaps remain interpolated. The schematic road envelope contains both GPS lines; it is not a survey of track limits.")

    def to_metres(xs: np.ndarray, ys: np.ndarray, zs: np.ndarray | None = None) -> tuple:
        mx = np.round((xs - bounds.cx) * m_per_unit, 2)
        my = np.round((ys - bounds.cy) * m_per_unit, 2)
        if zs is None:
            return mx, my
        mz = np.round((zs - z_base) * m_per_unit, 2)
        return mx, my, mz

    tx, ty = bounds.map_points(path_x, path_y)
    wmx, wmy, wmz = to_metres(path_x, path_y, path_z)
    track = [[float(a), float(b)] for a, b in zip(tx, ty)]
    world_track = [[float(a), float(b), float(c)] for a, b, c in zip(wmx, wmy, wmz)]
    track_s = np.round(s_grid * m_per_unit, 2).tolist()

    cx, cy = rotate(pd.to_numeric(data.corners["X"], errors="coerce"),
                    pd.to_numeric(data.corners["Y"], errors="coerce"), data.rotation)
    cy = -cy
    cx_n, cy_n = bounds.map_points(cx, cy)
    cmx, cmy = to_metres(cx, cy)
    corners = []
    for r, px, py, mx_, my_ in zip(data.corners.itertuples(), cx_n, cy_n, cmx, cmy):
        if np.isfinite(px) and np.isfinite(py):
            d_m = float(r.Distance)
            cz_m = float(np.interp(np.clip(d_m / m_per_unit, 0.0, s_grid[-1]), s_grid, wmz))
            corners.append({"label": f"T{int(r.Number)}{r.Letter or ''}", "x": float(px), "y": float(py),
                            "mx": float(mx_), "my": float(my_), "mz": round(cz_m, 2), "d": round(d_m, 0)})
    if not corners and len(wmx) >= 24:
        # OpenF1 lacks FastF1 corner tables: infer apex markers cleanly from track curvature peaks.
        ang_u = np.unwrap(path_heading)
        curv = np.abs(np.gradient(ang_u)) / np.maximum(1.0, np.gradient(s_grid * m_per_unit))
        dist_m = s_grid * m_per_unit
        last_d = -180.0
        for idx in range(4, len(curv) - 4):
            if curv[idx] > 0.008 and curv[idx] >= curv[idx - 3:idx + 4].max():
                d_m = float(dist_m[idx])
                if d_m - last_d >= 180.0:
                    last_d = d_m
                    corners.append({"label": f"T{len(corners) + 1}", "x": float(tx[idx]), "y": float(ty[idx]),
                                    "mx": float(wmx[idx]), "my": float(wmy[idx]), "mz": round(float(wmz[idx]), 2),
                                    "d": round(d_m, 0)})

    rx_n, ry_n = bounds.map_points(ref_s["x"], ref_s["y"])
    ox_n, oy_n = bounds.map_points(other_s["x"], other_s["y"])
    rmx, rmy, rmz = to_metres(ref_s["x"], ref_s["y"], ref_s["z"])
    omx, omy, omz = to_metres(other_s["x"], other_s["y"], other_s["z"])
    # The display now uses each driver's measured-speed/GPS trajectory. Its timing labels
    # must compare those rendered positions, not the old common-line progress model.
    for sample, line, px, py in ((ref_s, ref_line, rmx, rmy), (other_s, other_line, omx, omy)):
        expected = np.interp(times, line["motion_time"], line["motion_distance"])
        expected = expected / line["motion_distance"][-1] * lap_m
        sample["progress"] = _visual_progress(px, py, world_track, track_s, expected) / m_per_unit
    gaps = _live_gap(times, ref_s, other_s)
    if spatial_ok:
        microsectors, zones = _track_advantage_zones(
            ref_tel, other_tel, s_grid, path_heading, track, world_track, m_per_unit, corners,
            data.ref.driver, data.other.driver,
        )
    else:
        microsectors, zones = [], []

    ref_secs = [None if pd.isna(v) else round(v.total_seconds(), 3) for v in data.ref.sectors]
    other_secs = [None if pd.isna(v) else round(v.total_seconds(), 3) for v in data.other.sectors]
    ref_sec_colors, other_sec_colors = _classify_sector_colors(ref_secs, other_secs, sector_benchmarks)

    def pack(lap: DriverLap, sample: dict, line: dict, px: np.ndarray, py: np.ndarray,
             mx: np.ndarray, my: np.ndarray, mz: np.ndarray, color: str, dash: str, label: str,
             secs: list[float | None], sec_colors: list[str | None]) -> dict:
        comp = str(lap.compound).strip().upper()
        lx, ly = to_metres(line["x"], line["y"])
        return {
            "code": lap.driver,
            "team": lap.team,
            "racing_number": getattr(lap, "racing_number", None),
            "label": label,
            "color": color,
            "tyre": comp[0] if comp in TYRE_RING else "?",
            "tyre_color": TYRE_RING.get(comp, "#E2E8F0"),
            "dashed": dash == "dash",
            "duration": round(sample["duration"], 3),
            "lap_number": int(lap.lap_number),
            "sectors": secs,
            "sector_colors": sec_colors,
            "timing_segments": getattr(lap, "timing_segments", ()),
            "x": px.tolist(),
            "y": py.tolist(),
            "mx": mx.tolist(),
            "my": my.tolist(),
            "mz": mz.tolist(),
            "s": np.round(sample["progress"] * m_per_unit, 2).tolist(),
            "heading": np.round(sample["heading"], 4).tolist(),
            "trajectory": {"times": np.round(line["time"], 6).tolist(),
                           "points": np.column_stack([lx, ly, np.zeros(len(lx))]).tolist(),
                           "continue_after_finish": gate is not None,
                           "motion": {"times": np.round(line["motion_time"], 6).tolist(),
                                      "distances": np.round(line["motion_distance"], 6).tolist(),
                                      "speeds": np.round(line["motion_speed"], 6).tolist()}},
            "speed": sample["speed"].tolist(),
            "throttle": sample["throttle"].tolist(),
            "brake": sample["brake"].tolist(),
            "gear": sample["gear"].tolist(),
            "has_throttle": sample["has_throttle"],
            "has_brake": sample["has_brake"],
            "has_gear": sample["has_gear"],
            "distance": sample["distance"].tolist(),
            "finished": sample["finished"].tolist(),
        }

    names = display_names or data.labels
    wet_tyres = any(str(getattr(lap, "compound", "")).upper() in ("INTERMEDIATE", "WET")
                    for lap in (data.ref, data.other))
    is_wet = bool(wet or wet_tyres)
    note = weather_note or ("Wet / Intermediate tyres fitted" if wet_tyres else "")
    return {
        "title": data.name,
        "motion_version": 37,
        "session": data.session_name,
        "wet": is_wet,
        "weather_note": note,
        "sector_best": (sector_benchmarks or {}).get("overall_best"),
        "lap_m": round(lap_m, 2),
        "times": np.round(times, 3).tolist(),
        "gaps": gaps.tolist(),
        "track": track,
        "world_track": world_track,
        "track_s": track_s,
        "corners": corners,
        "microsectors": microsectors,
        "zones": zones,
        "caveats": caveats,
        "ref": pack(data.ref, ref_s, ref_line, rx_n, ry_n, rmx, rmy, rmz, data.colors[0], data.dashes[0], names[0],
                    ref_secs, ref_sec_colors),
        "other": pack(data.other, other_s, other_line, ox_n, oy_n, omx, omy, omz, data.colors[1], data.dashes[1], names[1],
                      other_secs, other_sec_colors),
    }


def duel_player_html(duel: dict, *, dark: bool = True) -> str:
    """Self-contained interactive WebGL 3D Chase, 2D Chase & Full Map duel player HTML."""
    boot = json.dumps({"duel": duel, "dark": dark}, separators=(",", ":")).replace("</", "<\\/")
    html_src = read_asset("index.html")
    css_src = read_asset("player.css")
    html_src = html_src.replace('<link rel="stylesheet" href="./player.css">', f"<style>\n{css_src}\n</style>")
    html_src = html_src.replace('<script src="./three.min.js"></script>',
                                f'<script id="gp-duel-boot" type="application/json">{boot}</script>\n'
                                f'<script>\n{read_asset("three.min.js")}\n</script>')
    for name in ("GLTFLoader.js", "motion.js", "chase3d.js", "player.js"):
        html_src = html_src.replace(f'<script src="./{name}?v=motion37"></script>',
                                    f'<script>\n{read_asset(name)}\n</script>')
    return html_src


def _draw_pil_f1_car(draw: ImageDraw.ImageDraw, cx: float, cy: float, ang: float,
                     color: tuple[int, int, int], tyre_col: tuple[int, int, int],
                     scale: float, braking: bool) -> None:
    ca, sa = math.cos(ang), math.sin(ang)

    def pt(lx: float, ly: float) -> tuple[float, float]:
        return cx + (lx * ca - ly * sa) * scale, cy + (lx * sa + ly * ca) * scale

    def poly(pts, fill):
        draw.polygon([pt(x, y) for x, y in pts], fill=fill)

    dark = tuple(max(0, int(c * 0.6)) for c in color)
    poly([(-2.5, -0.95), (1.7, -0.55), (1.7, 0.55), (-2.5, 0.95)], (12, 15, 22))
    for tx, ty, tw, th in ((-1.7, -1.12, 1.1, 0.48), (1.2, -1.06, 1.0, 0.42),
                           (-1.7, 0.64, 1.1, 0.48), (1.2, 0.64, 1.0, 0.42)):
        poly([(tx, ty), (tx + tw, ty), (tx + tw, ty + th), (tx, ty + th)], (18, 20, 26))
        poly([(tx + 0.15, ty + 0.08), (tx + tw - 0.15, ty + 0.08),
              (tx + tw - 0.15, ty + th - 0.08), (tx + 0.15, ty + th - 0.08)], tyre_col)
    poly([(2.1, -1.16), (2.7, -0.85), (2.7, 0.85), (2.1, 1.16)], color)
    poly([(-2.65, -0.95), (-2.15, -0.95), (-2.15, 0.95), (-2.65, 0.95)], dark)
    poly([(2.6, -0.14), (0.9, -0.45), (0.4, -0.78), (-1.9, -0.35), (-2.2, 0.0),
          (-1.9, 0.35), (0.4, 0.78), (0.9, 0.45), (2.6, 0.14)], color)
    hx, hy = pt(0.08, 0.0)
    r_h = max(2.0, 0.25 * scale)
    draw.ellipse((hx - r_h, hy - r_h, hx + r_h, hy + r_h), fill=(241, 245, 249))
    if braking:
        lx, ly = pt(-2.72, 0.0)
        draw.ellipse((lx - 3, ly - 3, lx + 3, ly + 3), fill=(255, 40, 40))


def render_duel_gif(duel: dict, *, max_frames: int = 96, width: int = 840, height: int = 470) -> bytes:
    """Render an animated broadcast Chase Cam GIF with top mini-map and millisecond HUD."""
    bg = (17, 23, 31)
    panel = (19, 25, 36)
    ink = (241, 245, 249)
    muted = (148, 163, 184)

    def hex_rgb(value: str) -> tuple[int, int, int]:
        h = value.lstrip("#")
        return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else (56, 189, 248)

    c_ref, c_other = hex_rgb(duel["ref"]["color"]), hex_rgb(duel["other"]["color"])
    t_ref, t_other = hex_rgb(duel["ref"]["tyre_color"]), hex_rgb(duel["other"]["tyre_color"])
    font_lg = ImageFont.load_default(size=16)
    font_md = ImageFont.load_default(size=13)
    font_sm = ImageFont.load_default(size=11)

    track_h = height - 92
    world = np.asarray(duel["world_track"], dtype=float)
    total = len(duel["times"])
    step_idx = np.linspace(0, total - 1, min(max_frames, total)).round().astype(int)
    frames = []

    mw, mh = 180, 96
    mx0, my0 = (width - mw) // 2, 12
    mini_pts = [(mx0 + 8 + int(px * (mw - 16)), my0 + 6 + int(py * (mh - 12))) for px, py in duel["track"]]

    for i in step_idx:
        im = Image.new("RGB", (width, height), bg)
        d = ImageDraw.Draw(im)

        rmx, rmy, rang = duel["ref"]["mx"][i], duel["ref"]["my"][i], duel["ref"]["heading"][i]
        omx, omy, oang = duel["other"]["mx"][i], duel["other"]["my"][i], duel["other"]["heading"][i]
        cam_x, cam_y = (rmx + omx) * 0.5, (rmy + omy) * 0.5
        scale = min(width, track_h) / max(26.0, min(42.0, 26.0 + duel["ref"]["speed"][i] * 0.032))
        ca, sa = math.cos(-rang), math.sin(-rang)

        def to_screen(wx: float, wy: float, cam_x=cam_x, cam_y=cam_y, ca=ca, sa=sa, scale=scale) -> tuple[float, float]:
            dx, dy = wx - cam_x, wy - cam_y
            return width * 0.5 + (dx * ca - dy * sa) * scale, track_h * 0.56 + (dx * sa + dy * ca) * scale

        if len(world) > 1:
            near = np.hypot(world[:, 0] - cam_x, world[:, 1] - cam_y) < 160
            pts = [to_screen(p[0], p[1]) for p, ok in zip(world, near) if ok]
            if len(pts) > 2:
                seg, segs = [pts[0]], []
                for p in pts[1:]:
                    if math.hypot(p[0] - seg[-1][0], p[1] - seg[-1][1]) > 80:
                        if len(seg) > 1:
                            segs.append(seg)
                        seg = [p]
                    else:
                        seg.append(p)
                if len(seg) > 1:
                    segs.append(seg)
                for s in segs:
                    d.line(s, fill=(220, 38, 38), width=int(15.0 * scale), joint="curve")
                    d.line(s, fill=(248, 250, 252), width=int(13.2 * scale), joint="curve")
                    d.line(s, fill=(36, 41, 51), width=int(12.2 * scale), joint="curve")
                    d.line(s, fill=(26, 30, 38), width=int(6.0 * scale), joint="curve")

        for car, col, tcol, ang in (
            (duel["other"], c_other, t_other, oang),
            (duel["ref"], c_ref, t_ref, rang),
        ):
            trail = [to_screen(car["mx"][k], car["my"][k]) for k in range(max(0, i - 10), i + 1)]
            if len(trail) > 1:
                d.line(trail, fill=col, width=max(2, int(0.8 * scale)))
            px, py = trail[-1]
            _draw_pil_f1_car(d, px, py, ang - rang, col, tcol, scale, car["brake"][i] > 20)

        d.rounded_rectangle((mx0, my0, mx0 + mw, my0 + mh), radius=8, fill=(12, 16, 24), outline=(55, 65, 81))
        o_map_col = (245, 158, 11) if (duel["other"]["dashed"] or c_other == c_ref) else c_other
        if duel.get("microsectors"):
            for ms in duel["microsectors"]:
                pts = mini_pts[ms["i0"] : ms["i1"] + 1]
                if len(pts) > 1:
                    col = c_ref if ms["who"] == "ref" else (o_map_col if ms["who"] == "other" else (148, 163, 184))
                    d.line(pts, fill=col, width=2)
        elif len(mini_pts) > 1:
            d.line(mini_pts, fill=(203, 213, 225), width=2)
        for car, col in ((duel["other"], c_other), (duel["ref"], c_ref)):
            cx = mx0 + 8 + int(car["x"][i] * (mw - 16))
            cy = my0 + 6 + int(car["y"][i] * (mh - 12))
            d.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=col, outline=(255, 255, 255))

        d.rectangle((0, track_h, width, height), fill=panel)
        d.text((18, 12), f"{duel['title']} · {duel['session']}", fill=muted, font=font_sm)
        t = duel["times"][i]
        m = int(t // 60)
        d.text((width - 148, 12), f"Clock  {m}:{t - m * 60:06.3f}", fill=ink, font=font_md)
        gap = duel["gaps"][i]
        if abs(gap) < 0.005:
            gap_txt, gap_col = "EVEN", ink
        else:
            gap_txt = f"{duel['ref']['code']} {-gap:+.3f} s"
            gap_col = c_ref if gap > 0 else c_other
        d.text((width - 148, 34), gap_txt, fill=gap_col, font=font_lg)

        for car, col, side_x in ((duel["other"], c_other, width // 2 + 12), (duel["ref"], c_ref, 18)):
            y_hud = track_h + 10
            d.ellipse((side_x, y_hud + 3, side_x + 10, y_hud + 13), fill=col)
            d.text((side_x + 16, y_hud), f"{car['label']} · {car['speed'][i]} km/h · G{car['gear'][i]}",
                   fill=ink, font=font_md)
            d.text((side_x, y_hud + 28), f"Throttle {car['throttle'][i]}%", fill=muted, font=font_sm)
            d.rectangle((side_x + 88, y_hud + 31, side_x + 208, y_hud + 39), fill=(48, 56, 70))
            d.rectangle((side_x + 88, y_hud + 31, side_x + 88 + int(1.2 * car["throttle"][i]), y_hud + 39),
                        fill=(22, 163, 74))
            d.text((side_x + 222, y_hud + 28), f"Brake {car['brake'][i]}%", fill=muted, font=font_sm)
            d.rectangle((side_x + 292, y_hud + 31, side_x + 372, y_hud + 39), fill=(48, 56, 70))
            d.rectangle((side_x + 292, y_hud + 31, side_x + 292 + int(0.8 * car["brake"][i]), y_hud + 39),
                        fill=(225, 6, 0))
        frames.append(im.quantize(colors=128))

    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=65, loop=0, optimize=True)
    return buf.getvalue()
