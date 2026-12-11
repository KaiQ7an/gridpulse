/* GridPulse Duel Player Controller
 * Orchestrates timeline transport, Three.js 3D Chase, 2D compatibility views,
 * restrained overlays toggle, Streamlit component reruns, and WebGL teardown.
 */
(function () {
  "use strict";

  const rootEl = document.getElementById("gp_duel_root");
  const stats = (window.__gpDuelStats = {
    activeRafCount: 0,
    webglInitCount: 0,
    disposeCount: 0,
    fps: 0,
    view: "3d",
    overlays: true,
    hasWebGL: false,
    drawCalls: 0,
    triangles: 0,
    surfaceCorrections: 0,
    renderer: "",
    ua: navigator.userAgent || "",
  });

  function syncStatsDom() {
    if (!rootEl) return;
    rootEl.dataset.raf = String(stats.activeRafCount);
    rootEl.dataset.webglInits = String(stats.webglInitCount);
    rootEl.dataset.disposes = String(stats.disposeCount);
    rootEl.dataset.fps = String(stats.fps);
    rootEl.dataset.view = stats.view;
    rootEl.dataset.overlays = String(stats.overlays);
    rootEl.dataset.webgl = String(stats.hasWebGL);
    rootEl.dataset.drawCalls = String(stats.drawCalls);
    rootEl.dataset.triangles = String(stats.triangles);
    rootEl.dataset.surfaceCorrections = String(stats.surfaceCorrections);
    rootEl.dataset.renderer = stats.renderer;
    rootEl.dataset.ua = stats.ua;
  }

  const stage = document.getElementById("gp_stage");
  const cv3d = document.getElementById("gp_cv_3d");
  const cv2d = document.getElementById("gp_cv_2d");
  const ctx = cv2d.getContext("2d");

  const tEl = document.getElementById("gp_t");
  const tMaxEl = document.getElementById("gp_tmax");
  const gapEl = document.getElementById("gp_gap");
  const playBtn = document.getElementById("gp_play");
  const rstBtn = document.getElementById("gp_rst");
  const ovBtn = document.getElementById("gp_ov");
  const sc = document.getElementById("gp_sc");

  // Procedural patterns for 2D Chase compatibility mode
  const grain = document.createElement("canvas");
  grain.width = 64;
  grain.height = 64;
  const gctx = grain.getContext("2d");
  gctx.fillStyle = "#565e54";
  gctx.fillRect(0, 0, 64, 64);
  for (let i = 0; i < 140; i++) {
    gctx.fillStyle = i % 2 ? "rgba(255,255,255,0.025)" : "rgba(0,0,0,0.04)";
    gctx.fillRect((i * 29) % 64, (i * 47) % 64, 2, 2);
  }
  const turfPat = ctx.createPattern(grain, "repeat");

  const tarmac = document.createElement("canvas");
  tarmac.width = 48;
  tarmac.height = 48;
  const tctx = tarmac.getContext("2d");
  tctx.fillStyle = "#3a3f47";
  tctx.fillRect(0, 0, 48, 48);
  for (let i = 0; i < 160; i++) {
    tctx.fillStyle = i % 3 ? "rgba(255,255,255,0.022)" : "rgba(0,0,0,0.06)";
    tctx.fillRect((i * 19) % 48, (i * 37) % 48, 1.5, 1.5);
  }
  const tarmacPat = ctx.createPattern(tarmac, "repeat");

  let D = null;
  let duelMotion = null;
  let dataKey = "";
  let curT = 0;
  let playing = true;
  let speed = 1;
  let view = "3d";
  let overlays = true;
  let cvDpr = 1;
  let destroyed = false;

  let rafId = null;
  let lastTs = null;
  let fpsFrames = 0;
  let fpsTimer = 0;

  // 2D Chase camera state
  let camX = 0;
  let camY = 0;
  let camAng = 0;
  let camSpan = 30;

  // World bounds for isometric maps
  let mxMin = 0;
  let mxSpan = 1;
  let myMin = 0;
  let mySpan = 1;

  // Initialize Three.js WebGL 3D engine once
  const chase3d = window.GridPulseChase3D ? window.GridPulseChase3D.create(cv3d, stats) : null;
  stats.hasWebGL = !!chase3d;
  if (!chase3d) {
    view = "2d";
    stats.view = "2d";
  }

  function sendStreamlit(type, extra) {
    try {
      if (window.parent && window.parent !== window) {
        window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type: type }, extra || {}), "*");
      }
    } catch (_e) {
      // Standalone HTML mode
    }
  }

  function syncFrameHeight() {
    sendStreamlit("streamlit:setFrameHeight", { height: document.body.scrollHeight + 4 });
  }

  function applyTheme(dark) {
    document.body.classList.toggle("theme-light", !dark);
  }

  function fmt(s) {
    const m = Math.floor(s / 60);
    const r = (s - m * 60).toFixed(3).padStart(6, "0");
    return m + ":" + r;
  }

  function indexAt(arr, t) {
    if (!arr || !arr.length) return [0, 0, 0];
    if (t <= arr[0]) return [0, 0, 0];
    if (t >= arr[arr.length - 1]) return [Math.max(0, arr.length - 2), arr.length - 1, 1];
    let lo = 0;
    let hi = arr.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (arr[mid] <= t) lo = mid;
      else hi = mid;
    }
    const f = (t - arr[lo]) / Math.max(1e-6, arr[hi] - arr[lo]);
    return [lo, hi, f];
  }

  function sampleAt(arr, t) {
    if (!D || !D.times.length) return 0;
    const idx = indexAt(D.times, t);
    return arr[idx[0]] + idx[2] * (arr[idx[1]] - arr[idx[0]]);
  }

  function stepAt(arr, t) {
    if (!D || !D.times.length) return 0;
    return arr[indexAt(D.times, t)[0]];
  }

  function shadeHex(hex, amt) {
    const n = parseInt(String(hex || "").replace("#", ""), 16);
    if (isNaN(n)) return hex;
    const cl = function (v) {
      return Math.max(0, Math.min(255, v));
    };
    return (
      "#" +
      ((1 << 24) | (cl((n >> 16) + amt) << 16) | (cl(((n >> 8) & 255) + amt) << 8) | cl((n & 255) + amt))
        .toString(16)
        .slice(1)
    );
  }

  function segColor(who) {
    if (!D) return "rgba(148,163,184,0.45)";
    const rCol = D.ref.color;
    const oCol = D.other.dashed || D.other.color.toLowerCase() === rCol.toLowerCase() ? "#F59E0B" : D.other.color;
    return who === "ref" ? rCol : who === "other" ? oCol : "rgba(148,163,184,0.45)";
  }

  function isoProject(bx, by, bw, bh) {
    const scIso = Math.min(bw / mxSpan, bh / mySpan);
    const ox = bx + (bw - mxSpan * scIso) * 0.5;
    const oy = by + (bh - mySpan * scIso) * 0.5;
    return function (mx, my) {
      return [ox + (mx - mxMin) * scIso, oy + (my - myMin) * scIso];
    };
  }

  function snapCamera(t) {
    if (!D) return;
    const p = duelMotion.pose(true, t);
    const other = duelMotion.pose(false, t);
    camX = (p.x + other.x) / 2;
    camY = (p.z + other.z) / 2;
    camAng = p.ang;
    camSpan = Math.max(35, Math.hypot(p.x-other.x,p.z-other.z)*1.5+24);
  }

  function resizeCanvases() {
    if (destroyed) return;
    cvDpr = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
    const r = stage.getBoundingClientRect();
    const cssW = Math.max(320, r.width);
    const cssH = Math.max(200, r.height);
    cv2d.width = Math.round(cssW * cvDpr);
    cv2d.height = Math.round(cssH * cvDpr);
    if (chase3d) chase3d.resize(cssW, cssH);
  }

  function drawMiniMapOverlay(W, H) {
    if (!D || !overlays) return;
    const s = cvDpr;
    const wt = D.world_track || [];
    const mw = Math.round(Math.min(180 * s, W * 0.20));
    const mh = Math.round(Math.min(112 * s, H * 0.28));
    const mx0 = Math.round(12 * s);
    const my0 = Math.round(12 * s);
    const toMini = isoProject(mx0 + 10 * s, my0 + 8 * s, mw - 20 * s, mh - 16 * s);

    ctx.save();
    ctx.fillStyle = "rgba(15, 22, 32, 0.72)";
    ctx.strokeStyle = "rgba(255, 255, 255, 0.16)";
    ctx.lineWidth = s;
    ctx.beginPath();
    ctx.roundRect(mx0, my0, mw, mh, 9 * s);
    ctx.fill();
    ctx.stroke();

    if (wt.length > 1) {
      if (D.microsectors && D.microsectors.length) {
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        D.microsectors.forEach(function (ms) {
          ctx.beginPath();
          for (let i = ms.i0; i <= ms.i1; i++) {
            const pt = toMini(wt[i][0], wt[i][1]);
            if (i === ms.i0) ctx.moveTo(pt[0], pt[1]);
            else ctx.lineTo(pt[0], pt[1]);
          }
          ctx.strokeStyle = segColor(ms.who);
          ctx.lineWidth = 2.2 * s;
          ctx.stroke();
        });
      } else {
        ctx.beginPath();
        wt.forEach(function (p, i) {
          const pt = toMini(p[0], p[1]);
          if (i) ctx.lineTo(pt[0], pt[1]);
          else ctx.moveTo(pt[0], pt[1]);
        });
        ctx.strokeStyle = "rgba(226, 232, 240, 0.78)";
        ctx.lineWidth = 2 * s;
        ctx.stroke();
      }
    }

    [D.other, D.ref].forEach(function (c) {
      const p = duelMotion.pose(c === D.ref, curT);
      const pt = toMini(p.x, p.z);
      ctx.beginPath();
      ctx.arc(pt[0], pt[1], 3.8 * s, 0, Math.PI * 2);
      ctx.fillStyle = c.color;
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.1 * s;
      ctx.stroke();
    });

    const rsNow = duelMotion.pose(true, curT).fraction * D.lap_m;
    const activeZ = (D.zones || []).find(function (z) {
      return rsNow >= z.s0 && rsNow <= z.s1;
    });
    if (activeZ) {
      const gainStr = activeZ.gain >= 0 ? "+" + activeZ.gain.toFixed(3) + "s time gained" : activeZ.gain.toFixed(3) + "s time lost";
      const txt = activeZ.type.toUpperCase() + " · " + D.ref.code + " " + gainStr;
      ctx.font = "700 " + Math.round(10.5 * s) + "px -apple-system,sans-serif";
      const tw = ctx.measureText(txt).width + 22 * s;
      const th = Math.round(22 * s);
      const px = W - tw - 12 * s;
      const py = 12 * s;
      ctx.fillStyle = "rgba(15, 22, 32, 0.80)";
      ctx.strokeStyle = "rgba(255, 255, 255, 0.16)";
      ctx.lineWidth = s;
      ctx.beginPath();
      ctx.roundRect(px, py, tw, th, th * 0.5);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = segColor(activeZ.who);
      ctx.beginPath();
      ctx.arc(px + 11 * s, py + th * 0.5, 3.2 * s, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = activeZ.gain >= 0 ? "#4ADE80" : "#FB7185";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(txt, px + 18 * s, py + th * 0.5 + 0.5);
    }
    ctx.restore();
  }

  function drawF1Car2D(x, y, ang, steer, car, braking, isRef) {
    const col = car.color;
    const darkCol = shadeHex(col, -52);
    const hiCol = shadeHex(col, 34);
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(ang);
    ctx.fillStyle = "rgba(0,0,0,0.44)";
    ctx.beginPath();
    ctx.ellipse(-0.1, 0.16, 2.85, 1.22, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#141820";
    ctx.beginPath();
    ctx.moveTo(1.7, -0.45);
    ctx.lineTo(0.85, -0.92);
    ctx.lineTo(-1.95, -0.88);
    ctx.lineTo(-2.35, -0.45);
    ctx.lineTo(-2.35, 0.45);
    ctx.lineTo(-1.95, 0.88);
    ctx.lineTo(0.85, 0.92);
    ctx.lineTo(1.7, 0.45);
    ctx.closePath();
    ctx.fill();
    [
      [-1.65, -1.14, 1.12, 0.52, 0],
      [1.22, -1.1, 1.04, 0.44, steer],
      [-1.65, 0.62, 1.12, 0.52, 0],
      [1.22, 0.66, 1.04, 0.44, steer],
    ].forEach(function (w) {
      ctx.save();
      ctx.translate(w[0] + w[2] * 0.5, w[1] + w[3] * 0.5);
      ctx.rotate(w[4]);
      ctx.fillStyle = "#1c2026";
      ctx.beginPath();
      ctx.roundRect(-w[2] * 0.5, -w[3] * 0.5, w[2], w[3], 0.16);
      ctx.fill();
      ctx.fillStyle = car.tyre_color;
      ctx.fillRect(-w[2] * 0.35, w[1] < 0 ? -w[3] * 0.42 : w[3] * 0.3, w[2] * 0.7, 0.06);
      ctx.restore();
    });
    ctx.fillStyle = darkCol;
    ctx.beginPath();
    ctx.roundRect(2.12, -1.18, 0.62, 2.36, 0.12);
    ctx.fill();
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(2.15, -1.12);
    ctx.lineTo(2.74, -0.78);
    ctx.lineTo(2.74, 0.78);
    ctx.lineTo(2.15, 1.12);
    ctx.closePath();
    ctx.fill();
    const grad = ctx.createLinearGradient(0, -0.8, 0, 0.8);
    grad.addColorStop(0, darkCol);
    grad.addColorStop(0.5, hiCol);
    grad.addColorStop(1, darkCol);
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.moveTo(2.65, -0.11);
    ctx.lineTo(1.05, -0.36);
    ctx.lineTo(0.65, -0.78);
    ctx.quadraticCurveTo(-0.5, -0.86, -1.85, -0.36);
    ctx.lineTo(-2.3, -0.18);
    ctx.lineTo(-2.3, 0.18);
    ctx.lineTo(-1.85, 0.36);
    ctx.quadraticCurveTo(-0.5, 0.86, 0.65, 0.78);
    ctx.lineTo(1.05, 0.36);
    ctx.lineTo(2.65, 0.11);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = "#11151d";
    ctx.beginPath();
    ctx.ellipse(0.18, 0, 0.62, 0.29, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = isRef ? "#e6eaf0" : "#cbd5e1";
    ctx.beginPath();
    ctx.arc(0.05, 0, 0.21, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0.14, -0.13, 0.1, 0.26);
    ctx.strokeStyle = "#1e293b";
    ctx.lineWidth = 0.14;
    ctx.beginPath();
    ctx.arc(0.12, 0, 0.38, -1.25, 1.25);
    ctx.moveTo(0.5, 0);
    ctx.lineTo(0.85, 0);
    ctx.stroke();
    ctx.fillStyle = isRef ? "#1e242d" : "#eab308";
    ctx.fillRect(-0.34, -0.16, 0.12, 0.32);
    ctx.fillStyle = darkCol;
    ctx.beginPath();
    ctx.roundRect(-2.72, -0.96, 0.52, 1.92, 0.1);
    ctx.fill();
    ctx.fillStyle = braking ? "#dc2626" : "#641c1c";
    ctx.beginPath();
    ctx.arc(-2.74, 0, braking ? 0.18 : 0.12, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawChase2D(W, H, dt) {
    const maxT = D.times[D.times.length - 1] || 1;
    const ref = duelMotion.pose(true, curT), other = duelMotion.pose(false, curT);
    const rmx = ref.x, rmy = ref.z, rang = ref.ang;
    const omx = other.x, omy = other.z, oang = other.ang;
    const rSpd = sampleAt(D.ref.speed, curT);
    const lead = 2.5 + Math.min(4.5, rSpd / 90);
    const tgtX = (rmx + omx) / 2 + Math.cos(rang) * lead;
    const tgtY = (rmy + omy) / 2 + Math.sin(rang) * lead;
    const tgtSpan = Math.max(35, Math.hypot(omx-rmx, omy-rmy) * 1.5 + 24);
    const kPos = 1 - Math.exp(-16.0 * dt);
    const kAng = 1 - Math.exp(-16.0 * dt);
    const kZoom = 1 - Math.exp(-6.0 * dt);
    camX += (tgtX - camX) * kPos;
    camY += (tgtY - camY) * kPos;
    camAng += Math.atan2(Math.sin(rang-camAng), Math.cos(rang-camAng)) * kAng;
    camSpan += (tgtSpan - camSpan) * kZoom;
    const pxPerM = Math.min(W, H) / camSpan;

    ctx.fillStyle = turfPat || "#565e54";
    ctx.fillRect(0, 0, W, H);
    ctx.save();
    ctx.translate(W * 0.5, H * 0.56);
    ctx.rotate(-camAng);
    ctx.scale(pxPerM, pxPerM);
    ctx.translate(-camX, -camY);
    const frames = duelMotion.road.frames.filter((_, i) => i % 8 === 0);
    frames.push(duelMotion.road.frames[duelMotion.road.frames.length - 1]);
    function ribbon(outside, fill) {
      ctx.beginPath();
      frames.forEach((f,i) => {
        const x=f.x-f.rx*(f.left+outside), z=f.z-f.rz*(f.left+outside);
        if(i)ctx.lineTo(x,z);else ctx.moveTo(x,z);
      });
      for(let i=frames.length-1;i>=0;i--) {
        const f=frames[i];ctx.lineTo(f.x+f.rx*(f.right+outside),f.z+f.rz*(f.right+outside));
      }
      ctx.closePath();ctx.fillStyle=fill;ctx.fill();
    }
    ribbon(2.8,"#31353c");ribbon(.9,"#d7dbe0");ribbon(0,tarmacPat||"#3a3f47");
    for(const side of [-1,1]) {
      ctx.beginPath();
      frames.forEach((f,i)=>{const width=side<0?-f.left:f.right;
        const x=f.x+f.rx*(width+side*.45),z=f.z+f.rz*(width+side*.45);
        if(i)ctx.lineTo(x,z);else ctx.moveTo(x,z);
      });
      ctx.setLineDash([3.8,3.8]);ctx.strokeStyle="#b4322b";ctx.lineWidth=.85;ctx.stroke();ctx.setLineDash([]);
    }
    const rBrk = sampleAt(D.ref.brake, curT) >= 50;
    const oBrk = sampleAt(D.other.brake, curT) >= 50;
    const rSteer = Math.max(-0.34, Math.min(0.34, (duelMotion.pose(true, Math.min(maxT, curT + 0.25)).ang - rang) * 1.35));
    const oSteer = Math.max(-0.34, Math.min(0.34, (duelMotion.pose(false, Math.min(maxT, curT + 0.25)).ang - oang) * 1.35));
    const overlap = Math.hypot(rmx - omx, rmy - omy) < 3.8;
    [
      { car: D.other, mx: omx, my: omy, ang: oang, steer: oSteer, brk: oBrk, isRef: false, alpha: overlap ? 0.65 : 1 },
      { car: D.ref, mx: rmx, my: rmy, ang: rang, steer: rSteer, brk: rBrk, isRef: true, alpha: 1 },
    ].forEach(function (item) {
      if (overlays) {
        const tail = [];
        for (let k = 14; k >= 0; k--) {
          const kt = Math.max(0, curT - k * 0.12);
          const p = duelMotion.pose(item.isRef, kt);
          tail.push([p.x, p.z]);
        }
        for (let i = 1; i < tail.length; i++) {
          const frac = i / tail.length;
          ctx.beginPath();
          ctx.moveTo(tail[i - 1][0], tail[i - 1][1]);
          ctx.lineTo(tail[i][0], tail[i][1]);
          ctx.strokeStyle = item.car.color;
          ctx.globalAlpha = 0.22 * frac * frac * item.alpha;
          ctx.lineWidth = 0.14 + 0.26 * frac;
          ctx.lineCap = "round";
          ctx.stroke();
        }
      }
      ctx.globalAlpha = item.alpha;
      drawF1Car2D(item.mx, item.my, item.ang, item.steer, item.car, item.brk, item.isRef);
      ctx.globalAlpha = 1;
    });
    ctx.restore();
    const project2D = (x,z) => {
      const dx=x-camX, dz=z-camY, c=Math.cos(camAng), s=Math.sin(camAng);
      return [(W*.5+(dx*c+dz*s)*pxPerM)/cvDpr,(H*.56+(-dx*s+dz*c)*pxPerM)/cvDpr];
    };
    drawCarLabels3D(W,H,{refScreen:project2D(rmx,rmy),otherScreen:project2D(omx,omy)});
    drawMiniMapOverlay(W, H);
  }

  function drawMapCar(toXY, px, py, car, t, tagUp, W, H, s) {
    if (overlays) {
      const tail = [];
      for (let k = 12; k >= 0; k--) {
        const kt = Math.max(0, t - k * 0.22);
        const p = duelMotion.pose(car === D.ref, kt);
        tail.push(toXY(p.x, p.z));
      }
      for (let i = 1; i < tail.length; i++) {
        ctx.beginPath();
        ctx.moveTo(tail[i - 1][0], tail[i - 1][1]);
        ctx.lineTo(tail[i][0], tail[i][1]);
        ctx.strokeStyle = car.color;
        ctx.globalAlpha = 0.06 + 0.34 * (i / tail.length);
        ctx.lineWidth = 2.6 * s;
        ctx.lineCap = "round";
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
    ctx.beginPath();
    ctx.arc(px, py, 5.8 * s, 0, Math.PI * 2);
    ctx.fillStyle = car.color;
    ctx.fill();
    ctx.lineWidth = 1.8 * s;
    ctx.strokeStyle = "#ffffff";
    ctx.stroke();
    const dy = (tagUp ? -18 : 18) * s;
    const pad = 6 * s;
    ctx.font = "700 " + Math.round(10.5 * s) + "px -apple-system,sans-serif";
    const tw = ctx.measureText(car.code).width;
    const bw = tw + pad * 2;
    const bh = 18 * s;
    const bx = Math.min(W - bw - 8 * s, Math.max(8 * s, px - bw / 2));
    const by = Math.min(H - bh - 8 * s, Math.max(8 * s, py + dy - bh / 2));
    ctx.fillStyle = car.color;
    ctx.beginPath();
    ctx.roundRect(bx, by, bw, bh, 5 * s);
    ctx.fill();
    ctx.fillStyle = "#ffffff";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(car.code, bx + bw / 2, by + bh / 2 + 0.5);
  }

  function drawFullMap(W, H) {
    const s = cvDpr;
    const wt = D.world_track || [];
    ctx.fillStyle = "#11171f";
    ctx.fillRect(0, 0, W, H);
    const toXY = isoProject(36 * s, 46 * s, W - 72 * s, H - 68 * s);
    const roadW = Math.max(5.5 * s, Math.min(10 * s, H * 0.022));

    if (wt.length > 1) {
      ctx.beginPath();
      wt.forEach(function (p, i) {
        const pt = toXY(p[0], p[1]);
        if (i) ctx.lineTo(pt[0], pt[1]);
        else ctx.moveTo(pt[0], pt[1]);
      });
      ctx.strokeStyle = "rgba(148,163,184,0.16)";
      ctx.lineWidth = roadW * 1.65;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.stroke();

      if (overlays && D.microsectors && D.microsectors.length) {
        D.microsectors.forEach(function (ms) {
          ctx.beginPath();
          for (let i = ms.i0; i <= ms.i1; i++) {
            const pt = toXY(wt[i][0], wt[i][1]);
            if (i === ms.i0) ctx.moveTo(pt[0], pt[1]);
            else ctx.lineTo(pt[0], pt[1]);
          }
          ctx.strokeStyle = segColor(ms.who);
          ctx.lineWidth = roadW;
          ctx.lineJoin = "round";
          ctx.lineCap = "round";
          ctx.stroke();
        });
      } else {
        ctx.strokeStyle = "rgba(148,163,184,0.42)";
        ctx.lineWidth = roadW;
        ctx.stroke();
      }
      const p0 = toXY(wt[0][0], wt[0][1]);
      const p1 = toXY(wt[1][0], wt[1][1]);
      const dx = p1[0] - p0[0];
      const dy = p1[1] - p0[1];
      const len = Math.hypot(dx, dy) || 1;
      const nx = (-dy / len) * 9 * s;
      const ny = (dx / len) * 9 * s;
      ctx.beginPath();
      ctx.moveTo(p0[0] - nx, p0[1] - ny);
      ctx.lineTo(p0[0] + nx, p0[1] + ny);
      ctx.strokeStyle = "#f8fafc";
      ctx.lineWidth = 2.5 * s;
      ctx.stroke();
    }

    if (overlays) {
      ctx.font = "600 " + Math.round(8.5 * s) + "px -apple-system,sans-serif";
      (D.corners || []).forEach(function (c) {
        const pt = toXY(c.mx, c.my);
        ctx.fillStyle = "rgba(15,23,42,0.88)";
        ctx.beginPath();
        ctx.arc(pt[0], pt[1], 6.8 * s, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#cbd5e1";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(c.label || "").replace("T", ""), pt[0], pt[1] + 0.5);
      });

      const placed = [];
      (D.zones || []).forEach(function (z) {
        const apt = toXY(z.mx, z.my);
        const ax = apt[0];
        const ay = apt[1];
        const col = segColor(z.who);
        const isGain = z.gain >= 0;
        const topTxt = z.type.toUpperCase() + (isGain ? "" : " · " + z.driver + " FASTER");
        const botTxt = D.ref.code + " " + (isGain ? "+" + z.gain.toFixed(3) + "s time gained" : z.gain.toFixed(3) + "s time lost");
        ctx.font = "700 " + Math.round(9 * s) + "px -apple-system,sans-serif";
        const w1 = ctx.measureText(topTxt).width;
        ctx.font = "800 " + Math.round(10 * s) + "px -apple-system,sans-serif";
        const w2 = ctx.measureText(botTxt).width;
        const bw = Math.max(w1, w2) + 18 * s;
        const bh = 31 * s;
        let bx = ax + z.nx * 46 * s - bw * 0.5;
        let by = ay + z.ny * 36 * s - bh * 0.5;
        bx = Math.max(12 * s, Math.min(W - bw - 12 * s, bx));
        by = Math.max(40 * s, Math.min(H - bh - 10 * s, by));
        for (let tries = 0; tries < 4; tries++) {
          const hit = placed.find(function (p) {
            return bx < p.x + p.w + 6 * s && bx + bw + 6 * s > p.x && by < p.y + p.h + 6 * s && by + bh + 6 * s > p.y;
          });
          if (!hit) break;
          by = by + bh + 8 * s <= H - 10 * s ? by + bh + 8 * s : Math.max(40 * s, by - bh - 8 * s);
        }
        placed.push({ x: bx, y: by, w: bw, h: bh });
        const lx = Math.max(bx, Math.min(bx + bw, ax));
        const ly = Math.max(by, Math.min(by + bh, ay));
        ctx.strokeStyle = col;
        ctx.lineWidth = 1.4 * s;
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(lx, ly);
        ctx.stroke();
        ctx.fillStyle = col;
        ctx.beginPath();
        ctx.arc(ax, ay, 3.8 * s, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#0b1018";
        ctx.lineWidth = 1.2 * s;
        ctx.stroke();
        ctx.fillStyle = "rgba(12,17,26,0.92)";
        ctx.strokeStyle = "rgba(255,255,255,0.16)";
        ctx.lineWidth = s;
        ctx.beginPath();
        ctx.roundRect(bx, by, bw, bh, 6 * s);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = col;
        ctx.beginPath();
        ctx.roundRect(bx, by, 3.5 * s, bh, [6 * s, 0, 0, 6 * s]);
        ctx.fill();
        ctx.textAlign = "left";
        ctx.textBaseline = "top";
        ctx.font = "700 " + Math.round(9 * s) + "px -apple-system,sans-serif";
        ctx.fillStyle = "#cbd5e1";
        ctx.fillText(topTxt, bx + 9 * s, by + 4 * s);
        ctx.font = "800 " + Math.round(10 * s) + "px -apple-system,sans-serif";
        ctx.fillStyle = isGain ? "#4ADE80" : "#FB7185";
        ctx.fillText(botTxt, bx + 9 * s, by + 16 * s);
      });

      if (D.microsectors && D.microsectors.length) {
        const legA = D.ref.code + " faster (gained)";
        const legB = D.other.code + " faster";
        ctx.font = "700 " + Math.round(10 * s) + "px -apple-system,sans-serif";
        const lw = Math.round(ctx.measureText(legA).width + ctx.measureText(legB).width + 48 * s);
        ctx.fillStyle = "rgba(12,17,26,0.90)";
        ctx.strokeStyle = "rgba(255,255,255,0.16)";
        ctx.lineWidth = s;
        ctx.beginPath();
        ctx.roundRect(12 * s, 10 * s, lw, 22 * s, 11 * s);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = segColor("ref");
        ctx.beginPath();
        ctx.arc(23 * s, 21 * s, 3.8 * s, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#e2e8f0";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText(legA, 31 * s, 21 * s);
        const x2 = 39 * s + ctx.measureText(legA).width;
        ctx.fillStyle = segColor("other");
        ctx.beginPath();
        ctx.arc(x2, 21 * s, 3.8 * s, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#e2e8f0";
        ctx.fillText(legB, x2 + 8 * s, 21 * s);
      } else {
        const noteTxt = "Advantage lines unavailable · telemetry quality check";
        ctx.font = "700 " + Math.round(10 * s) + "px -apple-system,sans-serif";
        const lw = Math.round(ctx.measureText(noteTxt).width + 24 * s);
        ctx.fillStyle = "rgba(12,17,26,0.90)";
        ctx.strokeStyle = "rgba(251,191,36,0.35)";
        ctx.lineWidth = s;
        ctx.beginPath();
        ctx.roundRect(12 * s, 10 * s, lw, 22 * s, 11 * s);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = "#fbbf24";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText(noteTxt, 24 * s, 21 * s);
      }
    }

    const ref = duelMotion.pose(true, curT), other = duelMotion.pose(false, curT);
    const rPt = toXY(ref.x, ref.z), oPt = toXY(other.x, other.z);
    const close = Math.hypot(rPt[0] - oPt[0], rPt[1] - oPt[1]) < 38 * s;
    drawMapCar(toXY, oPt[0], oPt[1], D.other, curT, !close, W, H, s);
    drawMapCar(toXY, rPt[0], rPt[1], D.ref, curT, true, W, H, s);
  }

  function updateHud() {
    if (!D) return;
    const maxT = D.times[D.times.length - 1] || 1;
    tEl.textContent = fmt(curT);
    sc.value = Math.round((curT / maxT) * 1000);
    const g = duelMotion.gap(curT);
    if (Math.abs(g) < 0.005) {
      gapEl.textContent = "Even";
      gapEl.style.color = "";
    } else if (g > 0) {
      gapEl.textContent = D.ref.code + " " + GridPulseMotion.signedDelta(g, true, 3) + " s vs " + D.other.code;
      gapEl.style.color = "var(--gp-ink)";
    } else {
      gapEl.textContent = D.ref.code + " " + GridPulseMotion.signedDelta(g, true, 3) + " s vs " + D.other.code;
      gapEl.style.color = "var(--gp-ink)";
    }
    gapEl.style.setProperty("--gap-team", g >= 0 ? D.ref.color : D.other.color);
    [D.ref, D.other].forEach(function (car, i) {
      document.getElementById("gp_v" + i).textContent = Math.round(sampleAt(car.speed, curT)) + " km/h";
      document.getElementById("gp_g" + i).textContent = car.has_gear === false ? "—" : stepAt(car.gear, curT) || "-";
      const thEl = document.getElementById("gp_th" + i);
      const tbEl = document.getElementById("gp_tb" + i);
      if (car.has_throttle === false) {
        thEl.textContent = "—";
        tbEl.style.width = "0%";
      } else {
        const th = Math.round(sampleAt(car.throttle, curT));
        thEl.textContent = th + "%";
        tbEl.style.width = th + "%";
      }
      const brEl = document.getElementById("gp_br" + i);
      const bbEl = document.getElementById("gp_bb" + i);
      if (car.has_brake === false) {
        brEl.textContent = "—";
        bbEl.style.width = "0%";
      } else {
        const br = Math.round(sampleAt(car.brake, curT));
        brEl.textContent = br + "%";
        bbEl.style.width = br + "%";
      }
      document.getElementById("gp_s" + i).textContent = curT >= car.duration ? "Finished " + fmt(car.duration) : "On lap";
    });
  }

  function drawCarLabels3D(W, H, proj) {
    if (!D || !proj) return;
    const s = cvDpr;
    const g = duelMotion.gap(curT);
    const gapAbs = Math.abs(g);
    const hasGap = gapAbs >= 0.005;
    const items = [
      {
        car: D.other,
        pt: proj.otherScreen,
        text: D.other.code + (hasGap ? " " + GridPulseMotion.signedDelta(g, false, 2) + "s" : ""),
        isRef: false,
      },
      {
        car: D.ref,
        pt: proj.refScreen,
        text: D.ref.code + (hasGap ? " " + GridPulseMotion.signedDelta(g, true, 2) + "s" : ""),
        isRef: true,
      },
    ].filter(function (item) {
      return !!item.pt;
    });
    if (!items.length) return;

    ctx.save();
    ctx.font = "700 " + Math.round(9.5 * s) + "px -apple-system,sans-serif";
    const bh = 17 * s;
    const boxes = items.map(function (item) {
      const px = item.pt[0] * s;
      const py = item.pt[1] * s;
      const bw = Math.round(ctx.measureText(item.text).width + 14 * s);
      const bx = Math.max(10 * s, Math.min(W - bw - 10 * s, px - bw * 0.5));
      const by = Math.max(10 * s, Math.min(H - bh - 10 * s, py - 24 * s));
      return { item: item, px: px, py: py, bx: bx, by: by, bw: bw, bh: bh };
    });

    if (boxes.length === 2) {
      const a = boxes[0];
      const b = boxes[1];
      const ox = Math.min(a.bx + a.bw, b.bx + b.bw) - Math.max(a.bx, b.bx);
      const oy = Math.min(a.by + a.bh, b.by + b.bh) - Math.max(a.by, b.by);
      if (ox > -6 * s && oy > -4 * s) {
        // Nudge both labels upward and slightly apart horizontally so neither occludes either car
        b.by = Math.max(10 * s, b.by - 20 * s);
        b.bx = Math.max(10 * s, Math.min(W - b.bw - 10 * s, b.px + 10 * s));
        a.bx = Math.max(10 * s, Math.min(W - a.bw - 10 * s, a.px - a.bw - 10 * s));
      }
    }

    boxes.forEach(function (box) {
      const col = box.item.isRef ? box.item.car.color : segColor("other");
      ctx.strokeStyle = "rgba(255,255,255,0.28)";
      ctx.lineWidth = s;
      ctx.beginPath();
      ctx.moveTo(box.px, Math.max(box.by + box.bh, box.py - 4 * s));
      ctx.lineTo(box.bx + box.bw * 0.5, box.by + box.bh);
      ctx.stroke();

      ctx.fillStyle = "rgba(12, 17, 26, 0.84)";
      ctx.strokeStyle = "rgba(255,255,255,0.18)";
      ctx.beginPath();
      ctx.roundRect(box.bx, box.by, box.bw, box.bh, 4 * s);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.roundRect(box.bx, box.by, 3.2 * s, box.bh, [4 * s, 0, 0, 4 * s]);
      ctx.fill();

      ctx.fillStyle = "#f8fafc";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(box.item.text, box.bx + 7 * s, box.by + box.bh * 0.5 + 0.5);
    });
    ctx.restore();
  }

  function renderFrame(dt, snapped) {
    if (destroyed || !D) return;
    const W = cv2d.width;
    const H = cv2d.height;
    ctx.clearRect(0, 0, W, H);

    if (view === "3d" && chase3d) {
      cv3d.style.display = "block";
      const proj = chase3d.renderFrame({
        dt: dt,
        time: curT,
        snapped: !!snapped,
        playing: playing,
        overlays: overlays,
        cssW: W / cvDpr,
        cssH: H / cvDpr,
        rSpeed: sampleAt(D.ref.speed, curT),
        oSpeed: sampleAt(D.other.speed, curT),
        rThrottle: D.ref.has_throttle === false ? 0 : sampleAt(D.ref.throttle, curT),
        oThrottle: D.other.has_throttle === false ? 0 : sampleAt(D.other.throttle, curT),
        rBrake: D.ref.has_brake === false ? 0 : sampleAt(D.ref.brake, curT),
        oBrake: D.other.has_brake === false ? 0 : sampleAt(D.other.brake, curT),
      });
      drawMiniMapOverlay(W, H);
      drawCarLabels3D(W, H, proj);
    } else if (view === "2d") {
      cv3d.style.display = "none";
      drawChase2D(W, H, dt);
    } else {
      cv3d.style.display = "none";
      drawFullMap(W, H);
    }
    updateHud();
    const ref = duelMotion.pose(true,curT), other = duelMotion.pose(false,curT);
    rootEl.dataset.refX=String(ref.x);rootEl.dataset.refZ=String(ref.z);
    rootEl.dataset.otherX=String(other.x);rootEl.dataset.otherZ=String(other.z);
    rootEl.dataset.gapSeconds=String(duelMotion.gap(curT));
    syncStatsDom();
  }

  function stopLoop() {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    stats.activeRafCount = 0;
    lastTs = null;
    syncStatsDom();
  }

  function tick(ts) {
    if (destroyed || !playing) {
      stopLoop();
      return;
    }
    const maxT = D ? D.times[D.times.length - 1] || 1 : 1;
    const dt = lastTs !== null ? Math.min(0.05, (ts - lastTs) / 1000) : 0.016;
    if (lastTs !== null) {
      curT += dt * speed;
      if (curT >= maxT) {
        curT = maxT;
        playing = false;
        playBtn.textContent = "Replay";
        playBtn.classList.remove("active");
      }
      fpsFrames += 1;
      fpsTimer += dt;
      if (fpsTimer >= 0.5) {
        stats.fps = Math.round(fpsFrames / fpsTimer);
        fpsFrames = 0;
        fpsTimer = 0;
      }
    }
    lastTs = ts;
    renderFrame(dt, false);
    if (playing && !destroyed) {
      rafId = requestAnimationFrame(tick);
      stats.activeRafCount = 1;
    } else {
      stopLoop();
    }
  }

  function startLoop() {
    if (destroyed || !playing || rafId !== null) return;
    lastTs = null;
    stats.activeRafCount = 1;
    rafId = requestAnimationFrame(tick);
  }

  function setDuelData(duel, dark) {
    if (destroyed || !duel) return;
    applyTheme(dark !== false);

    const newKey = [duel.motion_version, duel.title, duel.session, duel.lap_m, duel.ref.code, duel.other.code, duel.ref.duration, duel.other.duration].join("|");
    if (newKey === dataKey && D) {
      return;
    }
    dataKey = newKey;
    D = duel;
    gapEl.title = D.ref.code + " relative to " + D.other.code + ": negative = ahead; positive = behind.";
    duelMotion = GridPulseMotion.createDuelMotion(D);
    curT = 0;

    const wt = D.world_track || [];
    if (wt.length) {
      let x0 = wt[0][0], x1 = wt[0][0], y0 = wt[0][1], y1 = wt[0][1];
      wt.forEach(function (p) {
        if (p[0] < x0) x0 = p[0];
        if (p[0] > x1) x1 = p[0];
        if (p[1] < y0) y0 = p[1];
        if (p[1] > y1) y1 = p[1];
      });
      mxMin = x0;
      mxSpan = Math.max(1, x1 - x0);
      myMin = y0;
      mySpan = Math.max(1, y1 - y0);
    }

    tMaxEl.textContent = fmt(D.times[D.times.length - 1] || 1);
    [D.ref, D.other].forEach(function (car, i) {
      document.getElementById("gp_dot" + i).style.background = car.color;
      const tyreEl = document.getElementById("gp_tyre" + i);
      tyreEl.style.borderColor = car.tyre_color;
      tyreEl.textContent = car.tyre;
      document.getElementById("gp_lbl" + i).textContent = car.label;
      const context = document.getElementById("gp_context" + i);
      const identity = document.createElement("div");
      identity.className = "lap-identity";
      identity.textContent = (car.part ? car.part + " · " : "") + "L" + car.lap_number + " · " + fmt(car.duration);
      context.replaceChildren(identity);
      if (car.sectors) {
        const sectors = document.createElement("div");
        sectors.className = "lap-sectors";
        car.sectors.forEach(function (value, j) {
          const sector = document.createElement("span");
          sector.className = "lap-sector";
          sector.textContent = "S" + (j + 1) + " " + (value == null ? "—" : value.toFixed(3));
          sectors.appendChild(sector);
        });
        context.appendChild(sectors);
      }
    });

    if (chase3d) chase3d.setData(D, duelMotion);
    resizeCanvases();
    snapCamera(0);
    renderFrame(0.016, true);
    if (playing) startLoop();
    syncFrameHeight();
  }

  function destroy() {
    if (destroyed) return;
    destroyed = true;
    stopLoop();
    ro.disconnect();
    if (chase3d) chase3d.destroy();
    syncStatsDom();
  }

  // Bind transport, camera, overlays, and speed controls cleanly once
  playBtn.onclick = function () {
    if (!D) return;
    const maxT = D.times[D.times.length - 1] || 1;
    if (curT >= maxT) {
      curT = 0;
      snapCamera(0);
    }
    playing = !playing;
    playBtn.textContent = playing ? "Pause" : "Play";
    playBtn.classList.toggle("active", playing);
    if (playing) {
      startLoop();
    } else {
      stopLoop();
      renderFrame(0.016, true);
    }
  };

  rstBtn.onclick = function () {
    if (!D) return;
    curT = 0;
    snapCamera(0);
    playing = true;
    playBtn.textContent = "Pause";
    playBtn.classList.add("active");
    renderFrame(0.016, true);
    startLoop();
  };

  sc.oninput = function () {
    if (!D) return;
    const maxT = D.times[D.times.length - 1] || 1;
    curT = (sc.value / 1000) * maxT;
    snapCamera(curT);
    renderFrame(0.016, true);
  };

  document.querySelectorAll(".spd").forEach(function (b) {
    b.onclick = function () {
      speed = parseFloat(b.dataset.s);
      document.querySelectorAll(".spd").forEach(function (x) {
        x.classList.toggle("active", x === b);
      });
    };
  });

  document.querySelectorAll(".cam").forEach(function (b) {
    b.onclick = function () {
      const nextV = b.dataset.v;
      if ((nextV === "3d" || nextV === "close") && !chase3d) return;
      view = nextV === "close" ? "3d" : nextV;
      if(chase3d && view === "3d")chase3d.setCameraProfile(nextV === "close" ? "close" : "overview");
      rootEl.dataset.cameraProfile=nextV === "close" ? "close" : "overview";
      stats.view = nextV === "close" ? "3d-close" : view;
      document.querySelectorAll(".cam").forEach(function (x) {
        x.classList.toggle("active", x === b);
      });
      renderFrame(0.016, true);
    };
  });

  ovBtn.onclick = function () {
    overlays = !overlays;
    stats.overlays = overlays;
    ovBtn.classList.toggle("active", overlays);
    renderFrame(0.016, true);
  };

  if (!chase3d) {
    document.querySelectorAll(".cam").forEach(function (b) {
      if (b.dataset.v === "3d" || b.dataset.v === "close") b.disabled = true;
      b.classList.toggle("active", b.dataset.v === view);
    });
  }

  const ro = new ResizeObserver(function () {
    resizeCanvases();
    if (D) renderFrame(0.016, true);
    syncFrameHeight();
  });
  ro.observe(stage);

  window.addEventListener("pagehide", destroy);
  window.addEventListener("beforeunload", destroy);
  window.__gpDuelController = {
    setDuelData: setDuelData,
    destroy: destroy,
  };

  // Boot either via standalone JSON script tag or Streamlit component message handshake
  const bootEl = document.getElementById("gp-duel-boot");
  if (bootEl && bootEl.textContent) {
    try {
      const boot = JSON.parse(bootEl.textContent);
      setDuelData(boot.duel, boot.dark);
    } catch (_e) {
      // Malformed standalone boot payload
    }
  } else {
    window.addEventListener("message", function (e) {
      if (e.source === window.parent && e.data && e.data.type === "streamlit:render") {
        const args = e.data.args || {}, theme = e.data.theme;
        // Theme messages reflect frontend switches immediately; the Python hint can be stale.
        let dark = typeof args.dark === "boolean" ? args.dark : true;
        if (theme) {
          if (theme.base === "light" || theme.base === "dark") dark = theme.base === "dark";
          else if (typeof theme.backgroundColor === "string") {
            let hex = theme.backgroundColor.replace("#", "");
            if (hex.length === 3) hex = hex.split("").map(c=>c+c).join("");
            if (/^[0-9a-f]{6}$/i.test(hex)) {
              const n = parseInt(hex,16);
              dark = (.2126*(n>>16)+.7152*((n>>8)&255)+.0722*(n&255)) < 128;
            }
          }
        }
        if (args.duel) setDuelData(args.duel, dark);
      }
    });
    sendStreamlit("streamlit:componentReady", { apiVersion: 1 });
    syncFrameHeight();
  }
})();
