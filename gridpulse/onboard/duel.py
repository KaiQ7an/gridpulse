"""Time-synchronized 3D & 2D virtual ghost-car track duel player and animated GIF renderer."""

import html
import io
import json
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from gridpulse.onboard.compare import align, aligned_distance, minisectors, rotate
from gridpulse.onboard.data import DriverLap, OnboardData
from gridpulse.onboard.quality import comparison_issues

TYRE_RING = {"SOFT": "#EF4444", "MEDIUM": "#FACC15", "HARD": "#F8FAFC",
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


def _sample_lap(lap: DriverLap, s_grid: np.ndarray, path_x: np.ndarray, path_y: np.ndarray,
                path_z: np.ndarray, path_heading: np.ndarray, grid_t: np.ndarray,
                track_d: np.ndarray | None = None) -> dict:
    tel = lap.telemetry.drop_duplicates("Time", keep="last").sort_values("Time").reset_index(drop=True)
    secs = _seconds(tel["Time"])
    dur = float(lap.lap_time.total_seconds()) if pd.notna(lap.lap_time) else float(secs[-1])
    clamped = np.minimum(grid_t, secs[-1])

    def interp_channel(col: str, default: float = 0.0) -> np.ndarray:
        if col not in tel:
            return np.full_like(clamped, default)
        vals = pd.to_numeric(tel[col], errors="coerce").to_numpy(dtype=float)
        ok = np.isfinite(vals)
        return np.interp(clamped, secs[ok], vals[ok]) if ok.any() else np.full_like(clamped, default)

    speed = interp_channel("Speed")
    dt = np.diff(grid_t, prepend=grid_t[0])
    active = (grid_t <= dur) & (grid_t > 0)
    v_mid = np.empty_like(speed)
    v_mid[0] = 0.0
    if len(speed) > 1:
        v_mid[1:] = 0.5 * (speed[:-1] + speed[1:])
    integrated = np.cumsum(np.where(active, (v_mid / 3.6) * dt, 0.0))
    total_arc = float(s_grid[-1]) or 1.0
    speed_arc = integrated * (total_arc / (float(integrated[-1]) or 1.0))

    dist_raw = interp_channel("Distance")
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

    throttle = np.clip(interp_channel("Throttle"), 0.0, 100.0)
    if "Brake" in tel:
        raw_b = pd.to_numeric(tel["Brake"], errors="coerce").ffill().bfill().fillna(0.0).to_numpy(dtype=float)
        raw_b = np.where(raw_b > 1.0, raw_b / 100.0, raw_b)
        idx_b = np.clip(np.searchsorted(secs, clamped, side="right") - 1, 0, len(raw_b) - 1)
        brake = np.where(raw_b[idx_b] >= 0.5, 100, 0)
    else:
        brake = np.zeros(len(clamped), dtype=int)

    if "nGear" in tel:
        gears = pd.to_numeric(tel["nGear"], errors="coerce").ffill().bfill().fillna(0).to_numpy(dtype=int)
        idx = np.clip(np.searchsorted(secs, clamped, side="right") - 1, 0, len(gears) - 1)
        gear = gears[idx]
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
        "distance": np.round(dist_raw, 0).astype(int),
        "progress": progress,
        "duration": dur,
        "finished": grid_t >= dur - 1e-6,
    }


def _live_gap(times: np.ndarray, ref_s: dict, other_s: dict) -> np.ndarray:
    """Gap in seconds (>0 means ref is ahead) at every animation frame."""
    ref_p, other_p = np.maximum.accumulate(ref_s["progress"]), np.maximum.accumulate(other_s["progress"])
    other_at_ref = np.interp(ref_p, other_p, times)
    raw = other_at_ref - times
    final_gap = other_s["duration"] - ref_s["duration"]
    first_finish = min(ref_s["duration"], other_s["duration"])
    smooth = pd.Series(raw).rolling(5, center=True, min_periods=1).mean().to_numpy()
    gap = np.where(times >= first_finish, final_gap, smooth)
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
                             "who": who, "gain": round(gain, 3)})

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


def build_track_duel(data: OnboardData, *, n_frames: int = 320,
                     display_names: tuple[str, str] | None = None) -> dict | None:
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
    gaps = _live_gap(times, ref_s, other_s)
    if spatial_ok:
        microsectors, zones = _track_advantage_zones(
            ref_tel, other_tel, s_grid, path_heading, track, world_track, m_per_unit, corners,
            data.ref.driver, data.other.driver,
        )
    else:
        microsectors, zones = [], []

    def pack(lap: DriverLap, sample: dict, px: np.ndarray, py: np.ndarray,
             mx: np.ndarray, my: np.ndarray, mz: np.ndarray, color: str, dash: str, label: str) -> dict:
        comp = str(lap.compound or "SOFT").upper()
        return {
            "code": lap.driver,
            "label": label,
            "color": color,
            "tyre": comp[0] if comp in TYRE_RING else "?",
            "tyre_color": TYRE_RING.get(comp, "#E2E8F0"),
            "dashed": dash == "dash",
            "duration": round(sample["duration"], 3),
            "x": px.tolist(),
            "y": py.tolist(),
            "mx": mx.tolist(),
            "my": my.tolist(),
            "mz": mz.tolist(),
            "s": np.round(sample["progress"] * m_per_unit, 2).tolist(),
            "heading": np.round(sample["heading"], 4).tolist(),
            "speed": sample["speed"].tolist(),
            "throttle": sample["throttle"].tolist(),
            "brake": sample["brake"].tolist(),
            "gear": sample["gear"].tolist(),
            "distance": sample["distance"].tolist(),
            "finished": sample["finished"].tolist(),
        }

    names = display_names or data.labels
    return {
        "title": data.name,
        "session": data.session_name,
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
        "ref": pack(data.ref, ref_s, rx_n, ry_n, rmx, rmy, rmz, data.colors[0], data.dashes[0], names[0]),
        "other": pack(data.other, other_s, ox_n, oy_n, omx, omy, omz, data.colors[1], data.dashes[1], names[1]),
    }


def duel_player_html(duel: dict, *, dark: bool = True) -> str:
    """Self-contained interactive 60fps 3D Chase, 2D Chase & Full Map virtual duel player."""
    payload = json.dumps(duel, separators=(",", ":"))
    frame_bg = "#0C1018" if dark else "#FFFFFF"
    hud_bg = "#131924" if dark else "#F8FAFC"
    border = "rgba(255,255,255,0.10)" if dark else "rgba(15,23,42,0.12)"
    ink = "#F1F5F9" if dark else "#0F172A"
    muted = "#94A3B8" if dark else "#64748B"
    track_col = "rgba(148,163,184,0.34)"
    uid = f"gp_duel_{abs(hash((duel['ref']['label'], duel['other']['label'], duel['title']))) % 10**7}"
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;}}
body{{margin:0;padding:0;background:transparent;color:{ink};}}
.wrap{{background:{frame_bg};border:1px solid {border};border-radius:14px;padding:10px 12px;}}
.top{{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:8px;}}
.clock{{font-variant-numeric:tabular-nums;font-weight:700;font-size:15px;letter-spacing:.3px;}}
.views{{display:flex;gap:4px;}}
.gap-pill{{font-variant-numeric:tabular-nums;font-weight:700;font-size:12px;padding:3px 10px;border-radius:999px;background:{hud_bg};border:1px solid {border};}}
.stage{{position:relative;width:100%;height:clamp(320px,42vw,440px);background:#0D131F;border-radius:10px;overflow:hidden;border:1px solid rgba(255,255,255,0.08);}}
canvas{{width:100%;height:100%;display:block;}}
.hud{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px;}}
.car{{background:{hud_bg};border:1px solid {border};border-radius:10px;padding:7px 10px;}}
.car-head{{display:flex;justify-content:space-between;align-items:center;font-weight:700;font-size:12px;margin-bottom:5px;white-space:nowrap;overflow:hidden;gap:6px;}}
.car-name{{display:flex;align-items:center;gap:5px;overflow:hidden;text-overflow:ellipsis;}}
.tyre{{display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;border-radius:50%;font-size:9px;font-weight:800;border:2px solid;flex-shrink:0;}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;flex-shrink:0;}}
.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;font-variant-numeric:tabular-nums;align-items:center;}}
.m-lbl{{font-size:9px;color:{muted};text-transform:uppercase;letter-spacing:.4px;}}
.m-val{{font-size:13px;font-weight:700;}}
.bar-bg{{width:100%;height:5px;background:rgba(128,128,128,0.22);border-radius:99px;overflow:hidden;margin-top:2px;}}
.bar-fg{{height:100%;border-radius:99px;}}
.ctrl{{display:flex;align-items:center;gap:6px;margin-top:8px;flex-wrap:wrap;}}
button{{background:{hud_bg};color:{ink};border:1px solid {border};border-radius:7px;padding:4px 10px;font-size:11px;font-weight:600;cursor:pointer;}}
button:hover{{border-color:{muted};}}
button.active{{background:#E10600;color:#fff;border-color:#E10600;}}
input[type=range]{{flex:1;min-width:110px;accent-color:#E10600;cursor:pointer;}}
.badge{{font-size:11px;color:{muted};}}
@media(max-width:440px){{.hud{{grid-template-columns:1fr;}}}}
</style></head><body>
<div class="wrap" id="{uid}">
  <div class="top">
    <div class="clock"><span id="{uid}_t">0:00.000</span> <span class="badge">/ <span id="{uid}_tmax"></span></span></div>
    <div class="views">
      <button class="cam active" data-v="3d">3D Chase</button>
      <button class="cam" data-v="2d">2D Chase</button>
      <button class="cam" data-v="map">Full Map</button>
    </div>
    <div class="gap-pill" id="{uid}_gap">Even</div>
  </div>
  <div class="stage"><canvas id="{uid}_cv"></canvas></div>
  <div class="hud">
    <div class="car">
      <div class="car-head"><span class="car-name"><span class="dot" style="background:{duel['ref']['color']}"></span><span class="tyre" style="border-color:{duel['ref']['tyre_color']}">{duel['ref']['tyre']}</span>{html.escape(duel['ref']['label'])}</span><span class="badge" id="{uid}_s0">On lap</span></div>
      <div class="metrics">
        <div><div class="m-lbl">Speed</div><div class="m-val" id="{uid}_v0">0</div></div>
        <div><div class="m-lbl">Gear</div><div class="m-val" id="{uid}_g0">-</div></div>
        <div><div class="m-lbl">Throttle</div><div class="m-val" id="{uid}_th0">0%</div><div class="bar-bg"><div class="bar-fg" id="{uid}_tb0" style="background:#16A34A;width:0%"></div></div></div>
        <div><div class="m-lbl">Brake</div><div class="m-val" id="{uid}_br0">OFF</div><div class="bar-bg"><div class="bar-fg" id="{uid}_bb0" style="background:#E10600;width:0%"></div></div></div>
      </div>
    </div>
    <div class="car">
      <div class="car-head"><span class="car-name"><span class="dot" style="background:{duel['other']['color']}"></span><span class="tyre" style="border-color:{duel['other']['tyre_color']}">{duel['other']['tyre']}</span>{html.escape(duel['other']['label'])}</span><span class="badge" id="{uid}_s1">On lap</span></div>
      <div class="metrics">
        <div><div class="m-lbl">Speed</div><div class="m-val" id="{uid}_v1">0</div></div>
        <div><div class="m-lbl">Gear</div><div class="m-val" id="{uid}_g1">-</div></div>
        <div><div class="m-lbl">Throttle</div><div class="m-val" id="{uid}_th1">0%</div><div class="bar-bg"><div class="bar-fg" id="{uid}_tb1" style="background:#16A34A;width:0%"></div></div></div>
        <div><div class="m-lbl">Brake</div><div class="m-val" id="{uid}_br1">OFF</div><div class="bar-bg"><div class="bar-fg" id="{uid}_bb1" style="background:#E10600;width:0%"></div></div></div>
      </div>
    </div>
  </div>
  <div class="ctrl">
    <button id="{uid}_play" class="active">Pause</button>
    <button id="{uid}_rst">Restart</button>
    <input type="range" id="{uid}_sc" min="0" max="1000" value="0">
    <button class="spd" data-s="0.5">0.5×</button>
    <button class="spd active" data-s="1">1×</button>
    <button class="spd" data-s="2">2×</button>
    <button class="spd" data-s="4">4×</button>
  </div>
</div>
<script>
(()=>{{
  const D={payload};
  const root=document.getElementById("{uid}"),cv=document.getElementById("{uid}_cv"),ctx=cv.getContext("2d");
  const playBtn=document.getElementById("{uid}_play"),rstBtn=document.getElementById("{uid}_rst"),sc=document.getElementById("{uid}_sc");
  const times=D.times,maxT=times[times.length-1]||1,trackS=D.track_s,wt=D.world_track;
  const rLineCol=D.ref.color,oLineCol=(D.other.dashed||D.other.color.toLowerCase()===D.ref.color.toLowerCase())?"#F59E0B":D.other.color;
  const segColor=who=>who==="ref"?rLineCol:(who==="other"?oLineCol:"rgba(148,163,184,0.45)");
  document.getElementById("{uid}_tmax").textContent=fmt(maxT);
  let curT=0,playing=true,speed=1,view="3d",lastTs=null,cvDpr=1;
  let camX=D.ref.mx[0],camY=D.ref.my[0],camAng=D.ref.heading[0],camSpan=30;
  let mxMin=0,mxSpan=1,myMin=0,mySpan=1;
  if(wt.length){{
    let x0=wt[0][0],x1=wt[0][0],y0=wt[0][1],y1=wt[0][1];
    wt.forEach(p=>{{if(p[0]<x0)x0=p[0];if(p[0]>x1)x1=p[0];if(p[1]<y0)y0=p[1];if(p[1]>y1)y1=p[1];}});
    mxMin=x0;mxSpan=Math.max(1,x1-x0);myMin=y0;mySpan=Math.max(1,y1-y0);
  }}
  function isoProject(bx,by,bw,bh){{
    const sc=Math.min(bw/mxSpan,bh/mySpan);
    const ox=bx+(bw-mxSpan*sc)*0.5,oy=by+(bh-mySpan*sc)*0.5;
    return (mx,my)=>[ox+(mx-mxMin)*sc,oy+(my-myMin)*sc];
  }}

  // Procedural patterns for 2D Chase
  const grain=document.createElement("canvas");grain.width=64;grain.height=64;
  const gctx=grain.getContext("2d");gctx.fillStyle="#18202B";gctx.fillRect(0,0,64,64);
  for(let i=0;i<160;i++){{gctx.fillStyle=i%2?"rgba(255,255,255,0.03)":"rgba(0,0,0,0.09)";gctx.fillRect((i*29)%64,(i*47)%64,2,2);}}
  const turfPat=ctx.createPattern(grain,"repeat");
  const tarmac=document.createElement("canvas");tarmac.width=48;tarmac.height=48;
  const tctx=tarmac.getContext("2d");tctx.fillStyle="#242933";tctx.fillRect(0,0,48,48);
  for(let i=0;i<180;i++){{tctx.fillStyle=i%3?"rgba(255,255,255,0.035)":"rgba(0,0,0,0.14)";tctx.fillRect((i*19)%48,(i*37)%48,1.5,1.5);}}
  const tarmacPat=ctx.createPattern(tarmac,"repeat");

  function fmt(s){{const m=Math.floor(s/60),r=(s-m*60).toFixed(3).padStart(6,"0");return m+":"+r;}}
  function indexAt(arr,t){{
    if(t<=arr[0])return [0,0,0];
    if(t>=arr[arr.length-1])return [arr.length-2,arr.length-1,1];
    let lo=0,hi=arr.length-1;
    while(hi-lo>1){{const mid=(lo+hi)>>1;if(arr[mid]<=t)lo=mid;else hi=mid;}}
    const f=(t-arr[lo])/Math.max(1e-6,arr[hi]-arr[lo]);
    return [lo,hi,f];
  }}
  function sampleAt(arr,t){{const [lo,hi,f]=indexAt(times,t);return arr[lo]+f*(arr[hi]-arr[lo]);}}
  function splineAt(arr,t){{
    const [lo,hi,f]=indexAt(times,t);
    const p0=arr[Math.max(0,lo-1)],p1=arr[lo],p2=arr[hi],p3=arr[Math.min(arr.length-1,hi+1)];
    const f2=f*f,f3=f2*f;
    return 0.5*((2*p1)+(-p0+p2)*f+(2*p0-5*p1+4*p2-p3)*f2+(-p0+3*p1-3*p2+p3)*f3);
  }}
  function stepAt(arr,t){{const [lo]=indexAt(times,t);return arr[lo];}}
  function pathPt(s){{
    const L=D.lap_m||1;
    const sc=((s%L)+L)%L;
    const [lo,hi,f]=indexAt(trackS,sc);
    const a=wt[lo],b=wt[hi];
    return [a[0]+f*(b[0]-a[0]),a[1]+f*(b[1]-a[1]),a[2]+f*(b[2]-a[2])];
  }}
  function pathAtS(s){{
    const [mx,my,mz]=pathPt(s),pB=pathPt(s-3.5),pF=pathPt(s+3.5);
    const ang=Math.atan2(pF[1]-pB[1],pF[0]-pB[0]);
    return {{mx,my,mz,ang,nx:-Math.sin(ang),ny:Math.cos(ang)}};
  }}
  function snapCamera(t){{
    const rmx=splineAt(D.ref.mx,t),rmy=splineAt(D.ref.my,t);
    camX=rmx;camY=rmy;camAng=sampleAt(D.ref.heading,t);
    camSpan=Math.max(25,Math.min(42,26+sampleAt(D.ref.speed,t)*0.03));
  }}
  function resize(){{
    cvDpr=Math.max(1,window.devicePixelRatio||1);
    const r=cv.getBoundingClientRect();
    cv.width=Math.max(320,Math.round(r.width*cvDpr));
    cv.height=Math.max(200,Math.round(r.height*cvDpr));
  }}
  function shadeHex(hex,amt){{
    let n=parseInt(hex.replace("#",""),16);
    if(isNaN(n))return hex;
    const cl=v=>Math.max(0,Math.min(255,v));
    return "#"+((1<<24)|(cl((n>>16)+amt)<<16)|(cl(((n>>8)&255)+amt)<<8)|cl((n&255)+amt)).toString(16).slice(1);
  }}

  // ---- 3D PERSPECTIVE CHASE ENGINE (YouTube F1 Analysis Style) ----
  function makeCam3D(eye,look){{
    let fx=look[0]-eye[0],fy=look[1]-eye[1],fz=look[2]-eye[2];
    const fl=Math.hypot(fx,fy,fz)||1;fx/=fl;fy/=fl;fz/=fl;
    // World up = (0,0,1), right = forward x up
    let rx=fy,ry=-fx,rz=0;
    const rl=Math.hypot(rx,ry)||1;rx/=rl;ry/=rl;
    // Camera up = right x forward
    const ux=ry*fz-rz*fy,uy=rz*fx-rx*fz,uz=rx*fy-ry*fx;
    return {{eye,f:[fx,fy,fz],r:[rx,ry,rz],u:[ux,uy,uz]}};
  }}
  function toCam(cam,wx,wy,wz){{
    const dx=wx-cam.eye[0],dy=wy-cam.eye[1],dz=wz-cam.eye[2];
    return [
      dx*cam.r[0]+dy*cam.r[1]+dz*cam.r[2],
      dx*cam.u[0]+dy*cam.u[1]+dz*cam.u[2],
      dx*cam.f[0]+dy*cam.f[1]+dz*cam.f[2]
    ];
  }}
  const CY_CENTER=0.42;
  function proj(pt,W,H,focal){{
    const [cx,cy,cz]=pt;
    if(cz<0.6)return null;
    return [W*0.5+(cx/cz)*focal,H*CY_CENTER-(cy/cz)*focal,cz];
  }}
  function clipQuad(cpts){{
    // Clip polygon against near plane z >= 0.8
    const out=[];
    for(let i=0;i<cpts.length;i++){{
      const a=cpts[i],b=cpts[(i+1)%cpts.length];
      const ain=a[2]>=0.8,bin=b[2]>=0.8;
      if(ain)out.push(a);
      if(ain!==bin){{
        const t=(0.8-a[2])/(b[2]-a[2]);
        out.push([a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1]),0.8]);
      }}
    }}
    return out;
  }}
  function drawPoly3D(cam,wpts,W,H,focal,fill,stroke){{
    const cpts=clipQuad(wpts.map(p=>toCam(cam,p[0],p[1],p[2])));
    if(cpts.length<3)return;
    ctx.beginPath();
    for(let i=0;i<cpts.length;i++){{
      const p=cpts[i],sx=W*0.5+(p[0]/p[2])*focal,sy=H*CY_CENTER-(p[1]/p[2])*focal;
      i?ctx.lineTo(sx,sy):ctx.moveTo(sx,sy);
    }}
    ctx.closePath();
    if(fill){{ctx.fillStyle=fill;ctx.fill();}}
    if(stroke){{ctx.strokeStyle=stroke;ctx.lineWidth=1;ctx.stroke();}}
  }}
  function carFaces3D(mx,my,mz,ang,steer,car,braking,spd,isRef){{
    const col=car.color,dark=shadeHex(col,-58),mid=shadeHex(col,-20),hi=shadeHex(col,34),tcol=car.tyre_color;
    const ca=Math.cos(ang),sa=Math.sin(ang);
    const Wpt=(fwd,lat,up)=>[mx+fwd*ca-lat*sa,my+fwd*sa+lat*ca,mz+up];
    const faces=[];
    const box=(f0,f1,l0,l1,u0,u1,topC,sideC,backC)=>{{
      faces.push({{pts:[Wpt(f0,l0,u1),Wpt(f1,l0,u1),Wpt(f1,l1,u1),Wpt(f0,l1,u1)],c:topC}});
      faces.push({{pts:[Wpt(f0,l0,u0),Wpt(f1,l0,u0),Wpt(f1,l0,u1),Wpt(f0,l0,u1)],c:sideC}});
      faces.push({{pts:[Wpt(f0,l1,u0),Wpt(f1,l1,u0),Wpt(f1,l1,u1),Wpt(f0,l1,u1)],c:sideC}});
      faces.push({{pts:[Wpt(f0,l0,u0),Wpt(f0,l1,u0),Wpt(f0,l1,u1),Wpt(f0,l0,u1)],c:backC}});
      faces.push({{pts:[Wpt(f1,l0,u0),Wpt(f1,l1,u0),Wpt(f1,l1,u1),Wpt(f1,l0,u1)],c:backC}});
    }};
    // Tapered loft section between hull stations a and b
    const loft=(a,b,topC,sideC,backC,frontC)=>{{
      faces.push({{pts:[Wpt(a.f,-a.wt,a.u1),Wpt(b.f,-b.wt,b.u1),Wpt(b.f,b.wt,b.u1),Wpt(a.f,a.wt,a.u1)],c:topC}});
      faces.push({{pts:[Wpt(a.f,-a.wb,a.u0),Wpt(b.f,-b.wb,b.u0),Wpt(b.f,-b.wt,b.u1),Wpt(a.f,-a.wt,a.u1)],c:sideC}});
      faces.push({{pts:[Wpt(a.f,a.wb,a.u0),Wpt(b.f,b.wb,b.u0),Wpt(b.f,b.wt,b.u1),Wpt(a.f,a.wt,a.u1)],c:sideC}});
      if(backC)faces.push({{pts:[Wpt(a.f,-a.wb,a.u0),Wpt(a.f,a.wb,a.u0),Wpt(a.f,a.wt,a.u1),Wpt(a.f,-a.wt,a.u1)],c:backC}});
      if(frontC)faces.push({{pts:[Wpt(b.f,-b.wb,b.u0),Wpt(b.f,b.wb,b.u0),Wpt(b.f,b.wt,b.u1),Wpt(b.f,-b.wt,b.u1)],c:frontC}});
    }};
    // Underbody ground shadow & sculpted carbon floor plank with Venturi edge strakes
    faces.push({{pts:[Wpt(-2.85,-1.28,0.03),Wpt(2.82,-1.28,0.03),Wpt(2.82,1.28,0.03),Wpt(-2.85,1.28,0.03)],c:"rgba(0,0,0,0.58)"}});
    loft({{f:-2.42,wb:0.56,wt:0.54,u0:0.06,u1:0.11}},{{f:-1.65,wb:0.94,wt:0.92,u0:0.06,u1:0.11}},"#0D1118","#080B10","#161C26",null);
    loft({{f:-1.65,wb:0.94,wt:0.92,u0:0.06,u1:0.11}},{{f:1.05,wb:0.92,wt:0.90,u0:0.06,u1:0.11}},"#0D1118","#080B10",null,null);
    loft({{f:1.05,wb:0.92,wt:0.90,u0:0.06,u1:0.11}},{{f:1.68,wb:0.46,wt:0.44,u0:0.06,u1:0.11}},"#0D1118","#080B10",null,"#161C26");
    // Floor edge aero wings & rear Venturi diffuser tunnels + strake fins
    box(-1.60,0.75,-0.96,-0.91,0.10,0.16,mid,"#111827","#1E293B");
    box(-1.60,0.75,0.91,0.96,0.10,0.16,mid,"#111827","#1E293B");
    loft({{f:-2.70,wb:0.58,wt:0.48,u0:0.11,u1:0.32}},{{f:-2.15,wb:0.56,wt:0.52,u0:0.08,u1:0.22}},"#181F2C","#0F131A","#090C11",null);
    [-0.36,0,0.36].forEach(sl=>{{
      faces.push({{pts:[Wpt(-2.72,sl,0.08),Wpt(-2.25,sl,0.08),Wpt(-2.25,sl,0.28),Wpt(-2.72,sl,0.31)],c:"#283244"}});
    }});

    // Double-wishbone carbon suspension arms connecting chassis/gearbox to hubs
    [[-1.46,-0.94,0.40],[-1.46,0.94,0.40],[1.48,-0.90,0.36],[1.48,0.90,0.36]].forEach(([fx,ly,uz])=>{{
      const sgn=ly>0?1:-1,inY=sgn*0.26;
      faces.push({{pts:[Wpt(fx-0.14,inY,uz+0.04),Wpt(fx+0.14,inY,uz+0.04),Wpt(fx+0.04,ly,uz),Wpt(fx-0.04,ly,uz)],c:"#1E2533"}});
      faces.push({{pts:[Wpt(fx-0.12,inY,uz-0.14),Wpt(fx+0.12,inY,uz-0.14),Wpt(fx+0.04,ly,uz-0.10),Wpt(fx-0.04,ly,uz-0.10)],c:"#111622"}});
    }});

    // 4 sculpted 3D tyres (front wheels visibly turn by steer angle; brake ducts glow orange when braking)
    [[-1.46,-0.88,0.42,0.23,0.34,0],[-1.46,0.88,0.42,0.23,0.34,0],
     [1.48,-0.86,0.38,0.20,0.32,steer],[1.48,0.86,0.38,0.20,0.32,steer]].forEach(([fx,ly,rx,hw,rz,whAng])=>{{
      const wc=Math.cos(ang+whAng),ws=Math.sin(ang+whAng);
      const Tpt=(df,dl,du)=>[mx+fx*ca-ly*sa+df*wc-dl*ws,my+fx*sa+ly*ca+df*ws+dl*wc,mz+rz+du];
      const u0=-rz+0.02,u1=rz;
      // Tyre tread crown + curved shoulders + sidewalls
      faces.push({{pts:[Tpt(-rx*0.86,-hw,u1*0.84),Tpt(rx*0.86,-hw,u1*0.84),Tpt(rx*0.86,hw,u1*0.84),Tpt(-rx*0.86,hw,u1*0.84)],c:"#151922"}});
      faces.push({{pts:[Tpt(-rx*0.62,-hw,u1),Tpt(rx*0.62,-hw,u1),Tpt(rx*0.62,hw,u1),Tpt(-rx*0.62,hw,u1)],c:"#1B202B"}});
      faces.push({{pts:[Tpt(-rx,-hw,u0*0.6),Tpt(-rx*0.86,-hw,u1*0.84),Tpt(-rx*0.86,hw,u1*0.84),Tpt(-rx,hw,u0*0.6)],c:"#0D1016"}});
      faces.push({{pts:[Tpt(rx,-hw,u0*0.6),Tpt(rx*0.86,-hw,u1*0.84),Tpt(rx*0.86,hw,u1*0.84),Tpt(rx,hw,u0*0.6)],c:"#0D1016"}});
      faces.push({{pts:[Tpt(-rx*0.92,-hw,u0*0.5),Tpt(rx*0.92,-hw,u0*0.5),Tpt(rx*0.86,-hw,u1*0.84),Tpt(-rx*0.86,-hw,u1*0.84)],c:"#101319"}});
      faces.push({{pts:[Tpt(-rx*0.92,hw,u0*0.5),Tpt(rx*0.92,hw,u0*0.5),Tpt(rx*0.86,hw,u1*0.84),Tpt(-rx*0.86,hw,u1*0.84)],c:"#101319"}});
      // Pirelli compound stripe + outer rim/brake glow
      faces.push({{pts:[Tpt(-rx*0.56,-0.04,u1+0.01),Tpt(rx*0.56,-0.04,u1+0.01),Tpt(rx*0.56,0.04,u1+0.01),Tpt(-rx*0.56,0.04,u1+0.01)],c:tcol}});
      const outSide=ly>0?hw+0.01:-hw-0.01,inSide=ly>0?-hw-0.01:hw+0.01;
      faces.push({{pts:[Tpt(-rx*0.42,outSide,-rz*0.42),Tpt(rx*0.42,outSide,-rz*0.42),Tpt(rx*0.42,outSide,rz*0.42),Tpt(-rx*0.42,outSide,rz*0.42)],c:braking?"#FF6B1A":"#1E293B"}});
      if(braking){{
        faces.push({{pts:[Tpt(-rx*0.36,inSide,-rz*0.36),Tpt(rx*0.36,inSide,-rz*0.36),Tpt(rx*0.36,inSide,rz*0.36),Tpt(-rx*0.36,inSide,rz*0.36)],c:"#FF5500"}});
      }}
    }});

    // Sculpted coke-bottle sidepods (undercut + radiator inlets + cooling gills)
    loft({{f:-2.05,wb:0.24,wt:0.18,u0:0.14,u1:0.50}},{{f:-1.10,wb:0.52,wt:0.42,u0:0.15,u1:0.52}},hi,col,dark,null);
    loft({{f:-1.10,wb:0.52,wt:0.42,u0:0.15,u1:0.52}},{{f:0.45,wb:0.74,wt:0.68,u0:0.17,u1:0.52}},hi,col,null,null);
    loft({{f:0.45,wb:0.74,wt:0.68,u0:0.17,u1:0.52}},{{f:1.00,wb:0.60,wt:0.56,u0:0.18,u1:0.48}},col,mid,null,"#0A0D14");
    // Sidepod sponsor/livery accent band + dark cooling louvers
    [-0.56,0.56].forEach(lat=>{{
      const sgn=lat>0?1:-1;
      faces.push({{pts:[Wpt(-0.85,sgn*0.50,0.44),Wpt(0.25,sgn*0.68,0.46),Wpt(0.25,sgn*0.64,0.52),Wpt(-0.85,sgn*0.44,0.50)],c:dark}});
    }});

    // Tapered engine cover spine & airbox + vertical shark fin
    loft({{f:-2.15,wb:0.16,wt:0.08,u0:0.36,u1:0.58}},{{f:-0.45,wb:0.34,wt:0.18,u0:0.50,u1:0.84}},col,dark,dark,null);
    loft({{f:-0.45,wb:0.34,wt:0.22,u0:0.50,u1:0.84}},{{f:0.15,wb:0.36,wt:0.26,u0:0.52,u1:0.88}},hi,col,null,"#090C11");
    faces.push({{pts:[Wpt(-2.15,0,0.58),Wpt(-0.40,0,0.82),Wpt(-0.40,0,1.04),Wpt(-2.05,0,0.92)],c:dark}});
    // Overhead FOM T-cam pod (black on ref car, yellow on teammate/other car)
    box(-0.08,0.16,-0.16,0.16,0.90,0.97,isRef?"#1E293B":"#FACC15","#0F172A","#0F172A");
    box(-0.02,0.08,-0.03,0.03,0.86,0.92,"#1E293B","#0F172A","#0F172A");

    // Tapered monocoque, pointed nosecone & livery nose stripe
    loft({{f:0.15,wb:0.36,wt:0.30,u0:0.18,u1:0.56}},{{f:1.25,wb:0.28,wt:0.24,u0:0.18,u1:0.48}},hi,col,null,null);
    loft({{f:1.25,wb:0.28,wt:0.24,u0:0.18,u1:0.48}},{{f:2.62,wb:0.11,wt:0.08,u0:0.15,u1:0.26}},hi,col,null,dark);
    faces.push({{pts:[Wpt(1.10,-0.06,0.50),Wpt(2.55,-0.04,0.27),Wpt(2.55,0.04,0.27),Wpt(1.10,0.06,0.50)],c:isRef?"#F8FAFC":hi}});

    // Multi-element sculpted front wing + swept endplates + diveplanes
    loft({{f:2.12,wb:1.14,wt:1.10,u0:0.09,u1:0.16}},{{f:2.74,wb:0.96,wt:0.94,u0:0.08,u1:0.13}},col,dark,dark,dark);
    box(2.14,2.42,-1.08,1.08,0.16,0.23,hi,dark,dark);
    box(2.10,2.74,-1.15,-1.07,0.09,0.40,hi,dark,dark);
    box(2.10,2.74,1.07,1.15,0.09,0.40,hi,dark,dark);

    // Recessed dark cockpit tub, contoured helmet + dark visor + V-shaped 3-point Halo + mirrors
    faces.push({{pts:[Wpt(-0.22,-0.24,0.54),Wpt(0.65,-0.20,0.54),Wpt(0.65,0.20,0.54),Wpt(-0.22,0.24,0.54)],c:"#07090D"}});
    const hCol=isRef?"#F8FAFC":"#E2E8F0",hStripe=isRef?hi:"#FACC15";
    box(-0.14,0.22,-0.17,0.17,0.54,0.82,hCol,"#94A3B8","#64748B");
    faces.push({{pts:[Wpt(-0.10,-0.08,0.83),Wpt(0.18,-0.06,0.83),Wpt(0.18,0.06,0.83),Wpt(-0.10,0.08,0.83)],c:hStripe}});
    faces.push({{pts:[Wpt(0.16,-0.16,0.64),Wpt(0.24,-0.14,0.64),Wpt(0.24,0.14,0.64),Wpt(0.16,0.16,0.64)],c:"#090D16"}});
    // Halo Y-arms + front pillar
    faces.push({{pts:[Wpt(-0.08,-0.24,0.78),Wpt(0.66,-0.04,0.78),Wpt(0.66,0.04,0.78),Wpt(-0.08,-0.16,0.78)],c:"#1E293B"}});
    faces.push({{pts:[Wpt(-0.08,0.16,0.78),Wpt(0.66,-0.04,0.78),Wpt(0.66,0.04,0.78),Wpt(-0.08,0.24,0.78)],c:"#1E293B"}});
    box(0.58,0.70,-0.03,0.03,0.54,0.79,"#1E293B","#0F172A","#0F172A");
    // Wing mirrors
    box(0.45,0.58,-0.74,-0.56,0.52,0.58,col,dark,dark);
    box(0.45,0.58,0.56,0.74,0.52,0.58,col,dark,dark);

    // Rear wing: swan-neck DRS pillar, lower beam wing, central exhaust, slotted dual planes & scalloped endplates
    const drsOpen=(!braking && spd>265);
    box(-2.55,-2.15,-0.44,0.44,0.46,0.54,"#181E29","#0F131A","#0A0D12");
    box(-2.22,-1.96,-0.04,0.04,0.48,0.92,"#1E293B","#0F172A","#0F172A");
    box(-2.62,-2.22,-0.58,0.58,0.80,0.86,dark,dark,col);
    box(-2.72,-2.42,-0.58,0.58,drsOpen?0.96:0.89,drsOpen?1.02:0.99,hi,col,drsOpen?hi:dark);
    [-0.60,0.56].forEach(l0=>{{
      box(-2.72,-2.16,l0,l0+0.05,0.34,1.03,col,dark,dark);
      faces.push({{pts:[Wpt(-2.73,l0+0.025,0.52),Wpt(-2.73,l0+0.025,0.78),Wpt(-2.69,l0+0.025,0.78),Wpt(-2.69,l0+0.025,0.52)],c:braking?"#FF2424":"#7F1D1D"}});
    }});
    // Central exhaust pipe + FIA rain light + braking glow bloom
    box(-2.66,-2.46,-0.07,0.07,0.38,0.48,"#334155","#1E293B","#090C11");
    box(-2.74,-2.62,-0.06,0.06,0.24,0.38,"#991B1B","#7F1D1D",braking?"#FF2424":"#7F1D1D");
    if(braking){{
      faces.push({{pts:[Wpt(-2.78,-0.24,0.16),Wpt(-2.78,0.24,0.16),Wpt(-2.78,0.24,0.46),Wpt(-2.78,-0.24,0.46)],c:"rgba(255,36,36,0.34)"}});
    }}
    return faces;
  }}
  function draw3D(W,H){{
    const s=cvDpr;
    const rs=sampleAt(D.ref.s,curT),os=sampleAt(D.other.s,curT);
    const L=D.lap_m||1;
    const camS=rs-13.5,lookS=rs+18.0;
    const pCam=pathAtS(camS),pLook=pathAtS(lookS),pRef=pathAtS(rs),pOther=pathAtS(os);
    const cam=makeCam3D([pCam.mx,pCam.my,pCam.mz+4.2],[pLook.mx,pLook.my,pLook.mz+1.0]);
    const focal=H*1.05;

    // Exact projective sky/ground horizon matched to camera pitch (handles Z elevation cleanly)
    const fxy=Math.max(0.2,Math.hypot(cam.f[0],cam.f[1]));
    const hu=(cam.f[0]*cam.u[0]+cam.f[1]*cam.u[1])/fxy;
    const horY=Math.max(H*0.18,Math.min(H*0.56,H*CY_CENTER-(hu/fxy)*focal));
    const sky=ctx.createLinearGradient(0,0,0,horY);
    sky.addColorStop(0,"#070B14");sky.addColorStop(0.65,"#111C30");sky.addColorStop(1,"#21324B");
    ctx.fillStyle=sky;ctx.fillRect(0,0,W,horY+2);
    const gnd=ctx.createLinearGradient(0,horY,0,H);
    gnd.addColorStop(0,"#141B26");gnd.addColorStop(1,"#0B0F16");
    ctx.fillStyle=gnd;ctx.fillRect(0,horY,W,H-horY);

    // Draw 3D track segments from far (camS + 234m) to near (camS + 2.7m)
    const stepM=4.5,startK=0.6,endK=52;
    const slices=[];
    for(let k=startK;k<=endK;k++){{
      const sk=camS+k*stepM;
      const sm=((sk%L)+L)%L;
      slices.push({{s:sk,sm,p:pathAtS(sk),kerbRed:Math.floor(sm/4.5)%2===0}});
    }}
    const pt=(slice,lat,up=0)=>{{const P=slice.p;return [P.mx+P.nx*lat,P.my+P.ny*lat,P.mz+up];}};
    for(let k=slices.length-2;k>=0;k--){{
      const A=slices[k],B=slices[k+1];
      // Outer runoff shoulder & stadium apron
      drawPoly3D(cam,[pt(A,-8.4,-0.02),pt(A,8.4,-0.02),pt(B,8.4,-0.02),pt(B,-8.4,-0.02)],W,H,focal,"#131A24");
      // 3D Kerbs (red/white alternating)
      const kCol=A.kerbRed?"#DC2626":"#E5E7EB";
      drawPoly3D(cam,[pt(A,-6.1,0.03),pt(A,-5.0,0.03),pt(B,-5.0,0.03),pt(B,-6.1,0.03)],W,H,focal,kCol);
      drawPoly3D(cam,[pt(A,5.0,0.03),pt(A,6.1,0.03),pt(B,6.1,0.03),pt(B,5.0,0.03)],W,H,focal,kCol);
      // Track asphalt (10m realistic F1 width) + white track-limit lines
      drawPoly3D(cam,[pt(A,-5.0,0.01),pt(A,5.0,0.01),pt(B,5.0,0.01),pt(B,-5.0,0.01)],W,H,focal,"#282F3B");
      drawPoly3D(cam,[pt(A,-5.0,0.02),pt(A,-4.74,0.02),pt(B,-4.74,0.02),pt(B,-5.0,0.02)],W,H,focal,"#F1F5F9");
      drawPoly3D(cam,[pt(A,4.74,0.02),pt(A,5.0,0.02),pt(B,5.0,0.02),pt(B,4.74,0.02)],W,H,focal,"#F1F5F9");
      // Dark rubbered-in racing groove
      drawPoly3D(cam,[pt(A,-1.9,0.02),pt(A,1.9,0.02),pt(B,1.9,0.02),pt(B,-1.9,0.02)],W,H,focal,"rgba(15,18,24,0.44)");
      // Start/finish chequered strip at s ≈ 0
      if(A.sm<5.0 || B.sm<A.sm){{
        for(let sq=-5;sq<5;sq++){{
          drawPoly3D(cam,[pt(A,sq*0.95,0.03),pt(A,(sq+1)*0.95,0.03),pt(B,(sq+1)*0.95,0.03),pt(B,sq*0.95,0.03)],
                     W,H,focal,(sq%2===0)?"rgba(248,250,252,0.85)":"rgba(15,23,42,0.85)");
        }}
      }}
      // Barriers with subtle illuminated top rail along edges
      drawPoly3D(cam,[pt(A,-8.4,0),pt(A,-8.4,0.85),pt(B,-8.4,0.85),pt(B,-8.4,0)],W,H,focal,"#1B2434");
      drawPoly3D(cam,[pt(A,8.4,0),pt(A,8.4,0.85),pt(B,8.4,0.85),pt(B,8.4,0)],W,H,focal,"#1B2434");
      drawPoly3D(cam,[pt(A,-8.4,0.80),pt(A,-8.4,0.92),pt(B,-8.4,0.92),pt(B,-8.4,0.80)],W,H,focal,kCol);
      drawPoly3D(cam,[pt(A,8.4,0.80),pt(A,8.4,0.92),pt(B,8.4,0.92),pt(B,8.4,0.80)],W,H,focal,kCol);
    }}

    // Corner signboards ahead (fixed DPR font size so wide monitors never distort signs)
    ctx.font="700 "+Math.round(10*s)+"px -apple-system,sans-serif";
    D.corners.forEach(c=>{{
      const ds=(c.d-rs+L)%L;
      if(ds<4 || ds>210)return;
      const P=pathAtS(rs+ds);
      const poleBot=proj(toCam(cam,P.mx+P.nx*6.8,P.my+P.ny*6.8,P.mz),W,H,focal);
      const poleTop=proj(toCam(cam,P.mx+P.nx*6.8,P.my+P.ny*6.8,P.mz+2.2),W,H,focal);
      if(!poleBot||!poleTop)return;
      ctx.strokeStyle="#94A3B8";ctx.lineWidth=1.4*s;
      ctx.beginPath();ctx.moveTo(poleBot[0],poleBot[1]);ctx.lineTo(poleTop[0],poleTop[1]);ctx.stroke();
      const cw=Math.max(28*s,ctx.measureText(c.label).width+10*s),ch=16*s;
      ctx.fillStyle="rgba(15,23,42,0.90)";ctx.strokeStyle="rgba(255,255,255,0.22)";ctx.lineWidth=s;
      ctx.beginPath();ctx.roundRect(poleTop[0]-cw*0.5,poleTop[1]-ch*0.65,cw,ch,4*s);ctx.fill();ctx.stroke();
      ctx.fillStyle="#F8FAFC";ctx.textAlign="center";ctx.textBaseline="middle";
      ctx.fillText(c.label,poleTop[0],poleTop[1]-ch*0.15);
    }});

    // Twin 3D aero wake trails visible on asphalt behind both cars
    [{{car:D.other,s:os}},{{car:D.ref,s:rs}}].forEach(({{car,s}})=>{{
      [-0.56,0.56].forEach(lat=>{{
        for(let k=0;k<10;k++){{
          const pA=pathAtS(s-k*1.6-2.5),pB=pathAtS(s-(k+1)*1.6-2.5);
          const a=0.68*(1-k/10),w=0.22*(1-k/12);
          drawPoly3D(cam,[
            [pA.mx+pA.nx*(lat-w),pA.my+pA.ny*(lat-w),pA.mz+0.10],[pA.mx+pA.nx*(lat+w),pA.my+pA.ny*(lat+w),pA.mz+0.10],
            [pB.mx+pB.nx*(lat+w),pB.my+pB.ny*(lat+w),pB.mz+0.10],[pB.mx+pB.nx*(lat-w),pB.my+pB.ny*(lat-w),pB.mz+0.10]
          ],W,H,focal,car.color+Math.round(a*255).toString(16).padStart(2,"0"));
        }}
      }});
    }});

    // Sort cars far-to-near and draw 3D Painter's-sorted meshes (ghost transparency when overlapping)
    const angDiff=(a,b)=>Math.atan2(Math.sin(a-b),Math.cos(a-b));
    const rBrk=sampleAt(D.ref.brake,curT)>20,oBrk=sampleAt(D.other.brake,curT)>20;
    const rSpd=sampleAt(D.ref.speed,curT),oSpd=sampleAt(D.other.speed,curT);
    const rSteer=Math.max(-0.34,Math.min(0.34,angDiff(pathAtS(rs+9).ang,pRef.ang)*1.35));
    const oSteer=Math.max(-0.34,Math.min(0.34,angDiff(pathAtS(os+9).ang,pOther.ang)*1.35));
    const dOtherCam=toCam(cam,pOther.mx,pOther.my,pOther.mz)[2];
    const dRefCam=toCam(cam,pRef.mx,pRef.my,pRef.mz)[2];
    const overlap=Math.abs(rs-os)<6.0;
    const list=[
      {{car:D.other,p:pOther,steer:oSteer,brk:oBrk,spd:oSpd,isRef:false,dist:dOtherCam,alpha:overlap?0.62:1.0}},
      {{car:D.ref,p:pRef,steer:rSteer,brk:rBrk,spd:rSpd,isRef:true,dist:dRefCam,alpha:1.0}}
    ].sort((a,b)=>b.dist-a.dist);

    list.forEach(({{car,p,steer,brk,spd,isRef,dist,alpha}})=>{{
      if(dist<0.8 || dist>230)return;
      const faces=carFaces3D(p.mx,p.my,p.mz,p.ang,steer,car,brk,spd,isRef).map(f=>{{
        const cpts=f.pts.map(q=>toCam(cam,q[0],q[1],q[2]));
        const zAvg=cpts.reduce((s,v)=>s+v[2],0)/cpts.length;
        return {{cpts,c:f.c,z:zAvg}};
      }}).sort((a,b)=>b.z-a.z);
      ctx.globalAlpha=alpha;
      faces.forEach(f=>{{
        const clipped=clipQuad(f.cpts);
        if(clipped.length<3)return;
        ctx.beginPath();
        clipped.forEach((v,i)=>{{
          const sx=W*0.5+(v[0]/v[2])*focal,sy=H*CY_CENTER-(v[1]/v[2])*focal;
          i?ctx.lineTo(sx,sy):ctx.moveTo(sx,sy);
        }});
        ctx.closePath();ctx.fillStyle=f.c;ctx.fill();
        if(!f.c.startsWith("rgba")){{ctx.strokeStyle="rgba(255,255,255,0.09)";ctx.lineWidth=0.6;ctx.stroke();}}
      }});
      // Floating 3D driver badge above halo (crisp DPR scale)
      const top=proj(toCam(cam,p.mx,p.my,p.mz+1.42),W,H,focal);
      if(top){{
        ctx.globalAlpha=1;
        ctx.font="700 "+Math.round(10.5*s)+"px -apple-system,sans-serif";
        const tw=ctx.measureText(car.code).width+11*s,th=17*s;
        ctx.fillStyle=car.color;ctx.beginPath();ctx.roundRect(top[0]-tw/2,top[1]-th*0.65,tw,th,5*s);ctx.fill();
        ctx.fillStyle="#fff";ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(car.code,top[0],top[1]-th*0.15);
      }}
      ctx.globalAlpha=1;
    }});

    drawMiniMap(W,H);
  }}

  function drawMiniMap(W,H){{
    const s=cvDpr;
    const mw=Math.round(Math.min(185*s,W*0.20)),mh=Math.round(Math.min(115*s,H*0.28));
    const mx0=Math.round(12*s),my0=Math.round(12*s);
    const toMini=isoProject(mx0+10*s,my0+8*s,mw-20*s,mh-16*s);
    ctx.save();
    ctx.fillStyle="rgba(12,16,24,0.78)";
    ctx.strokeStyle="rgba(255,255,255,0.14)";ctx.lineWidth=s;
    ctx.beginPath();ctx.roundRect(mx0,my0,mw,mh,9*s);ctx.fill();ctx.stroke();
    if(wt.length>1){{
      if(D.microsectors && D.microsectors.length){{
        ctx.lineCap="round";ctx.lineJoin="round";
        D.microsectors.forEach(ms=>{{
          ctx.beginPath();
          for(let i=ms.i0;i<=ms.i1;i++){{
            const [x,y]=toMini(wt[i][0],wt[i][1]);
            i===ms.i0?ctx.moveTo(x,y):ctx.lineTo(x,y);
          }}
          ctx.strokeStyle=segColor(ms.who);ctx.lineWidth=2.4*s;ctx.stroke();
        }});
      }}else{{
        ctx.beginPath();
        wt.forEach((p,i)=>{{const [x,y]=toMini(p[0],p[1]);i?ctx.lineTo(x,y):ctx.moveTo(x,y);}});
        ctx.strokeStyle="rgba(226,232,240,0.72)";ctx.lineWidth=2*s;ctx.stroke();
      }}
    }}
    [D.other,D.ref].forEach(c=>{{
      const [x,y]=toMini(splineAt(c.mx,curT),splineAt(c.my,curT));
      ctx.beginPath();ctx.arc(x,y,4*s,0,Math.PI*2);ctx.fillStyle=c.color;ctx.fill();
      ctx.strokeStyle="#FFFFFF";ctx.lineWidth=1.1*s;ctx.stroke();
    }});
    // Compact top-right broadcast ticker (never overlaps road/horizon!)
    const rsNow=sampleAt(D.ref.s,curT);
    const activeZ=(D.zones||[]).find(z=>rsNow>=z.s0 && rsNow<=z.s1);
    if(activeZ){{
      const gainStr=activeZ.gain>=0?("+"+activeZ.gain.toFixed(3)+"s time gained"):(activeZ.gain.toFixed(3)+"s time lost");
      const txt=activeZ.type.toUpperCase()+" · "+D.ref.code+" "+gainStr;
      ctx.font="700 "+Math.round(10.5*s)+"px -apple-system,sans-serif";
      const tw=ctx.measureText(txt).width+22*s,th=Math.round(22*s);
      const px=W-tw-12*s,py=12*s;
      ctx.fillStyle="rgba(12,16,24,0.88)";ctx.strokeStyle="rgba(255,255,255,0.16)";ctx.lineWidth=s;
      ctx.beginPath();ctx.roundRect(px,py,tw,th,th*0.5);ctx.fill();ctx.stroke();
      ctx.fillStyle=segColor(activeZ.who);ctx.beginPath();ctx.arc(px+11*s,py+th*0.5,3.2*s,0,Math.PI*2);ctx.fill();
      ctx.fillStyle=activeZ.gain>=0?"#4ADE80":"#FB7185";
      ctx.textAlign="left";ctx.textBaseline="middle";ctx.fillText(txt,px+18*s,py+th*0.5+0.5);
    }}
    ctx.restore();
  }}

  // ---- 2D CHASE ENGINE (anti-drift smooth tangent lock) ----
  function drawF1Car2D(x,y,ang,steer,car,braking,isRef){{
    const col=car.color,darkCol=shadeHex(col,-52),hiCol=shadeHex(col,34);
    ctx.save();ctx.translate(x,y);ctx.rotate(ang);
    ctx.fillStyle="rgba(0,0,0,0.52)";ctx.beginPath();ctx.ellipse(-0.1,0.18,2.9,1.25,0,0,Math.PI*2);ctx.fill();
    ctx.fillStyle="#0E1117";
    ctx.beginPath();ctx.moveTo(1.7,-0.45);ctx.lineTo(0.85,-0.92);ctx.lineTo(-1.95,-0.88);
    ctx.lineTo(-2.35,-0.45);ctx.lineTo(-2.35,0.45);ctx.lineTo(-1.95,0.88);ctx.lineTo(0.85,0.92);ctx.lineTo(1.7,0.45);ctx.closePath();ctx.fill();
    [[-1.65,-1.14,1.12,0.52,0],[1.22,-1.10,1.04,0.44,steer],[-1.65,0.62,1.12,0.52,0],[1.22,0.66,1.04,0.44,steer]].forEach(([tx,ty,tw,th,whAng])=>{{
      ctx.save();ctx.translate(tx+tw*0.5,ty+th*0.5);ctx.rotate(whAng);
      ctx.fillStyle="#111318";ctx.beginPath();ctx.roundRect(-tw*0.5,-th*0.5,tw,th,0.16);ctx.fill();
      ctx.fillStyle=car.tyre_color;ctx.fillRect(-tw*0.35,(ty<0?-th*0.42:th*0.30),tw*0.7,0.06);
      if(braking){{ctx.fillStyle="rgba(255,80,30,0.8)";ctx.fillRect(-0.15,(ty<0?th*0.24:-th*0.38),0.3,0.09);}}
      ctx.restore();
    }});
    ctx.fillStyle=darkCol;ctx.beginPath();ctx.roundRect(2.12,-1.18,0.62,2.36,0.12);ctx.fill();
    ctx.fillStyle=col;ctx.beginPath();ctx.moveTo(2.15,-1.12);ctx.lineTo(2.74,-0.78);ctx.lineTo(2.74,0.78);ctx.lineTo(2.15,1.12);ctx.closePath();ctx.fill();
    const grad=ctx.createLinearGradient(0,-0.8,0,0.8);grad.addColorStop(0,darkCol);grad.addColorStop(0.5,hiCol);grad.addColorStop(1,darkCol);
    ctx.fillStyle=grad;
    ctx.beginPath();ctx.moveTo(2.65,-0.11);ctx.lineTo(1.05,-0.36);ctx.lineTo(0.65,-0.78);
    ctx.quadraticCurveTo(-0.5,-0.86,-1.85,-0.36);ctx.lineTo(-2.3,-0.18);ctx.lineTo(-2.3,0.18);ctx.lineTo(-1.85,0.36);
    ctx.quadraticCurveTo(-0.5,0.86,0.65,0.78);ctx.lineTo(1.05,0.36);ctx.lineTo(2.65,0.11);ctx.closePath();ctx.fill();
    ctx.fillStyle="#0B0E14";ctx.beginPath();ctx.ellipse(0.18,0,0.62,0.29,0,0,Math.PI*2);ctx.fill();
    ctx.fillStyle=isRef?"#F8FAFC":"#CBD5E1";ctx.beginPath();ctx.arc(0.05,0,0.21,0,Math.PI*2);ctx.fill();
    ctx.fillStyle="#0F172A";ctx.fillRect(0.14,-0.13,0.10,0.26);
    ctx.strokeStyle="#1E293B";ctx.lineWidth=0.14;ctx.beginPath();ctx.arc(0.12,0,0.38,-1.25,1.25);ctx.moveTo(0.50,0);ctx.lineTo(0.85,0);ctx.stroke();
    // Sidepod cooling intake vents, nose stripe, wing mirrors & FOM T-cam pod
    ctx.fillStyle="#0B0E14";ctx.fillRect(-0.55,-0.58,0.48,0.12);ctx.fillRect(-0.55,0.46,0.48,0.12);
    ctx.fillStyle=isRef?"#F8FAFC":hiCol;ctx.fillRect(1.15,-0.05,1.30,0.10);
    ctx.fillStyle=col;ctx.fillRect(0.46,-0.74,0.12,0.18);ctx.fillRect(0.46,0.56,0.12,0.18);
    ctx.fillStyle=isRef?"#1E293B":"#FACC15";ctx.fillRect(-0.34,-0.16,0.12,0.32);
    ctx.fillStyle=darkCol;ctx.beginPath();ctx.roundRect(-2.72,-0.96,0.52,1.92,0.10);ctx.fill();
    ctx.strokeStyle=hiCol;ctx.lineWidth=0.06;ctx.beginPath();ctx.moveTo(-2.54,-0.88);ctx.lineTo(-2.54,0.88);ctx.stroke();
    if(braking){{ctx.fillStyle="rgba(255,36,36,0.35)";ctx.beginPath();ctx.arc(-2.78,0,0.48,0,Math.PI*2);ctx.fill();}}
    ctx.fillStyle=braking?"#FF1E1E":"#7F1D1D";ctx.beginPath();ctx.arc(-2.74,0,braking?0.24:0.14,0,Math.PI*2);ctx.fill();
    ctx.restore();
  }}
  function drawChase2D(W,H,dt){{
    const rmx=splineAt(D.ref.mx,curT),rmy=splineAt(D.ref.my,curT),rang=splineAt(D.ref.heading,curT);
    const omx=splineAt(D.other.mx,curT),omy=splineAt(D.other.my,curT),oang=splineAt(D.other.heading,curT);
    const rSpd=sampleAt(D.ref.speed,curT);
    const dxO=Math.max(-10,Math.min(10,(omx-rmx)*0.4)),dyO=Math.max(-10,Math.min(10,(omy-rmy)*0.4));
    const lead=2.5+Math.min(4.5,rSpd/90);
    const tgtX=rmx+dxO+Math.cos(rang)*lead,tgtY=rmy+dyO+Math.sin(rang)*lead;
    const tgtSpan=Math.max(25,Math.min(42,26+rSpd*0.032));
    const kPos=1-Math.exp(-16.0*dt),kAng=1-Math.exp(-16.0*dt),kZoom=1-Math.exp(-6.0*dt);
    camX+=(tgtX-camX)*kPos;camY+=(tgtY-camY)*kPos;camAng+=(rang-camAng)*kAng;camSpan+=(tgtSpan-camSpan)*kZoom;
    const pxPerM=Math.min(W,H)/camSpan;

    ctx.fillStyle=turfPat||"#18202B";ctx.fillRect(0,0,W,H);
    ctx.save();ctx.translate(W*0.5,H*0.56);ctx.rotate(-camAng);ctx.scale(pxPerM,pxPerM);ctx.translate(-camX,-camY);
    if(wt.length>1){{
      ctx.beginPath();wt.forEach((p,i)=>i?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]));
      ctx.lineJoin="round";ctx.lineCap="round";
      ctx.strokeStyle="#12161E";ctx.lineWidth=18.0;ctx.stroke();
      ctx.strokeStyle="#E5E7EB";ctx.lineWidth=15.0;ctx.stroke();
      ctx.setLineDash([3.2,3.2]);ctx.strokeStyle="#DC2626";ctx.lineWidth=15.0;ctx.stroke();ctx.setLineDash([]);
      ctx.strokeStyle="#F8FAFC";ctx.lineWidth=13.2;ctx.stroke();
      ctx.strokeStyle=tarmacPat||"#242933";ctx.lineWidth=12.4;ctx.stroke();
      ctx.strokeStyle="rgba(10,12,16,0.34)";ctx.lineWidth=6.2;ctx.stroke();
    }}
    const rBrk=sampleAt(D.ref.brake,curT)>20,oBrk=sampleAt(D.other.brake,curT)>20;
    const rSteer=Math.max(-0.34,Math.min(0.34,(splineAt(D.ref.heading,Math.min(maxT,curT+0.25))-rang)*1.35));
    const oSteer=Math.max(-0.34,Math.min(0.34,(splineAt(D.other.heading,Math.min(maxT,curT+0.25))-oang)*1.35));
    const overlap=Math.hypot(rmx-omx,rmy-omy)<3.8;
    [
      {{car:D.other,mx:omx,my:omy,ang:oang,steer:oSteer,brk:oBrk,isRef:false,alpha:overlap?0.72:1}},
      {{car:D.ref,mx:rmx,my:rmy,ang:rang,steer:rSteer,brk:rBrk,isRef:true,alpha:1}}
    ].forEach(({{car,mx,my,ang,steer,brk,isRef,alpha}})=>{{
      const tail=[];
      for(let k=18;k>=0;k--){{const kt=Math.max(0,curT-k*0.14);tail.push([splineAt(car.mx,kt),splineAt(car.my,kt)]);}}
      for(let i=1;i<tail.length;i++){{
        const frac=i/tail.length;ctx.beginPath();ctx.moveTo(tail[i-1][0],tail[i-1][1]);ctx.lineTo(tail[i][0],tail[i][1]);
        ctx.strokeStyle=car.color;ctx.globalAlpha=(0.04+0.64*frac*frac)*alpha;ctx.lineWidth=0.22+0.88*frac;ctx.lineCap="round";ctx.stroke();
      }}
      ctx.globalAlpha=alpha;drawF1Car2D(mx,my,ang,steer,car,brk,isRef);ctx.globalAlpha=1;
    }});
    ctx.restore();
    drawMiniMap(W,H);
  }}

  function drawMapCar(toXY,px,py,car,t,tagUp,W,H,s){{
    const tail=[];for(let k=14;k>=0;k--){{const kt=Math.max(0,t-k*0.25);tail.push(toXY(sampleAt(car.mx,kt),sampleAt(car.my,kt)));}}
    for(let i=1;i<tail.length;i++){{ctx.beginPath();ctx.moveTo(tail[i-1][0],tail[i-1][1]);ctx.lineTo(tail[i][0],tail[i][1]);ctx.strokeStyle=car.color;ctx.globalAlpha=0.08+0.72*(i/tail.length);ctx.lineWidth=3.2*s;ctx.lineCap="round";ctx.stroke();}}
    ctx.globalAlpha=1;ctx.beginPath();ctx.arc(px,py,5.8*s,0,Math.PI*2);ctx.fillStyle=car.color;ctx.fill();ctx.lineWidth=1.8*s;ctx.strokeStyle="#ffffff";ctx.stroke();
    const dy=(tagUp?-18:18)*s,pad=6*s;ctx.font="700 "+Math.round(10.5*s)+"px -apple-system,sans-serif";
    const tw=ctx.measureText(car.code).width,bw=tw+pad*2,bh=18*s;
    const bx=Math.min(W-bw-8*s,Math.max(8*s,px-bw/2)),by=Math.min(H-bh-8*s,Math.max(8*s,py+dy-bh/2));
    ctx.fillStyle=car.color;ctx.beginPath();ctx.roundRect(bx,by,bw,bh,5*s);ctx.fill();
    ctx.fillStyle="#ffffff";ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(car.code,bx+bw/2,by+bh/2+0.5);
  }}
  function drawMap(W,H){{
    const s=cvDpr;
    ctx.fillStyle="#11171F";ctx.fillRect(0,0,W,H);
    const toXY=isoProject(36*s,46*s,W-72*s,H-68*s);
    const roadW=Math.max(5.5*s,Math.min(10*s,H*0.022));
    if(wt.length>1){{
      // Dark asphalt track bed beneath F1-broadcast colored micro-sectors (1:1 metric proportions)
      ctx.beginPath();wt.forEach((p,i)=>{{const [x,y]=toXY(p[0],p[1]);i?ctx.lineTo(x,y):ctx.moveTo(x,y);}});
      ctx.strokeStyle="rgba(148,163,184,0.16)";ctx.lineWidth=roadW*1.65;ctx.lineJoin="round";ctx.lineCap="round";ctx.stroke();
      if(D.microsectors && D.microsectors.length){{
        D.microsectors.forEach(ms=>{{
          ctx.beginPath();
          for(let i=ms.i0;i<=ms.i1;i++){{
            const [x,y]=toXY(wt[i][0],wt[i][1]);
            i===ms.i0?ctx.moveTo(x,y):ctx.lineTo(x,y);
          }}
          ctx.strokeStyle=segColor(ms.who);ctx.lineWidth=roadW;ctx.lineJoin="round";ctx.lineCap="round";ctx.stroke();
        }});
      }}else{{
        ctx.strokeStyle="{track_col}";ctx.lineWidth=roadW;ctx.stroke();
      }}
      const [x0,y0]=toXY(wt[0][0],wt[0][1]),[x1,y1]=toXY(wt[1][0],wt[1][1]);
      const dx=x1-x0,dy=y1-y0,len=Math.hypot(dx,dy)||1,nx=-dy/len*9*s,ny=dx/len*9*s;
      ctx.beginPath();ctx.moveTo(x0-nx,y0-ny);ctx.lineTo(x0+nx,y0+ny);ctx.strokeStyle="#F8FAFC";ctx.lineWidth=2.5*s;ctx.stroke();
    }}
    ctx.font="600 "+Math.round(8.5*s)+"px -apple-system,sans-serif";
    D.corners.forEach(c=>{{const [cx,cy]=toXY(c.mx,c.my);ctx.fillStyle="rgba(15,23,42,0.88)";ctx.beginPath();ctx.arc(cx,cy,6.8*s,0,Math.PI*2);ctx.fill();ctx.fillStyle="#CBD5E1";ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(c.label.replace("T",""),cx,cy+0.5);}});

    // F1 Broadcast Advantage Zone Callouts (Straight / High-speed / Slow corner + time gained / time lost)
    const placed=[];
    (D.zones||[]).forEach(z=>{{
      const [ax,ay]=toXY(z.mx,z.my),col=segColor(z.who);
      const isGain=z.gain>=0;
      const topTxt=z.type.toUpperCase()+(isGain?"":" · "+z.driver+" FASTER");
      const botTxt=D.ref.code+" "+(isGain?("+"+z.gain.toFixed(3)+"s time gained"):(z.gain.toFixed(3)+"s time lost"));
      ctx.font="700 "+Math.round(9*s)+"px -apple-system,sans-serif";const w1=ctx.measureText(topTxt).width;
      ctx.font="800 "+Math.round(10*s)+"px -apple-system,sans-serif";const w2=ctx.measureText(botTxt).width;
      const bw=Math.max(w1,w2)+18*s,bh=31*s;
      let bx=ax+z.nx*46*s-bw*0.5,by=ay+z.ny*36*s-bh*0.5;
      bx=Math.max(12*s,Math.min(W-bw-12*s,bx));
      by=Math.max(40*s,Math.min(H-bh-10*s,by));
      // Push vertically clear of any earlier callout box
      for(let tries=0;tries<4;tries++){{
        const hit=placed.find(p=>bx<p.x+p.w+6*s && bx+bw+6*s>p.x && by<p.y+p.h+6*s && by+bh+6*s>p.y);
        if(!hit)break;
        by=(by+bh+8*s<=H-10*s)?by+bh+8*s:Math.max(40*s,by-bh-8*s);
      }}
      placed.push({{x:bx,y:by,w:bw,h:bh}});
      const lx=Math.max(bx,Math.min(bx+bw,ax)),ly=Math.max(by,Math.min(by+bh,ay));
      ctx.strokeStyle=col;ctx.lineWidth=1.4*s;ctx.beginPath();ctx.moveTo(ax,ay);ctx.lineTo(lx,ly);ctx.stroke();
      ctx.fillStyle=col;ctx.beginPath();ctx.arc(ax,ay,3.8*s,0,Math.PI*2);ctx.fill();
      ctx.strokeStyle="#0B1018";ctx.lineWidth=1.2*s;ctx.stroke();
      ctx.fillStyle="rgba(12,17,26,0.92)";ctx.strokeStyle="rgba(255,255,255,0.16)";ctx.lineWidth=s;
      ctx.beginPath();ctx.roundRect(bx,by,bw,bh,6*s);ctx.fill();ctx.stroke();
      ctx.fillStyle=col;ctx.beginPath();ctx.roundRect(bx,by,3.5*s,bh,[6*s,0,0,6*s]);ctx.fill();
      ctx.textAlign="left";ctx.textBaseline="top";
      ctx.font="700 "+Math.round(9*s)+"px -apple-system,sans-serif";ctx.fillStyle="#CBD5E1";ctx.fillText(topTxt,bx+9*s,by+4*s);
      ctx.font="800 "+Math.round(10*s)+"px -apple-system,sans-serif";ctx.fillStyle=isGain?"#4ADE80":"#FB7185";ctx.fillText(botTxt,bx+9*s,by+16*s);
    }});

    // Top-left Advantage Line Legend Pill (compact so top corners stay unobstructed)
    if(D.microsectors && D.microsectors.length){{
      const legA=D.ref.code+" faster (gained)",legB=D.other.code+" faster";
      ctx.font="700 "+Math.round(10*s)+"px -apple-system,sans-serif";
      const lw=Math.round(ctx.measureText(legA).width+ctx.measureText(legB).width+48*s);
      ctx.fillStyle="rgba(12,17,26,0.90)";ctx.strokeStyle="rgba(255,255,255,0.16)";ctx.lineWidth=s;
      ctx.beginPath();ctx.roundRect(12*s,10*s,lw,22*s,11*s);ctx.fill();ctx.stroke();
      ctx.fillStyle=rLineCol;ctx.beginPath();ctx.arc(23*s,21*s,3.8*s,0,Math.PI*2);ctx.fill();
      ctx.fillStyle="#E2E8F0";ctx.textAlign="left";ctx.textBaseline="middle";ctx.fillText(legA,31*s,21*s);
      const x2=39*s+ctx.measureText(legA).width;
      ctx.fillStyle=oLineCol;ctx.beginPath();ctx.arc(x2,21*s,3.8*s,0,Math.PI*2);ctx.fill();
      ctx.fillStyle="#E2E8F0";ctx.fillText(legB,x2+8*s,21*s);
    }}else{{
      const noteTxt="Advantage lines unavailable · telemetry quality check";
      ctx.font="700 "+Math.round(10*s)+"px -apple-system,sans-serif";
      const lw=Math.round(ctx.measureText(noteTxt).width+24*s);
      ctx.fillStyle="rgba(12,17,26,0.90)";ctx.strokeStyle="rgba(251,191,36,0.35)";ctx.lineWidth=s;
      ctx.beginPath();ctx.roundRect(12*s,10*s,lw,22*s,11*s);ctx.fill();ctx.stroke();
      ctx.fillStyle="#FBBF24";ctx.textAlign="left";ctx.textBaseline="middle";ctx.fillText(noteTxt,24*s,21*s);
    }}

    const [rx,ry]=toXY(sampleAt(D.ref.mx,curT),sampleAt(D.ref.my,curT));
    const [ox,oy]=toXY(sampleAt(D.other.mx,curT),sampleAt(D.other.my,curT));
    const close=Math.hypot(rx-ox,ry-oy)<38*s;
    drawMapCar(toXY,ox,oy,D.other,curT,!close,W,H,s);drawMapCar(toXY,rx,ry,D.ref,curT,true,W,H,s);
  }}
  function render(dt=0.016){{
    const W=cv.width,H=cv.height;ctx.clearRect(0,0,W,H);
    if(view==="3d")draw3D(W,H);else if(view==="2d")drawChase2D(W,H,dt);else drawMap(W,H);
    document.getElementById("{uid}_t").textContent=fmt(curT);sc.value=Math.round((curT/maxT)*1000);
    const g=sampleAt(D.gaps,curT),gp=document.getElementById("{uid}_gap");
    if(Math.abs(g)<0.005){{gp.textContent="Even";gp.style.color="{ink}";}}
    else if(g>0){{gp.textContent="▲ "+D.ref.code+" +"+g.toFixed(3)+" s";gp.style.color=D.ref.color;}}
    else{{gp.textContent="▲ "+D.other.code+" +"+Math.abs(g).toFixed(3)+" s";gp.style.color=D.other.color;}}
    [D.ref,D.other].forEach((car,i)=>{{
      document.getElementById("{uid}_v"+i).textContent=Math.round(sampleAt(car.speed,curT))+" km/h";
      document.getElementById("{uid}_g"+i).textContent=stepAt(car.gear,curT)||"-";
      const th=Math.round(sampleAt(car.throttle,curT)),brOn=sampleAt(car.brake,curT)>=50;
      document.getElementById("{uid}_th"+i).textContent=th+"%";document.getElementById("{uid}_tb"+i).style.width=th+"%";
      const brEl=document.getElementById("{uid}_br"+i);
      brEl.textContent=brOn?"ON":"OFF";
      brEl.style.color=brOn?"#F87171":"";
      document.getElementById("{uid}_bb"+i).style.width=brOn?"100%":"0%";
      document.getElementById("{uid}_s"+i).textContent=curT>=car.duration?"Finished "+fmt(car.duration):"On lap";
    }});
  }}
  function tick(ts){{
    const dt=lastTs!==null?Math.min(0.05,(ts-lastTs)/1000):0.016;
    if(lastTs!==null && playing){{
      curT+=dt*speed;if(curT>=maxT){{curT=maxT;playing=false;playBtn.textContent="Replay";playBtn.classList.remove("active");}}
    }}
    lastTs=ts;render(dt);requestAnimationFrame(tick);
  }}
  playBtn.onclick=()=>{{if(curT>=maxT){{curT=0;snapCamera(0);}}playing=!playing;playBtn.textContent=playing?"Pause":"Play";playBtn.classList.toggle("active",playing);}};
  rstBtn.onclick=()=>{{curT=0;snapCamera(0);playing=true;playBtn.textContent="Pause";playBtn.classList.add("active");}};
  sc.oninput=()=>{{curT=(sc.value/1000)*maxT;snapCamera(curT);render(0.016);}};
  root.querySelectorAll(".spd").forEach(b=>b.onclick=()=>{{speed=parseFloat(b.dataset.s);root.querySelectorAll(".spd").forEach(x=>x.classList.toggle("active",x===b));}});
  root.querySelectorAll(".cam").forEach(b=>b.onclick=()=>{{view=b.dataset.v;root.querySelectorAll(".cam").forEach(x=>x.classList.toggle("active",x===b));render(0.016);}});
  new ResizeObserver(()=>{{resize();render(0.016);}}).observe(cv);
  resize();render(0.016);requestAnimationFrame(tick);
}})();
</script></body></html>"""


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
        elif gap > 0:
            gap_txt, gap_col = f"{duel['ref']['code']} +{gap:.3f} s", c_ref
        else:
            gap_txt, gap_col = f"{duel['other']['code']} +{abs(gap):.3f} s", c_other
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
            br_on = car["brake"][i] >= 50
            d.text((side_x + 222, y_hud + 28), f"Brake {'ON' if br_on else 'OFF'}", fill=muted, font=font_sm)
            d.rectangle((side_x + 292, y_hud + 31, side_x + 372, y_hud + 39), fill=(48, 56, 70))
            if br_on:
                d.rectangle((side_x + 292, y_hud + 31, side_x + 372, y_hud + 39), fill=(225, 6, 0))
        frames.append(im.quantize(colors=128))

    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=65, loop=0, optimize=True)
    return buf.getvalue()
