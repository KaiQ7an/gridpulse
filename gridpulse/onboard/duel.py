"""Time-synchronized virtual ghost-car track duel player and animated GIF renderer."""

import html
import io
import json
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from gridpulse.onboard.compare import aligned_distance, rotate
from gridpulse.onboard.data import DriverLap, OnboardData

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


def _smoothed_headings(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    raw = np.unwrap(np.arctan2(np.gradient(y), np.gradient(x)))
    return pd.Series(raw).rolling(5, center=True, min_periods=1).mean().to_numpy()


def _smooth_track_path(ref_tel: pd.DataFrame, rotation: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build a smooth, arc-length-parameterized circuit path from reference telemetry."""
    rx, ry = rotate(pd.to_numeric(ref_tel["X"], errors="coerce"),
                    pd.to_numeric(ref_tel["Y"], errors="coerce"), rotation)
    ry = -ry
    ok = np.isfinite(rx) & np.isfinite(ry)
    vx, vy = rx[ok], ry[ok]
    if len(vx) >= 9:
        sx = pd.Series(vx).rolling(5, center=True, min_periods=1).mean().to_numpy(copy=True)
        sy = pd.Series(vy).rolling(5, center=True, min_periods=1).mean().to_numpy(copy=True)
        sx[0], sy[0], sx[-1], sy[-1] = vx[0], vy[0], vx[-1], vy[-1]
    else:
        sx, sy = vx, vy
    arc = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(sx), np.diff(sy)))])
    # Deduplicate any stationary samples before building the spline grid.
    keep = np.concatenate([[True], np.diff(arc) > 1e-6])
    arc, sx, sy = arc[keep], sx[keep], sy[keep]
    s_grid = np.linspace(0.0, float(arc[-1]), 480)
    return s_grid, np.interp(s_grid, arc, sx), np.interp(s_grid, arc, sy)


def _sample_lap(lap: DriverLap, s_grid: np.ndarray, path_x: np.ndarray, path_y: np.ndarray,
                path_heading: np.ndarray, grid_t: np.ndarray, aligned_d: np.ndarray | None = None) -> dict:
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
    # Integrate directly from telemetry Speed so car velocity never inherits GPS packet jitter.
    dt = np.diff(grid_t, prepend=grid_t[0])
    active = (grid_t <= dur) & (grid_t > 0)
    v_ms = speed / 3.6
    step_d = np.where(active, v_ms * dt, 0.0)
    integrated = np.cumsum(step_d)
    end_d = float(integrated[-1]) or 1.0
    total_arc = float(s_grid[-1]) or 1.0

    dist_raw = interp_channel("Distance")
    if aligned_d is not None:
        own_d = pd.to_numeric(tel["Distance"], errors="coerce").to_numpy(dtype=float)
        corr = pd.Series(aligned_d - own_d).rolling(41, center=True, min_periods=1).mean().to_numpy()
        smooth_aligned = np.maximum.accumulate(own_d + corr)
        smooth_aligned -= smooth_aligned[0]
        scale = total_arc / (float(smooth_aligned[-1]) or 1.0)
        gps_arc = np.interp(clamped, secs, smooth_aligned) * scale
        speed_arc = integrated * (total_arc / end_d)
        # Keep local velocity smooth from Speed while respecting corner-by-corner GPS progress.
        delta_corr = pd.Series(gps_arc - speed_arc).rolling(19, center=True, min_periods=1).mean().to_numpy()
        progress = np.clip(np.maximum.accumulate(speed_arc + delta_corr), 0.0, total_arc)
        progress[0] = 0.0
        progress[grid_t >= dur - 1e-6] = total_arc
    else:
        progress = np.clip(integrated * (total_arc / end_d), 0.0, total_arc)
        progress[grid_t >= dur - 1e-6] = total_arc

    x = np.interp(progress, s_grid, path_x)
    y = np.interp(progress, s_grid, path_y)
    heading = np.interp(progress, s_grid, path_heading)

    throttle = np.clip(interp_channel("Throttle"), 0.0, 100.0)
    if "Brake" in tel:
        raw_b = pd.to_numeric(tel["Brake"], errors="coerce").to_numpy(dtype=float)
        raw_b = np.where(np.isfinite(raw_b) & (raw_b <= 1.0), raw_b * 100.0, raw_b)
        ok = np.isfinite(raw_b)
        brake = np.clip(np.interp(clamped, secs[ok], raw_b[ok]), 0.0, 100.0) if ok.any() else np.zeros_like(clamped)
    else:
        brake = np.zeros_like(clamped)

    if "nGear" in tel:
        gears = pd.to_numeric(tel["nGear"], errors="coerce").ffill().bfill().fillna(0).to_numpy(dtype=int)
        idx = np.clip(np.searchsorted(secs, clamped, side="right") - 1, 0, len(gears) - 1)
        gear = gears[idx]
    else:
        gear = np.zeros(len(clamped), dtype=int)

    return {
        "x": x,
        "y": y,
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


def build_track_duel(data: OnboardData, *, n_frames: int = 320,
                     display_names: tuple[str, str] | None = None) -> dict | None:
    """Build normalized keyframes and metric chase coordinates for a two-car track duel."""
    ok_ref, cav_ref = _lap_health(data.ref)
    ok_other, cav_other = _lap_health(data.other)
    if not (ok_ref and ok_other):
        return None

    ref_tel = data.ref.telemetry.drop_duplicates("Time", keep="last").sort_values("Time").reset_index(drop=True)
    other_tel = data.other.telemetry.drop_duplicates("Time", keep="last").sort_values("Time").reset_index(drop=True)
    for frame in (ref_tel, other_tel):
        for col in ("X", "Y"):
            frame[col] = pd.to_numeric(frame[col], errors="coerce").interpolate(limit_direction="both")
    other_aligned = aligned_distance(ref_tel, other_tel)

    s_grid, path_x, path_y = _smooth_track_path(ref_tel, data.rotation)
    path_heading = _smoothed_headings(path_x, path_y)

    max_t = max(float(data.ref.lap_time.total_seconds()), float(data.other.lap_time.total_seconds()))
    times = np.linspace(0.0, max_t, n_frames)
    ref_s = _sample_lap(data.ref, s_grid, path_x, path_y, path_heading, times)
    other_s = _sample_lap(data.other, s_grid, path_x, path_y, path_heading, times, aligned_d=other_aligned)
    bounds = _fit_bounds(path_x, path_y)

    path_raw_len = float(s_grid[-1]) or 1.0
    lap_m = float(ref_tel["Distance"].max()) or path_raw_len
    m_per_unit = lap_m / path_raw_len

    def to_metres(xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return np.round((xs - bounds.cx) * m_per_unit, 2), np.round((ys - bounds.cy) * m_per_unit, 2)

    tx, ty = bounds.map_points(path_x, path_y)
    wmx, wmy = to_metres(path_x, path_y)
    track = [[float(a), float(b)] for a, b in zip(tx, ty)]
    world_track = [[float(a), float(b)] for a, b in zip(wmx, wmy)]
    if len(track) > 1:
        track.append(track[0])
        world_track.append(world_track[0])

    cx, cy = rotate(pd.to_numeric(data.corners["X"], errors="coerce"),
                    pd.to_numeric(data.corners["Y"], errors="coerce"), data.rotation)
    cy = -cy
    cx_n, cy_n = bounds.map_points(cx, cy)
    cmx, cmy = to_metres(cx, cy)
    corners = [
        {"label": f"T{int(r.Number)}{r.Letter or ''}", "x": float(px), "y": float(py),
         "mx": float(mx_), "my": float(my_), "d": round(float(r.Distance), 0)}
        for r, px, py, mx_, my_ in zip(data.corners.itertuples(), cx_n, cy_n, cmx, cmy)
        if np.isfinite(px) and np.isfinite(py)
    ]

    rx_n, ry_n = bounds.map_points(ref_s["x"], ref_s["y"])
    ox_n, oy_n = bounds.map_points(other_s["x"], other_s["y"])
    rmx, rmy = to_metres(ref_s["x"], ref_s["y"])
    omx, omy = to_metres(other_s["x"], other_s["y"])
    gaps = _live_gap(times, ref_s, other_s)

    def pack(lap: DriverLap, sample: dict, px: np.ndarray, py: np.ndarray,
             mx: np.ndarray, my: np.ndarray, color: str, dash: str, label: str) -> dict:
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
        "times": np.round(times, 3).tolist(),
        "gaps": gaps.tolist(),
        "track": track,
        "world_track": world_track,
        "corners": corners,
        "caveats": cav_ref + cav_other,
        "ref": pack(data.ref, ref_s, rx_n, ry_n, rmx, rmy, data.colors[0], data.dashes[0], names[0]),
        "other": pack(data.other, other_s, ox_n, oy_n, omx, omy, data.colors[1], data.dashes[1], names[1]),
    }


def duel_player_html(duel: dict, *, dark: bool = True) -> str:
    """Self-contained interactive 60fps broadcast-grade Chase Cam & Full Map virtual duel player."""
    payload = json.dumps(duel, separators=(",", ":"))
    frame_bg = "#0C1018" if dark else "#FFFFFF"
    hud_bg = "#131924" if dark else "#F8FAFC"
    border = "rgba(255,255,255,0.10)" if dark else "rgba(15,23,42,0.12)"
    ink = "#F1F5F9" if dark else "#0F172A"
    muted = "#94A3B8" if dark else "#64748B"
    track_col = "rgba(148,163,184,0.34)"
    corner_bg = "rgba(30,41,59,0.92)"
    corner_fg = "#CBD5E1"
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
.stage{{position:relative;width:100%;height:315px;background:#11171F;border-radius:10px;overflow:hidden;border:1px solid rgba(255,255,255,0.08);}}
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
      <button class="cam active" data-v="chase">Chase Cam</button>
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
        <div><div class="m-lbl">Brake</div><div class="m-val" id="{uid}_br0">0%</div><div class="bar-bg"><div class="bar-fg" id="{uid}_bb0" style="background:#E10600;width:0%"></div></div></div>
      </div>
    </div>
    <div class="car">
      <div class="car-head"><span class="car-name"><span class="dot" style="background:{duel['other']['color']}"></span><span class="tyre" style="border-color:{duel['other']['tyre_color']}">{duel['other']['tyre']}</span>{html.escape(duel['other']['label'])}</span><span class="badge" id="{uid}_s1">On lap</span></div>
      <div class="metrics">
        <div><div class="m-lbl">Speed</div><div class="m-val" id="{uid}_v1">0</div></div>
        <div><div class="m-lbl">Gear</div><div class="m-val" id="{uid}_g1">-</div></div>
        <div><div class="m-lbl">Throttle</div><div class="m-val" id="{uid}_th1">0%</div><div class="bar-bg"><div class="bar-fg" id="{uid}_tb1" style="background:#16A34A;width:0%"></div></div></div>
        <div><div class="m-lbl">Brake</div><div class="m-val" id="{uid}_br1">0%</div><div class="bar-bg"><div class="bar-fg" id="{uid}_bb1" style="background:#E10600;width:0%"></div></div></div>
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
  const times=D.times,maxT=times[times.length-1]||1;
  document.getElementById("{uid}_tmax").textContent=fmt(maxT);
  let curT=0,playing=true,speed=1,view="chase",lastTs=null;
  let camX=D.ref.mx[0],camY=D.ref.my[0],camAng=D.ref.heading[0],camSpan=32;

  // Build subtle procedural asphalt & turf grain tile once for realistic motion parallax
  const grain=document.createElement("canvas");grain.width=64;grain.height=64;
  const gctx=grain.getContext("2d");
  gctx.fillStyle="#18202B";gctx.fillRect(0,0,64,64);
  for(let i=0;i<160;i++){{
    gctx.fillStyle=i%2?"rgba(255,255,255,0.032)":"rgba(0,0,0,0.09)";
    gctx.fillRect((i*29)%64,(i*47)%64,2,2);
  }}
  const turfPat=ctx.createPattern(grain,"repeat");

  const tarmac=document.createElement("canvas");tarmac.width=48;tarmac.height=48;
  const tctx=tarmac.getContext("2d");
  tctx.fillStyle="#242933";tctx.fillRect(0,0,48,48);
  for(let i=0;i<180;i++){{
    tctx.fillStyle=i%3?"rgba(255,255,255,0.038)":"rgba(0,0,0,0.14)";
    tctx.fillRect((i*19)%48,(i*37)%48,1.5,1.5);
  }}
  const tarmacPat=ctx.createPattern(tarmac,"repeat");

  function fmt(s){{const m=Math.floor(s/60),r=(s-m*60).toFixed(3).padStart(6,"0");return m+":"+r;}}
  function indexAt(t){{
    if(t<=times[0])return [0,0,0];
    if(t>=maxT)return [times.length-2,times.length-1,1];
    let lo=0,hi=times.length-1;
    while(hi-lo>1){{const mid=(lo+hi)>>1;if(times[mid]<=t)lo=mid;else hi=mid;}}
    const f=(t-times[lo])/Math.max(1e-6,times[hi]-times[lo]);
    return [lo,hi,f];
  }}
  function sampleAt(arr,t){{
    const [lo,hi,f]=indexAt(t);
    return arr[lo]+f*(arr[hi]-arr[lo]);
  }}
  function splineAt(arr,t){{
    const [lo,hi,f]=indexAt(t);
    const p0=arr[Math.max(0,lo-1)],p1=arr[lo],p2=arr[hi],p3=arr[Math.min(arr.length-1,hi+1)];
    const f2=f*f,f3=f2*f;
    return 0.5*((2*p1)+(-p0+p2)*f+(2*p0-5*p1+4*p2-p3)*f2+(-p0+3*p1-3*p2+p3)*f3);
  }}
  function stepAt(arr,t){{
    let lo=0,hi=times.length-1;
    while(hi-lo>1){{const mid=(lo+hi)>>1;if(times[mid]<=t)lo=mid;else hi=mid;}}
    return arr[lo];
  }}
  function snapCamera(t){{
    const rmx=splineAt(D.ref.mx,t),rmy=splineAt(D.ref.my,t),omx=splineAt(D.other.mx,t),omy=splineAt(D.other.my,t);
    camX=(rmx+omx)*0.5;camY=(rmy+omy)*0.5;
    camAng=sampleAt(D.ref.heading,t);
    const distCars=Math.hypot(rmx-omx,rmy-omy);
    camSpan=Math.max(24,Math.min(54,26+distCars*0.9));
  }}
  function resize(){{
    const dpr=window.devicePixelRatio||1,r=cv.getBoundingClientRect();
    cv.width=Math.max(320,Math.round(r.width*dpr));
    cv.height=Math.max(200,Math.round(r.height*dpr));
  }}
  function shadeHex(hex,amt){{
    let n=parseInt(hex.replace("#",""),16);
    if(isNaN(n))return hex;
    const clamp=v=>Math.max(0,Math.min(255,v));
    const r=clamp((n>>16)+amt),g=clamp(((n>>8)&255)+amt),b=clamp((n&255)+amt);
    return "#"+((1<<24)|(r<<16)|(g<<8)|b).toString(16).slice(1);
  }}
  function traceSmoothPath(pts){{
    if(pts.length<2)return;
    ctx.beginPath();
    ctx.moveTo(pts[0][0],pts[0][1]);
    for(let i=1;i<pts.length-1;i++){{
      const mx=(pts[i][0]+pts[i+1][0])*0.5,my=(pts[i][1]+pts[i+1][1])*0.5;
      ctx.quadraticCurveTo(pts[i][0],pts[i][1],mx,my);
    }}
    ctx.lineTo(pts[pts.length-1][0],pts[pts.length-1][1]);
  }}
  function drawF1Car(x,y,ang,steer,car,braking,isRef){{
    const col=car.color,darkCol=shadeHex(col,-52),hiCol=shadeHex(col,34);
    ctx.save();
    ctx.translate(x,y);
    ctx.rotate(ang);
    // Ground drop shadow
    ctx.fillStyle="rgba(0,0,0,0.52)";
    ctx.beginPath();ctx.ellipse(-0.1,0.18,2.9,1.25,0,0,Math.PI*2);ctx.fill();

    // Exposed carbon floor & bargeboards
    ctx.fillStyle="#0E1117";
    ctx.beginPath();
    ctx.moveTo(1.7,-0.45);ctx.lineTo(0.85,-0.92);ctx.lineTo(-1.95,-0.88);
    ctx.lineTo(-2.35,-0.45);ctx.lineTo(-2.35,0.45);ctx.lineTo(-1.95,0.88);
    ctx.lineTo(0.85,0.92);ctx.lineTo(1.7,0.45);ctx.closePath();ctx.fill();

    // 4 Pirelli tyres + steering front wheels + brake disc glow
    [[-1.65,-1.14,1.12,0.52,0],[1.22,-1.10,1.04,0.44,steer],[-1.65,0.62,1.12,0.52,0],[1.22,0.66,1.04,0.44,steer]].forEach(([tx,ty,tw,th,whAng])=>{{
      ctx.save();
      ctx.translate(tx+tw*0.5,ty+th*0.5);
      ctx.rotate(whAng);
      ctx.fillStyle="#111318";
      ctx.beginPath();ctx.roundRect(-tw*0.5,-th*0.5,tw,th,0.16);ctx.fill();
      ctx.fillStyle=car.tyre_color;
      ctx.fillRect(-tw*0.35,(ty<0?-th*0.42:th*0.30),tw*0.7,0.06);
      if(braking){{
        ctx.fillStyle="rgba(255,80,30,0.8)";
        ctx.fillRect(-0.15,(ty<0?th*0.24:-th*0.38),0.3,0.09);
      }}
      ctx.restore();
    }});

    // Suspension wishbones
    ctx.strokeStyle="#334155";ctx.lineWidth=0.11;
    ctx.beginPath();
    ctx.moveTo(1.65,-0.9);ctx.lineTo(1.45,-0.25);ctx.moveTo(1.65,0.9);ctx.lineTo(1.45,0.25);
    ctx.moveTo(-1.35,-0.9);ctx.lineTo(-1.5,-0.32);ctx.moveTo(-1.35,0.9);ctx.lineTo(-1.5,0.32);
    ctx.stroke();

    // Front wing cascade & endplates
    ctx.fillStyle=darkCol;
    ctx.beginPath();ctx.roundRect(2.12,-1.18,0.62,2.36,0.12);ctx.fill();
    ctx.fillStyle=col;
    ctx.beginPath();ctx.moveTo(2.15,-1.12);ctx.lineTo(2.74,-0.78);ctx.lineTo(2.74,0.78);ctx.lineTo(2.15,1.12);ctx.closePath();ctx.fill();
    ctx.fillStyle=hiCol;
    ctx.fillRect(2.12,-1.18,0.58,0.11);ctx.fillRect(2.12,1.07,0.58,0.11);

    // Sculpted nose cone + sidepods + tapered coke-bottle engine cover
    const grad=ctx.createLinearGradient(0,-0.8,0,0.8);
    grad.addColorStop(0,darkCol);grad.addColorStop(0.5,hiCol);grad.addColorStop(1,darkCol);
    ctx.fillStyle=grad;
    ctx.beginPath();
    ctx.moveTo(2.65,-0.11);ctx.lineTo(1.05,-0.36);ctx.lineTo(0.65,-0.78);
    ctx.quadraticCurveTo(-0.5,-0.86,-1.85,-0.36);ctx.lineTo(-2.3,-0.18);
    ctx.lineTo(-2.3,0.18);ctx.lineTo(-1.85,0.36);
    ctx.quadraticCurveTo(-0.5,0.86,0.65,0.78);ctx.lineTo(1.05,0.36);
    ctx.lineTo(2.65,0.11);ctx.closePath();ctx.fill();

    // Sidepod radiator intakes
    ctx.fillStyle="#090C11";
    ctx.beginPath();ctx.roundRect(0.45,-0.72,0.28,0.32,0.06);ctx.fill();
    ctx.beginPath();ctx.roundRect(0.45,0.40,0.28,0.32,0.06);ctx.fill();

    // Cockpit, driver helmet & Halo
    ctx.fillStyle="#0B0E14";
    ctx.beginPath();ctx.ellipse(0.18,0,0.62,0.29,0,0,Math.PI*2);ctx.fill();
    ctx.fillStyle=isRef?"#F8FAFC":"#CBD5E1";
    ctx.beginPath();ctx.arc(0.05,0,0.21,0,Math.PI*2);ctx.fill();
    ctx.fillStyle="#0F172A";ctx.fillRect(0.14,-0.13,0.10,0.26);
    ctx.strokeStyle="#1E293B";ctx.lineWidth=0.14;
    ctx.beginPath();ctx.arc(0.12,0,0.38,-1.25,1.25);ctx.moveTo(0.50,0);ctx.lineTo(0.85,0);ctx.stroke();

    // Rear wing + DRS actuator pod + ERS/brake tail light
    ctx.fillStyle=darkCol;
    ctx.beginPath();ctx.roundRect(-2.72,-0.96,0.52,1.92,0.10);ctx.fill();
    ctx.fillStyle=col;
    ctx.fillRect(-2.68,-0.92,0.22,1.84);
    ctx.fillStyle=braking?"#FF1E1E":"#7F1D1D";
    ctx.beginPath();ctx.arc(-2.74,0,braking?0.24:0.14,0,Math.PI*2);ctx.fill();
    if(braking){{
      ctx.fillStyle="rgba(255,30,30,0.45)";
      ctx.beginPath();ctx.arc(-2.74,0,0.65,0,Math.PI*2);ctx.fill();
    }}
    ctx.restore();
  }}
  function drawChase(W,H,dt){{
    const rmx=splineAt(D.ref.mx,curT),rmy=splineAt(D.ref.my,curT),rang=splineAt(D.ref.heading,curT);
    const omx=splineAt(D.other.mx,curT),omy=splineAt(D.other.my,curT),oang=splineAt(D.other.heading,curT);
    const rSpd=sampleAt(D.ref.speed,curT);
    const distCars=Math.hypot(rmx-omx,rmy-omy);

    // Spring-damped chase camera focused steadily on the battle without zoom-pumping
    const dxOther=Math.max(-10,Math.min(10,(omx-rmx)*0.45));
    const dyOther=Math.max(-10,Math.min(10,(omy-rmy)*0.45));
    const leadLook=2.5+Math.min(4.5,rSpd/90);
    const tgtX=rmx+dxOther+Math.cos(rang)*leadLook;
    const tgtY=rmy+dyOther+Math.sin(rang)*leadLook;
    const tgtAng=rang;
    const tgtSpan=Math.max(25,Math.min(42,26+rSpd*0.032));

    const kPos=1-Math.exp(-10.0*dt),kAng=1-Math.exp(-5.5*dt),kZoom=1-Math.exp(-4.5*dt);
    camX+=(tgtX-camX)*kPos;
    camY+=(tgtY-camY)*kPos;
    camAng+=(tgtAng-camAng)*kAng;
    camSpan+=(tgtSpan-camSpan)*kZoom;
    const pxPerM=Math.min(W,H)/camSpan;

    // Textured dark broadcast infield/runoff base
    ctx.fillStyle=turfPat||"#18202B";
    ctx.fillRect(0,0,W,H);

    ctx.save();
    ctx.translate(W*0.5,H*0.56);
    ctx.rotate(-camAng);
    ctx.scale(pxPerM,pxPerM);
    ctx.translate(-camX,-camY);

    if(D.world_track.length>1){{
      traceSmoothPath(D.world_track);
      ctx.lineJoin="round";ctx.lineCap="round";
      ctx.strokeStyle="#12161E";ctx.lineWidth=18.0;ctx.stroke();
      ctx.strokeStyle="#E5E7EB";ctx.lineWidth=15.0;ctx.stroke();
      ctx.setLineDash([3.2,3.2]);ctx.strokeStyle="#DC2626";ctx.lineWidth=15.0;ctx.stroke();
      ctx.setLineDash([]);
      ctx.strokeStyle="#F8FAFC";ctx.lineWidth=13.2;ctx.stroke();
      ctx.strokeStyle=tarmacPat||"#242933";ctx.lineWidth=12.4;ctx.stroke();
      ctx.strokeStyle="rgba(10,12,16,0.34)";ctx.lineWidth=6.2;ctx.stroke();
      ctx.setLineDash([2.5,5.5]);ctx.strokeStyle="rgba(255,255,255,0.12)";ctx.lineWidth=0.28;ctx.stroke();
      ctx.setLineDash([]);
      const p0=D.world_track[0],p1=D.world_track[1],dx=p1[0]-p0[0],dy=p1[1]-p0[1],ln=Math.hypot(dx,dy)||1;
      const snx=-dy/ln*6.0,sny=dx/ln*6.0;
      ctx.strokeStyle="#F8FAFC";ctx.lineWidth=0.7;
      ctx.beginPath();ctx.moveTo(p0[0]-snx,p0[1]-sny);ctx.lineTo(p0[0]+snx,p0[1]+sny);ctx.stroke();
    }}

    // Corner number trackside boards
    ctx.font="700 2.2px -apple-system,sans-serif";
    D.corners.forEach(c=>{{
      if(Math.hypot(c.mx-camX,c.my-camY)>95)return;
      ctx.save();
      ctx.translate(c.mx,c.my);ctx.rotate(camAng);
      ctx.fillStyle="rgba(15,23,42,0.82)";
      ctx.beginPath();ctx.roundRect(-2.6,-9.5,5.2,3.0,0.7);ctx.fill();
      ctx.fillStyle="#E2E8F0";ctx.textAlign="center";ctx.textBaseline="middle";
      ctx.fillText(c.label,0,-8.0);
      ctx.restore();
    }});

    const rBrk=sampleAt(D.ref.brake,curT)>20,oBrk=sampleAt(D.other.brake,curT)>20;
    const rSteer=Math.max(-0.34,Math.min(0.34,(splineAt(D.ref.heading,Math.min(maxT,curT+0.25))-rang)*1.35));
    const oSteer=Math.max(-0.34,Math.min(0.34,(splineAt(D.other.heading,Math.min(maxT,curT+0.25))-oang)*1.35));
    const overlap=distCars<3.8;
    const cars=[
      {{car:D.other,mx:omx,my:omy,ang:oang,steer:oSteer,brk:oBrk,isRef:false,alpha:overlap?0.78:1}},
      {{car:D.ref,mx:rmx,my:rmy,ang:rang,steer:rSteer,brk:rBrk,isRef:true,alpha:1}}
    ];
    cars.forEach(({{car,mx,my,ang,steer,brk,isRef,alpha}})=>{{
      const tail=[];
      for(let k=18;k>=0;k--){{
        const kt=Math.max(0,curT-k*0.14);
        tail.push([splineAt(car.mx,kt),splineAt(car.my,kt)]);
      }}
      for(let i=1;i<tail.length;i++){{
        const frac=i/tail.length;
        ctx.beginPath();ctx.moveTo(tail[i-1][0],tail[i-1][1]);ctx.lineTo(tail[i][0],tail[i][1]);
        ctx.strokeStyle=car.color;ctx.globalAlpha=(0.04+0.64*frac*frac)*alpha;
        ctx.lineWidth=0.22+0.88*frac;ctx.lineCap="round";ctx.stroke();
      }}
      ctx.globalAlpha=alpha;
      drawF1Car(mx,my,ang,steer,car,brk,isRef);
      ctx.globalAlpha=1;
    }});
    ctx.restore();

    // High-speed ambient wind/motion streaks scaling smoothly with car velocity
    if(rSpd>150){{
      const alpha=Math.min(0.22,(rSpd-150)/850);
      ctx.strokeStyle=`rgba(255,255,255,${{alpha.toFixed(3)}})`;
      ctx.lineWidth=1.2;
      for(let s=0;s<8;s++){{
        const sy=((s*73+40)%Math.round(H*0.86))+H*0.07;
        const phase=((curT*(rSpd/3.6)*18+s*190)%(W+180));
        const sx=W-phase;
        const len=18+(rSpd-150)*0.18;
        ctx.beginPath();ctx.moveTo(sx,sy);ctx.lineTo(sx+len,sy);ctx.stroke();
      }}
    }}

    // Subtle cinema vignette around edges
    const vig=ctx.createRadialGradient(W*0.5,H*0.5,Math.min(W,H)*0.28,W*0.5,H*0.5,Math.max(W,H)*0.72);
    vig.addColorStop(0,"rgba(0,0,0,0)");vig.addColorStop(1,"rgba(0,0,0,0.42)");
    ctx.fillStyle=vig;ctx.fillRect(0,0,W,H);

    // Mini track PIP at top-center
    const mw=Math.round(W*0.23),mh=Math.round(H*0.26),mx0=Math.round(W*0.5-mw*0.5),my0=10;
    ctx.save();
    ctx.fillStyle="rgba(12,16,24,0.74)";
    ctx.strokeStyle="rgba(255,255,255,0.14)";ctx.lineWidth=1;
    ctx.beginPath();ctx.roundRect(mx0,my0,mw,mh,9);ctx.fill();ctx.stroke();
    if(D.track.length>1){{
      ctx.beginPath();
      D.track.forEach((p,i)=>{{
        const x=mx0+8+p[0]*(mw-16),y=my0+6+p[1]*(mh-12);
        i?ctx.lineTo(x,y):ctx.moveTo(x,y);
      }});
      ctx.strokeStyle="rgba(226,232,240,0.72)";ctx.lineWidth=2;ctx.stroke();
    }}
    [D.other,D.ref].forEach(c=>{{
      const x=mx0+8+splineAt(c.x,curT)*(mw-16),y=my0+6+splineAt(c.y,curT)*(mh-12);
      ctx.beginPath();ctx.arc(x,y,4.2,0,Math.PI*2);ctx.fillStyle=c.color;ctx.fill();
      ctx.strokeStyle="#FFFFFF";ctx.lineWidth=1;ctx.stroke();
    }});
    ctx.restore();
  }}
  function drawMapCar(px,py,car,t,tagUp,W,H){{
    const tail=[];
    for(let k=14;k>=0;k--){{
      const kt=Math.max(0,t-k*0.25);
      tail.push([sampleAt(car.x,kt)*W,sampleAt(car.y,kt)*H]);
    }}
    for(let i=1;i<tail.length;i++){{
      ctx.beginPath();ctx.moveTo(tail[i-1][0],tail[i-1][1]);ctx.lineTo(tail[i][0],tail[i][1]);
      ctx.strokeStyle=car.color;ctx.globalAlpha=0.08+0.72*(i/tail.length);
      ctx.lineWidth=Math.max(2,W*0.0042);ctx.lineCap="round";ctx.stroke();
    }}
    ctx.globalAlpha=1;
    ctx.beginPath();ctx.arc(px,py,Math.max(6,W*0.0085),0,Math.PI*2);
    ctx.fillStyle=car.color;ctx.fill();
    ctx.lineWidth=2;ctx.strokeStyle="#ffffff";ctx.stroke();
    const dy=tagUp?-18:18,pad=6;
    ctx.font="700 "+Math.max(11,Math.round(W*0.014))+"px -apple-system,sans-serif";
    const tw=ctx.measureText(car.code).width,bw=tw+pad*2,bh=19;
    const bx=Math.min(W-bw-6,Math.max(6,px-bw/2)),by=Math.min(H-bh-6,Math.max(6,py+dy-bh/2));
    ctx.fillStyle=car.color;ctx.beginPath();ctx.roundRect(bx,by,bw,bh,6);ctx.fill();
    ctx.fillStyle="#ffffff";ctx.textAlign="center";ctx.textBaseline="middle";
    ctx.fillText(car.code,bx+bw/2,by+bh/2+0.5);
  }}
  function drawMap(W,H){{
    ctx.fillStyle="#11171F";ctx.fillRect(0,0,W,H);
    if(D.track.length>1){{
      ctx.beginPath();
      D.track.forEach((p,i)=>i?ctx.lineTo(p[0]*W,p[1]*H):ctx.moveTo(p[0]*W,p[1]*H));
      ctx.strokeStyle="{track_col}";ctx.lineWidth=Math.max(6,W*0.011);ctx.lineJoin="round";ctx.lineCap="round";ctx.stroke();
      const p0=D.track[0],p1=D.track[1],dx=p1[0]-p0[0],dy=p1[1]-p0[1],len=Math.hypot(dx,dy)||1;
      const nx=-dy/len*0.02*W,ny=dx/len*0.02*H;
      ctx.beginPath();ctx.moveTo(p0[0]*W-nx,p0[1]*H-ny);ctx.lineTo(p0[0]*W+nx,p0[1]*H+ny);
      ctx.strokeStyle="#E10600";ctx.lineWidth=3;ctx.stroke();
    }}
    ctx.font="600 "+Math.max(9,Math.round(W*0.010))+"px -apple-system,sans-serif";
    D.corners.forEach(c=>{{
      const cx=c.x*W,cy=c.y*H;
      ctx.fillStyle="{corner_bg}";ctx.beginPath();ctx.arc(cx,cy,Math.max(8,W*0.010),0,Math.PI*2);ctx.fill();
      ctx.fillStyle="{corner_fg}";ctx.textAlign="center";ctx.textBaseline="middle";
      ctx.fillText(c.label.replace("T",""),cx,cy+0.5);
    }});
    const rx=sampleAt(D.ref.x,curT)*W,ry=sampleAt(D.ref.y,curT)*H;
    const ox=sampleAt(D.other.x,curT)*W,oy=sampleAt(D.other.y,curT)*H;
    const close=Math.hypot(rx-ox,ry-oy)<38;
    drawMapCar(ox,oy,D.other,curT,!close,W,H);
    drawMapCar(rx,ry,D.ref,curT,true,W,H);
  }}
  function render(dt=0.016){{
    const W=cv.width,H=cv.height;
    ctx.clearRect(0,0,W,H);
    if(view==="chase")drawChase(W,H,dt);else drawMap(W,H);

    document.getElementById("{uid}_t").textContent=fmt(curT);
    sc.value=Math.round((curT/maxT)*1000);
    const g=sampleAt(D.gaps,curT),gp=document.getElementById("{uid}_gap");
    if(Math.abs(g)<0.005){{gp.textContent="Even";gp.style.color="{ink}";}}
    else if(g>0){{gp.textContent="▲ "+D.ref.code+" +"+g.toFixed(3)+" s";gp.style.color=D.ref.color;}}
    else{{gp.textContent="▲ "+D.other.code+" +"+Math.abs(g).toFixed(3)+" s";gp.style.color=D.other.color;}}

    [D.ref,D.other].forEach((car,i)=>{{
      document.getElementById("{uid}_v"+i).textContent=Math.round(sampleAt(car.speed,curT))+" km/h";
      document.getElementById("{uid}_g"+i).textContent=stepAt(car.gear,curT)||"-";
      const th=Math.round(sampleAt(car.throttle,curT)),br=Math.round(sampleAt(car.brake,curT));
      document.getElementById("{uid}_th"+i).textContent=th+"%";
      document.getElementById("{uid}_tb"+i).style.width=th+"%";
      document.getElementById("{uid}_br"+i).textContent=br+"%";
      document.getElementById("{uid}_bb"+i).style.width=br+"%";
      document.getElementById("{uid}_s"+i).textContent=curT>=car.duration?"Finished "+fmt(car.duration):"On lap";
    }});
  }}
  function tick(ts){{
    const dt=lastTs!==null?Math.min(0.05,(ts-lastTs)/1000):0.016;
    if(lastTs!==null && playing){{
      curT+=dt*speed;
      if(curT>=maxT){{curT=maxT;playing=false;playBtn.textContent="Replay";playBtn.classList.remove("active");}}
    }}
    lastTs=ts;render(dt);requestAnimationFrame(tick);
  }}
  playBtn.onclick=()=>{{
    if(curT>=maxT){{curT=0;snapCamera(0);}}
    playing=!playing;
    playBtn.textContent=playing?"Pause":"Play";
    playBtn.classList.toggle("active",playing);
  }};
  rstBtn.onclick=()=>{{curT=0;snapCamera(0);playing=true;playBtn.textContent="Pause";playBtn.classList.add("active");}};
  sc.oninput=()=>{{curT=(sc.value/1000)*maxT;snapCamera(curT);render(0.016);}};
  root.querySelectorAll(".spd").forEach(b=>b.onclick=()=>{{
    speed=parseFloat(b.dataset.s);
    root.querySelectorAll(".spd").forEach(x=>x.classList.toggle("active",x===b));
  }});
  root.querySelectorAll(".cam").forEach(b=>b.onclick=()=>{{
    view=b.dataset.v;
    root.querySelectorAll(".cam").forEach(x=>x.classList.toggle("active",x===b));
    render();
  }});
  new ResizeObserver(()=>{{resize();render();}}).observe(cv);
  resize();render();requestAnimationFrame(tick);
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
    # Shadow & carbon floor
    poly([(-2.5, -0.95), (1.7, -0.55), (1.7, 0.55), (-2.5, 0.95)], (12, 15, 22))
    # 4 tyres
    for tx, ty, tw, th in ((-1.7, -1.12, 1.1, 0.48), (1.2, -1.06, 1.0, 0.42),
                           (-1.7, 0.64, 1.1, 0.48), (1.2, 0.64, 1.0, 0.42)):
        poly([(tx, ty), (tx + tw, ty), (tx + tw, ty + th), (tx, ty + th)], (18, 20, 26))
        poly([(tx + 0.15, ty + 0.08), (tx + tw - 0.15, ty + 0.08),
              (tx + tw - 0.15, ty + th - 0.08), (tx + 0.15, ty + th - 0.08)], tyre_col)
    # Wings + sculpted body
    poly([(2.1, -1.16), (2.7, -0.85), (2.7, 0.85), (2.1, 1.16)], color)
    poly([(-2.65, -0.95), (-2.15, -0.95), (-2.15, 0.95), (-2.65, 0.95)], dark)
    poly([(2.6, -0.14), (0.9, -0.45), (0.4, -0.78), (-1.9, -0.35), (-2.2, 0.0),
          (-1.9, 0.35), (0.4, 0.78), (0.9, 0.45), (2.6, 0.14)], color)
    # Cockpit helmet & rear light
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
        dist_cars = math.hypot(rmx - omx, rmy - omy)
        scale = min(width, track_h) / max(25.0, min(54.0, 27.0 + dist_cars * 0.9))
        ca, sa = math.cos(-rang), math.sin(-rang)

        def to_screen(wx: float, wy: float, cam_x=cam_x, cam_y=cam_y, ca=ca, sa=sa, scale=scale) -> tuple[float, float]:
            dx, dy = wx - cam_x, wy - cam_y
            return width * 0.5 + (dx * ca - dy * sa) * scale, track_h * 0.56 + (dx * sa + dy * ca) * scale

        # Render nearby track spline in Chase Cam coordinates
        if len(world) > 1:
            near = np.hypot(world[:, 0] - cam_x, world[:, 1] - cam_y) < 160
            # Include full loop if wrapped segments span view safely
            pts = [to_screen(wx, wy) for (wx, wy), ok in zip(world, near) if ok]
            if len(pts) > 2:
                # Filter jump across disconnected segment ends
                seg = [pts[0]]
                segs = []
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
            trail = [to_screen(car["mx"][k], car["my"][k])
                     for k in range(max(0, i - 10), i + 1)]
            if len(trail) > 1:
                d.line(trail, fill=col, width=max(2, int(0.8 * scale)))
            px, py = trail[-1]
            _draw_pil_f1_car(d, px, py, ang - rang, col, tcol, scale, car["brake"][i] > 20)

        # Mini map PIP
        d.rounded_rectangle((mx0, my0, mx0 + mw, my0 + mh), radius=8, fill=(12, 16, 24), outline=(55, 65, 81))
        if len(mini_pts) > 1:
            d.line(mini_pts, fill=(203, 213, 225), width=2)
        for car, col in ((duel["other"], c_other), (duel["ref"], c_ref)):
            cx = mx0 + 8 + int(car["x"][i] * (mw - 16))
            cy = my0 + 6 + int(car["y"][i] * (mh - 12))
            d.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=col, outline=(255, 255, 255))

        # Bottom HUD strip & clock/gap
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
            d.text((side_x + 222, y_hud + 28), f"Brake {car['brake'][i]}%", fill=muted, font=font_sm)
            d.rectangle((side_x + 292, y_hud + 31, side_x + 372, y_hud + 39), fill=(48, 56, 70))
            d.rectangle((side_x + 292, y_hud + 31, side_x + 292 + int(0.8 * car["brake"][i]), y_hud + 39),
                        fill=(225, 6, 0))
        frames.append(im.quantize(colors=128))

    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=65, loop=0, optimize=True)
    return buf.getvalue()
