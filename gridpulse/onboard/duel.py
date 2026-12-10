"""Time-synchronized virtual ghost-car track duel player and animated GIF renderer."""

import html
import io
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from gridpulse.onboard.compare import aligned_distance, rotate
from gridpulse.onboard.data import DriverLap, OnboardData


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
    dx = np.gradient(x)
    dy = np.gradient(y)
    raw = np.unwrap(np.arctan2(dy, dx))
    return pd.Series(raw).rolling(7, center=True, min_periods=1).mean().to_numpy()


def _sample_lap(lap: DriverLap, rotation: float, grid_t: np.ndarray, aligned_d: np.ndarray | None = None) -> dict:
    tel = lap.telemetry.drop_duplicates("Time", keep="last").sort_values("Time").reset_index(drop=True)
    secs = _seconds(tel["Time"])
    dur = float(lap.lap_time.total_seconds()) if pd.notna(lap.lap_time) else float(secs[-1])
    clamped = np.minimum(grid_t, secs[-1])

    rx, ry = rotate(pd.to_numeric(tel["X"], errors="coerce"), pd.to_numeric(tel["Y"], errors="coerce"), rotation)
    ry = -ry  # screen Y grows downward while F1 track Y grows upward
    valid_xy = np.isfinite(rx) & np.isfinite(ry)
    vx, vy, vt = rx[valid_xy], ry[valid_xy], secs[valid_xy]
    x = np.interp(clamped, vt, vx)
    y = np.interp(clamped, vt, vy)

    def interp_channel(col: str, default: float = 0.0) -> np.ndarray:
        if col not in tel:
            return np.full_like(clamped, default)
        vals = pd.to_numeric(tel[col], errors="coerce").to_numpy(dtype=float)
        ok = np.isfinite(vals)
        return np.interp(clamped, secs[ok], vals[ok]) if ok.any() else np.full_like(clamped, default)

    speed = interp_channel("Speed")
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

    dist_raw = interp_channel("Distance")
    progress = np.interp(clamped, secs, aligned_d) if aligned_d is not None else dist_raw
    return {
        "rx": rx[valid_xy],
        "ry": ry[valid_xy],
        "x": x,
        "y": y,
        "heading": _smoothed_headings(x, y),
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


def build_track_duel(data: OnboardData, *, n_frames: int = 160,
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

    max_t = max(float(data.ref.lap_time.total_seconds()), float(data.other.lap_time.total_seconds()))
    times = np.linspace(0.0, max_t, n_frames)
    ref_s = _sample_lap(data.ref, data.rotation, times)
    other_s = _sample_lap(data.other, data.rotation, times, aligned_d=other_aligned)
    all_rx = np.concatenate([ref_s["rx"], other_s["rx"]])
    all_ry = np.concatenate([ref_s["ry"], other_s["ry"]])
    bounds = _fit_bounds(all_rx, all_ry)

    # Convert raw coordinates into true track-scale metres centered on circuit bounding box.
    path_raw_len = float(np.sum(np.hypot(np.diff(ref_s["rx"]), np.diff(ref_s["ry"])))) or 1.0
    lap_m = float(ref_tel["Distance"].max()) or path_raw_len
    m_per_unit = lap_m / path_raw_len

    def to_metres(xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return np.round((xs - bounds.cx) * m_per_unit, 2), np.round((ys - bounds.cy) * m_per_unit, 2)

    tx, ty = bounds.map_points(ref_s["rx"], ref_s["ry"])
    wmx, wmy = to_metres(ref_s["rx"], ref_s["ry"])
    step = max(1, len(tx) // 240)
    track = [[float(a), float(b)] for a, b in zip(tx[::step], ty[::step])]
    world_track = [[float(a), float(b)] for a, b in zip(wmx[::step], wmy[::step])]
    if len(track) > 1:
        track.append(track[0])
        world_track.append(world_track[0])

    cx, cy = rotate(pd.to_numeric(data.corners["X"], errors="coerce"),
                    pd.to_numeric(data.corners["Y"], errors="coerce"), data.rotation)
    cy = -cy
    cx_n, cy_n = bounds.map_points(cx, cy)
    corners = [
        {"label": f"T{int(r.Number)}{r.Letter or ''}", "x": float(px), "y": float(py)}
        for r, px, py in zip(data.corners.itertuples(), cx_n, cy_n)
        if np.isfinite(px) and np.isfinite(py)
    ]

    rx_n, ry_n = bounds.map_points(ref_s["x"], ref_s["y"])
    ox_n, oy_n = bounds.map_points(other_s["x"], other_s["y"])
    rmx, rmy = to_metres(ref_s["x"], ref_s["y"])
    omx, omy = to_metres(other_s["x"], other_s["y"])
    gaps = _live_gap(times, ref_s, other_s)

    def pack(lap: DriverLap, sample: dict, px: np.ndarray, py: np.ndarray,
             mx: np.ndarray, my: np.ndarray, color: str, dash: str, label: str) -> dict:
        return {
            "code": lap.driver,
            "label": label,
            "color": color,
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
    """Self-contained interactive 60fps Canvas virtual track duel video player (Chase Cam & Full Map)."""
    payload = json.dumps(duel, separators=(",", ":"))
    bg = "#0E1117" if dark else "#F8FAFC"
    card = "#161B26" if dark else "#FFFFFF"
    border = "rgba(255,255,255,0.10)" if dark else "rgba(15,23,42,0.12)"
    ink = "#F1F5F9" if dark else "#0F172A"
    muted = "#94A3B8" if dark else "#64748B"
    track_col = "rgba(148,163,184,0.34)" if dark else "rgba(71,85,105,0.28)"
    asphalt = "#232934" if dark else "#334155"
    corner_bg = "rgba(30,41,59,0.9)" if dark else "rgba(226,232,240,0.95)"
    corner_fg = "#CBD5E1" if dark else "#334155"
    uid = f"gp_duel_{abs(hash((duel['ref']['label'], duel['other']['label'], duel['title']))) % 10**7}"
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;}}
body{{margin:0;padding:0;background:transparent;color:{ink};}}
.wrap{{background:{card};border:1px solid {border};border-radius:14px;padding:10px 12px;}}
.top{{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:8px;}}
.clock{{font-variant-numeric:tabular-nums;font-weight:700;font-size:15px;letter-spacing:.3px;}}
.views{{display:flex;gap:4px;}}
.gap-pill{{font-variant-numeric:tabular-nums;font-weight:700;font-size:12px;padding:3px 9px;border-radius:999px;background:{bg};border:1px solid {border};}}
.stage{{position:relative;width:100%;height:315px;background:{bg};border-radius:10px;overflow:hidden;border:1px solid {border};}}
canvas{{width:100%;height:100%;display:block;}}
.hud{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px;}}
.car{{background:{bg};border:1px solid {border};border-radius:10px;padding:7px 10px;}}
.car-head{{display:flex;justify-content:space-between;align-items:center;font-weight:700;font-size:12px;margin-bottom:5px;white-space:nowrap;overflow:hidden;gap:6px;}}
.car-name{{overflow:hidden;text-overflow:ellipsis;}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px;}}
.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;font-variant-numeric:tabular-nums;align-items:center;}}
.m-lbl{{font-size:9px;color:{muted};text-transform:uppercase;letter-spacing:.4px;}}
.m-val{{font-size:13px;font-weight:700;}}
.bar-bg{{width:100%;height:5px;background:rgba(128,128,128,0.22);border-radius:99px;overflow:hidden;margin-top:2px;}}
.bar-fg{{height:100%;border-radius:99px;}}
.ctrl{{display:flex;align-items:center;gap:6px;margin-top:8px;flex-wrap:wrap;}}
button{{background:{bg};color:{ink};border:1px solid {border};border-radius:7px;padding:4px 10px;font-size:11px;font-weight:600;cursor:pointer;}}
button:hover{{border-color:{muted};}}
button.active{{background:#E10600;color:#fff;border-color:#E10600;}}
input[type=range]{{flex:1;min-width:110px;accent-color:#E10600;cursor:pointer;}}
.badge{{font-size:11px;color:{muted};}}
@media(max-width:440px){{.hud{{grid-template-columns:1fr;}}}}
</style></head><body>
<div class="wrap" id="{uid}">
  <div class="top">
    <div class="clock"><span id="{uid}_t">0:00.00</span> <span class="badge">/ <span id="{uid}_tmax"></span></span></div>
    <div class="views">
      <button class="cam active" data-v="chase">Chase Cam</button>
      <button class="cam" data-v="map">Full Map</button>
    </div>
    <div class="gap-pill" id="{uid}_gap">Even</div>
  </div>
  <div class="stage"><canvas id="{uid}_cv"></canvas></div>
  <div class="hud">
    <div class="car">
      <div class="car-head"><span class="car-name"><span class="dot" style="background:{duel['ref']['color']}"></span>{html.escape(duel['ref']['label'])}</span><span class="badge" id="{uid}_s0">On lap</span></div>
      <div class="metrics">
        <div><div class="m-lbl">Speed</div><div class="m-val" id="{uid}_v0">0</div></div>
        <div><div class="m-lbl">Gear</div><div class="m-val" id="{uid}_g0">-</div></div>
        <div><div class="m-lbl">Throttle</div><div class="m-val" id="{uid}_th0">0%</div><div class="bar-bg"><div class="bar-fg" id="{uid}_tb0" style="background:#16A34A;width:0%"></div></div></div>
        <div><div class="m-lbl">Brake</div><div class="m-val" id="{uid}_br0">0%</div><div class="bar-bg"><div class="bar-fg" id="{uid}_bb0" style="background:#E10600;width:0%"></div></div></div>
      </div>
    </div>
    <div class="car">
      <div class="car-head"><span class="car-name"><span class="dot" style="background:{duel['other']['color']}"></span>{html.escape(duel['other']['label'])}</span><span class="badge" id="{uid}_s1">On lap</span></div>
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

  function fmt(s){{const m=Math.floor(s/60),r=(s-m*60).toFixed(2).padStart(5,"0");return m+":"+r;}}
  function sampleAt(arr,t){{
    if(t<=times[0])return arr[0];
    if(t>=maxT)return arr[arr.length-1];
    let lo=0,hi=times.length-1;
    while(hi-lo>1){{const mid=(lo+hi)>>1;if(times[mid]<=t)lo=mid;else hi=mid;}}
    const f=(t-times[lo])/Math.max(1e-6,times[hi]-times[lo]);
    return arr[lo]+f*(arr[hi]-arr[lo]);
  }}
  function stepAt(arr,t){{
    let lo=0,hi=times.length-1;
    while(hi-lo>1){{const mid=(lo+hi)>>1;if(times[mid]<=t)lo=mid;else hi=mid;}}
    return arr[lo];
  }}
  function resize(){{
    const dpr=window.devicePixelRatio||1,r=cv.getBoundingClientRect();
    cv.width=Math.max(320,Math.round(r.width*dpr));
    cv.height=Math.max(200,Math.round(r.height*dpr));
  }}
  function drawF1Car(x,y,ang,color,code,isRef){{
    ctx.save();
    ctx.translate(x,y);
    ctx.rotate(ang);
    // Tyres
    ctx.fillStyle="#111827";
    [[-1.6,-1.1],[1.4,-1.1],[-1.6,0.65],[1.4,0.65]].forEach(([tx,ty])=>{{
      ctx.beginPath();ctx.roundRect(tx,ty,1.1,0.45,0.12);ctx.fill();
    }});
    // Front wing & nose
    ctx.fillStyle=color;
    ctx.beginPath();ctx.roundRect(2.1,-1.15,0.65,2.3,0.15);ctx.fill();
    ctx.beginPath();ctx.moveTo(0.2,-0.32);ctx.lineTo(2.45,-0.16);ctx.lineTo(2.45,0.16);ctx.lineTo(0.2,0.32);ctx.closePath();ctx.fill();
    // Sidepods & body
    ctx.beginPath();ctx.roundRect(-2.1,-0.78,2.55,1.56,0.45);ctx.fill();
    // Rear wing
    ctx.beginPath();ctx.roundRect(-2.65,-0.95,0.55,1.9,0.12);ctx.fill();
    // Halo cockpit detail
    ctx.fillStyle="#0F172A";
    ctx.beginPath();ctx.ellipse(0.15,0,0.65,0.32,0,0,Math.PI*2);ctx.fill();
    ctx.strokeStyle=isRef?"#FFFFFF":"#E2E8F0";ctx.lineWidth=0.14;
    ctx.beginPath();ctx.arc(0.15,0,0.42,-1.1,1.1);ctx.stroke();
    ctx.restore();
  }}
  function drawChase(W,H){{
    const rmx=sampleAt(D.ref.mx,curT),rmy=sampleAt(D.ref.my,curT),rang=sampleAt(D.ref.heading,curT);
    const omx=sampleAt(D.other.mx,curT),omy=sampleAt(D.other.my,curT),oang=sampleAt(D.other.heading,curT);
    const camX=(rmx+omx)*0.5,camY=(rmy+omy)*0.5;
    const distCars=Math.hypot(rmx-omx,rmy-omy);
    const pxPerM=Math.min(W,H)/Math.max(26,Math.min(55,28+distCars*0.9));

    ctx.save();
    ctx.translate(W*0.5,H*0.54);
    ctx.rotate(-rang);
    ctx.scale(pxPerM,pxPerM);
    ctx.translate(-camX,-camY);

    // Circuit surface + red-white kerbs
    if(D.world_track.length>1){{
      ctx.beginPath();
      D.world_track.forEach((p,i)=>i?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]));
      ctx.lineJoin="round";ctx.lineCap="round";
      ctx.strokeStyle="#FFFFFF";ctx.lineWidth=14.6;ctx.stroke();
      ctx.setLineDash([4,4]);ctx.strokeStyle="#E10600";ctx.lineWidth=14.6;ctx.stroke();
      ctx.setLineDash([]);
      ctx.strokeStyle="{asphalt}";ctx.lineWidth=12.4;ctx.stroke();
      ctx.setLineDash([3,5]);ctx.strokeStyle="rgba(255,255,255,0.16)";ctx.lineWidth=0.35;ctx.stroke();
      ctx.setLineDash([]);
    }}

    // Separate side-by-side slightly when cars overlap tightly
    const sep=distCars<4.5?1.35:0;
    const nx=-Math.sin(rang),ny=Math.cos(rang);
    const cars=[
      {{car:D.other,mx:omx-nx*sep,my:omy-ny*sep,ang:oang,isRef:false}},
      {{car:D.ref,mx:rmx+nx*sep,my:rmy+ny*sep,ang:rang,isRef:true}}
    ];
    cars.forEach(({{car,mx,my,ang,isRef}})=>{{
      const tail=[];
      for(let k=14;k>=0;k--){{
        const kt=Math.max(0,curT-k*0.18);
        tail.push([sampleAt(car.mx,kt)+(isRef?nx:-nx)*sep,sampleAt(car.my,kt)+(isRef?ny:-ny)*sep]);
      }}
      for(let i=1;i<tail.length;i++){{
        ctx.beginPath();ctx.moveTo(tail[i-1][0],tail[i-1][1]);ctx.lineTo(tail[i][0],tail[i][1]);
        ctx.strokeStyle=car.color;ctx.globalAlpha=0.1+0.7*(i/tail.length);
        ctx.lineWidth=0.85;ctx.lineCap="round";ctx.stroke();
      }}
      ctx.globalAlpha=1;
      drawF1Car(mx,my,ang,car.color,car.code,isRef);
    }});
    ctx.restore();

    // Mini track PIP at top-center
    const mw=Math.round(W*0.23),mh=Math.round(H*0.25),mx0=Math.round(W*0.5-mw*0.5),my0=10;
    ctx.save();
    ctx.fillStyle="rgba(15,23,42,0.55)";
    ctx.beginPath();ctx.roundRect(mx0,my0,mw,mh,8);ctx.fill();
    if(D.track.length>1){{
      ctx.beginPath();
      D.track.forEach((p,i)=>{{
        const x=mx0+6+p[0]*(mw-12),y=my0+4+p[1]*(mh-8);
        i?ctx.lineTo(x,y):ctx.moveTo(x,y);
      }});
      ctx.strokeStyle="rgba(255,255,255,0.65)";ctx.lineWidth=2;ctx.stroke();
    }}
    [D.other,D.ref].forEach(c=>{{
      const x=mx0+6+sampleAt(c.x,curT)*(mw-12),y=my0+4+sampleAt(c.y,curT)*(mh-8);
      ctx.beginPath();ctx.arc(x,y,4,0,Math.PI*2);ctx.fillStyle=c.color;ctx.fill();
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
  function render(){{
    const W=cv.width,H=cv.height;
    ctx.clearRect(0,0,W,H);
    if(view==="chase")drawChase(W,H);else drawMap(W,H);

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
    if(lastTs!==null && playing){{
      curT+=((ts-lastTs)/1000)*speed;
      if(curT>=maxT){{curT=maxT;playing=false;playBtn.textContent="Replay";playBtn.classList.remove("active");}}
    }}
    lastTs=ts;render();requestAnimationFrame(tick);
  }}
  playBtn.onclick=()=>{{
    if(curT>=maxT)curT=0;
    playing=!playing;
    playBtn.textContent=playing?"Pause":"Play";
    playBtn.classList.toggle("active",playing);
  }};
  rstBtn.onclick=()=>{{curT=0;playing=true;playBtn.textContent="Pause";playBtn.classList.add("active");}};
  sc.oninput=()=>{{curT=(sc.value/1000)*maxT;render();}};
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


def render_duel_gif(duel: dict, *, max_frames: int = 96, width: int = 840, height: int = 470) -> bytes:
    """Render an animated GIF of the virtual track duel for sharing/downloading."""
    bg = (14, 17, 23)
    panel = (22, 27, 38)
    track_col = (72, 84, 102)
    ink = (241, 245, 249)
    muted = (148, 163, 184)

    def hex_rgb(value: str) -> tuple[int, int, int]:
        h = value.lstrip("#")
        return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else (56, 189, 248)

    c_ref, c_other = hex_rgb(duel["ref"]["color"]), hex_rgb(duel["other"]["color"])
    font_lg = ImageFont.load_default(size=16)
    font_md = ImageFont.load_default(size=13)
    font_sm = ImageFont.load_default(size=11)

    track_h = height - 92
    base = Image.new("RGB", (width, height), bg)
    bd = ImageDraw.Draw(base)
    bd.text((18, 12), f"{duel['title']} · {duel['session']}", fill=muted, font=font_sm)
    bd.rectangle((0, track_h, width, height), fill=panel)

    pts = [(int(px * width), int(py * (track_h - 32) + 28)) for px, py in duel["track"]]
    if len(pts) > 1:
        bd.line(pts, fill=track_col, width=7, joint="curve")
        x0, y0 = pts[0]
        bd.ellipse((x0 - 5, y0 - 5, x0 + 5, y0 + 5), fill=(225, 6, 0))
    for corner in duel["corners"]:
        cx, cy = int(corner["x"] * width), int(corner["y"] * (track_h - 32) + 28)
        bd.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=(36, 44, 58))
        bd.text((cx - 5, cy - 6), corner["label"].lstrip("T"), fill=muted, font=font_sm)

    total = len(duel["times"])
    step_idx = np.linspace(0, total - 1, min(max_frames, total)).round().astype(int)
    frames = []
    for i in step_idx:
        im = base.copy()
        d = ImageDraw.Draw(im)
        t = duel["times"][i]
        m = int(t // 60)
        d.text((width - 140, 12), f"Clock  {m}:{t - m * 60:04.2f}", fill=ink, font=font_md)

        gap = duel["gaps"][i]
        if abs(gap) < 0.005:
            gap_txt, gap_col = "EVEN", ink
        elif gap > 0:
            gap_txt, gap_col = f"{duel['ref']['code']} +{gap:.3f} s", c_ref
        else:
            gap_txt, gap_col = f"{duel['other']['code']} +{abs(gap):.3f} s", c_other
        d.text((width // 2 - 55, 12), gap_txt, fill=gap_col, font=font_lg)

        for car, col, side_x in ((duel["other"], c_other, width // 2 + 12), (duel["ref"], c_ref, 18)):
            trail = [(int(car["x"][k] * width), int(car["y"][k] * (track_h - 32) + 28))
                     for k in range(max(0, i - 10), i + 1)]
            if len(trail) > 1:
                d.line(trail, fill=col, width=4)
            px, py = trail[-1]
            d.ellipse((px - 7, py - 7, px + 7, py + 7), fill=col, outline=(255, 255, 255), width=2)
            d.text((px + 10, py - 8), car["code"], fill=col, font=font_md)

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
