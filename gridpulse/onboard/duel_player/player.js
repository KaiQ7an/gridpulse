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
    carModel: "procedural",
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
    rootEl.dataset.carModel = stats.carModel;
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
  const tcamCarBtn = document.getElementById("gp_tcam_car");
  const recBtn = document.getElementById("gp_rec");
  const jumpsEl = document.getElementById("gp_jumps");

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
  let tcamTarget = "ref";
  let overlays = true;
  let cvDpr = 1;
  let destroyed = false;
  let recorder = null;
  let recChunks = [];
  let recCanvas = null;
  let recCtx = null;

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
    const oCol = D.other.color.toLowerCase() === rCol.toLowerCase() ? shadeHex(rCol, 72) : D.other.color;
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
      // Start/finish tick on mini-map
      const sf0 = toMini(wt[0][0], wt[0][1]);
      const sf1 = toMini(wt[1][0], wt[1][1]);
      const sdx = sf1[0] - sf0[0], sdy = sf1[1] - sf0[1];
      const slen = Math.hypot(sdx, sdy) || 1;
      const snx = (-sdy / slen) * 4.5 * s, sny = (sdx / slen) * 4.5 * s;
      ctx.beginPath();
      ctx.moveTo(sf0[0] - snx, sf0[1] - sny);
      ctx.lineTo(sf0[0] + snx, sf0[1] + sny);
      ctx.strokeStyle = "#f8fafc";
      ctx.lineWidth = 1.6 * s;
      ctx.stroke();
    }

    // Corner numbers on mini-map (spaced cleanly so they never clutter)
    const miniCornerPts = [];
    ctx.font = "600 " + Math.round(7.5 * s) + "px -apple-system,sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    (D.corners || []).forEach(function (c) {
      const pt = toMini(c.mx, c.my);
      if (miniCornerPts.some(function (q) { return Math.hypot(q[0] - pt[0], q[1] - pt[1]) < 15 * s; })) return;
      miniCornerPts.push(pt);
      ctx.fillStyle = "rgba(203, 213, 225, 0.72)";
      ctx.fillText(String(c.label || "").replace("T", ""), pt[0], pt[1]);
    });

    // Car dots + driver code labels on mini-map
    const miniCars = [D.other, D.ref].map(function (c) {
      const p = duelMotion.pose(c === D.ref, curT);
      const pt = toMini(p.x, p.z);
      return { car: c, x: pt[0], y: pt[1] };
    });
    miniCars.forEach(function (mc) {
      ctx.beginPath();
      ctx.arc(mc.x, mc.y, 3.8 * s, 0, Math.PI * 2);
      ctx.fillStyle = mc.car.color;
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.1 * s;
      ctx.stroke();
    });
    ctx.font = "700 " + Math.round(8.5 * s) + "px -apple-system,sans-serif";
    const closeDots = miniCars.length === 2 && Math.hypot(miniCars[0].x - miniCars[1].x, miniCars[0].y - miniCars[1].y) < 20 * s;
    miniCars.forEach(function (mc, idx) {
      const dy = closeDots ? (idx === 0 ? 10 * s : -10 * s) : -9 * s;
      const lx = Math.max(mx0 + 16 * s, Math.min(mx0 + mw - 16 * s, mc.x));
      const ly = Math.max(my0 + 9 * s, Math.min(my0 + mh - 8 * s, mc.y + dy));
      ctx.fillStyle = "rgba(10, 15, 24, 0.82)";
      ctx.beginPath();
      ctx.roundRect(lx - 13 * s, ly - 5.5 * s, 26 * s, 11 * s, 3 * s);
      ctx.fill();
      ctx.fillStyle = mc.car.color;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(mc.car.code, lx, ly + 0.5);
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
    const modes = getCarModes(curT);
    [
      { car: D.other, mx: omx, my: omy, ang: oang, steer: oSteer, brk: oBrk, isRef: false, alpha: overlap ? 0.65 : 1, mode: modes[1] },
      { car: D.ref, mx: rmx, my: rmy, ang: rang, steer: rSteer, brk: rBrk, isRef: true, alpha: 1, mode: modes[0] },
    ].forEach(function (item) {
      if (item.mode && (item.mode.sm || item.mode.ot)) {
        ctx.save();
        ctx.translate(item.mx, item.my);
        ctx.rotate(item.ang);
        if (item.mode.ot) {
          ctx.fillStyle = "rgba(168,85,247,0.45)";
          ctx.beginPath();
          ctx.ellipse(-2.95, 0, 0.72, 0.42, 0, 0, Math.PI * 2);
          ctx.fill();
        }
        if (item.mode.sm) {
          ctx.strokeStyle = "rgba(56,189,248,0.72)";
          ctx.lineWidth = 0.08;
          [-0.50, 0.50].forEach(function (wz) {
            ctx.beginPath();
            ctx.moveTo(-2.55, wz);
            ctx.lineTo(-3.65, wz);
            ctx.stroke();
          });
        }
        ctx.restore();
      }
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
    drawBroadcastTimingOverlay(W, H);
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

  function getCarModes(t) {
    if (!D || !duelMotion || !GridPulseMotion.classify2026Mode) {
      return [{ available: false, sm: false, ot: false, tag: "" }, { available: false, sm: false, ot: false, tag: "" }];
    }
    const maxT = D.times[D.times.length - 1] || 1;
    const g = duelMotion.gap(t);
    const isRaceLike = D.session === "R" || D.session === "S";
    return [true, false].map(function (isRef) {
      const car = isRef ? D.ref : D.other;
      const p0 = duelMotion.pose(isRef, t);
      const p1 = duelMotion.pose(isRef, Math.min(maxT, t + 0.15));
      const dAng = Math.atan2(Math.sin(p1.ang - p0.ang), Math.cos(p1.ang - p0.ang));
      const gapBehind = isRef ? (g > 0 ? g : 0) : (g < 0 ? -g : 0);
      const carWet = !!(D.wet || car.tyre === "I" || car.tyre === "W");
      return GridPulseMotion.classify2026Mode({
        hasThrottle: car.has_throttle !== false,
        throttle: sampleAt(car.throttle, t),
        brake: car.has_brake === false ? 0 : sampleAt(car.brake, t),
        speed: sampleAt(car.speed, t),
        turnRate: dAng,
        isRaceLike: isRaceLike,
        gapBehind: gapBehind,
        wet: carWet,
      });
    });
  }

  function updateHud() {
    if (!D) return;
    const maxT = D.times[D.times.length - 1] || 1;
    tEl.textContent = fmt(curT);
    sc.value = Math.round((curT / maxT) * 1000);
    const g = duelMotion.gap(curT);
    const modes = getCarModes(curT);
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
      const smEl = document.getElementById("gp_sm" + i);
      const otEl = document.getElementById("gp_ot" + i);
      const m = modes[i];
      const smOffWet = !!(D.wet || (m && m.smDisabled));
      if (smEl) {
        if (smOffWet) {
          smEl.className = "aero-badge sm disabled";
          smEl.textContent = "SM OFF";
          smEl.title = "Straight Mode disabled in wet conditions (rear wing locked in high downforce)";
        } else {
          smEl.className = "aero-badge sm " + (m && m.sm ? "on" : "off");
          smEl.textContent = "SM";
          smEl.title = "Straight Mode (active aero, schematic from full-throttle straight)";
        }
      }
      if (otEl) otEl.className = "aero-badge ot " + (m && m.ot ? "on" : "off");
    });
  }

  function drawCarLabels3D(W, H, proj) {
    if (!D || !proj) return;
    const s = cvDpr;
    const g = duelMotion.gap(curT);
    const modes = getCarModes(curT);
    const gapAbs = Math.abs(g);
    const hasGap = gapAbs >= 0.005;
    const refAhead = hasGap && g > 0;
    const otherAhead = hasGap && g < 0;
    const tag = function (m) {
      return m && m.tag ? " · " + m.tag : "";
    };
    const items = [
      {
        car: D.other,
        pt: proj.otherScreen,
        text: D.other.code + (otherAhead ? " " + GridPulseMotion.signedDelta(g, false, 2) + "s" : "") + tag(modes[1]),
        isRef: false,
        isAhead: otherAhead,
      },
      {
        car: D.ref,
        pt: proj.refScreen,
        text: D.ref.code + (refAhead ? " " + GridPulseMotion.signedDelta(g, true, 2) + "s" : "") + tag(modes[0]),
        isRef: true,
        isAhead: refAhead,
      },
    ].filter(function (item) {
      return !!item.pt;
    });
    if (!items.length) return;

    const pRef = duelMotion.pose(true, curT);
    const pOther = duelMotion.pose(false, curT);
    const carSep = Math.hypot(pRef.x - pOther.x, pRef.z - pOther.z);
    let prox = Math.max(0, Math.min(1, (7.5 - carSep) / 4.5));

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
        prox = Math.max(prox, 0.72);
        // Nudge both labels upward and slightly apart horizontally so neither occludes either car
        b.by = Math.max(10 * s, b.by - 20 * s);
        b.bx = Math.max(10 * s, Math.min(W - b.bw - 10 * s, b.px + 10 * s));
        a.bx = Math.max(10 * s, Math.min(W - a.bw - 10 * s, a.px - a.bw - 10 * s));
      }
    }

    boxes.forEach(function (box) {
      const col = box.item.isRef ? box.item.car.color : segColor("other");
      ctx.globalAlpha = box.item.isAhead ? (1 - 0.35 * prox) : (1 - 0.58 * prox);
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

  function sectorTimingInfo(car) {
    const secs = car.sectors || [];
    const cols = car.sector_colors || [];
    const s0 = typeof secs[0] === "number" && secs[0] > 0 ? secs[0] : null;
    const s1 = typeof secs[1] === "number" && secs[1] > 0 ? secs[1] : null;
    const s2 = typeof secs[2] === "number" && secs[2] > 0 ? secs[2] : null;
    const c0 = s0;
    const c1 = s0 != null && s1 != null ? s0 + s1 : null;
    const c2 = s2 != null ? (car.duration || (c1 != null ? c1 + s2 : null)) : null;
    const vals = [s0, s1, s2];
    const resolved = [0, 1, 2].map(function (j) {
      if (vals[j] == null) return null;
      const raw = cols[j];
      if (raw === "purple" || raw === "green" || raw === "yellow") return raw;
      return null;
    });
    return { secs: vals, cross: [c0, c1, c2], colors: resolved };
  }

  function sectorSwatchStyle(status) {
    if (status === "purple") {
      return { bg: "#9333ea", stroke: "#d8b4fe", fg: "#ffffff", bar: "#a855f7", tag: "PURPLE" };
    }
    if (status === "yellow") {
      return { bg: "#eab308", stroke: "#fef08a", fg: "#0f172a", bar: "#facc15", tag: "YLW" };
    }
    if (status !== "green") return { bg: "#475569", stroke: "#94a3b8", fg: "#fff", bar: "#94a3b8", tag: "TIME" };
    return { bg: "#16a34a", stroke: "#86efac", fg: "#ffffff", bar: "#22c55e", tag: "PB" };
  }

  function drawBroadcastTimingOverlay(W, H) {
    if (!D || !overlays) return;
    const s = cvDpr;
    const rInfo = sectorTimingInfo(D.ref);
    const oInfo = sectorTimingInfo(D.other);
    const g = duelMotion.gap(curT);
    const maxT = D.times[D.times.length - 1] || 1;
    const bothFinished = curT >= Math.max(D.ref.duration || maxT, D.other.duration || maxT) - 0.01;

    // 1. Top-center persistent F1 live gap + progressive S1/S2/S3 sector bar pod
    const narrow = W < 620 * s;
    const pw = Math.round(Math.min(264 * s, narrow ? W - 208 * s : W - 28 * s));
    const ph = Math.round(52 * s);
    const px = narrow ? Math.round(W - pw - 12 * s) : Math.round((W - pw) * 0.5);
    const py = narrow ? Math.round(38 * s) : Math.round(10 * s);

    ctx.save();
    ctx.fillStyle = "rgba(9, 13, 21, 0.84)";
    ctx.strokeStyle = "rgba(255, 255, 255, 0.17)";
    ctx.lineWidth = s;
    ctx.beginPath();
    ctx.roundRect(px, py, pw, ph, 8 * s);
    ctx.fill();
    ctx.stroke();

    const evenGap = Math.abs(g) < 0.005;
    const refAhead = !evenGap && g > 0;
    const leadCol = evenGap ? "#94a3b8" : (refAhead ? D.ref.color : segColor("other"));
    const leadCode = refAhead ? D.ref.code : D.other.code;
    const trailCode = refAhead ? D.other.code : D.ref.code;

    ctx.fillStyle = leadCol;
    ctx.beginPath();
    ctx.roundRect(px, py, 3.8 * s, 21 * s, [8 * s, 0, 0, 0]);
    ctx.fill();

    ctx.fillStyle = "rgba(148, 163, 184, 0.88)";
    ctx.font = "800 " + Math.round(8 * s) + "px -apple-system,sans-serif";
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(bothFinished ? "FINAL GAP" : "LIVE DELTA", px + 10 * s, py + 11 * s);

    ctx.textAlign = "right";
    if (evenGap) {
      ctx.fillStyle = "#f8fafc";
      ctx.font = "800 " + Math.round(11 * s) + "px -apple-system,sans-serif";
      ctx.fillText("EVEN 0.000s", px + pw - 9 * s, py + 11 * s);
    } else {
      const gapStr = "-" + Math.abs(g).toFixed(3) + "s";
      const vsStr = " vs " + trailCode;
      ctx.font = "700 " + Math.round(8.5 * s) + "px -apple-system,sans-serif";
      const vsW = ctx.measureText(vsStr).width;
      ctx.fillStyle = "rgba(148, 163, 184, 0.85)";
      ctx.fillText(vsStr, px + pw - 9 * s, py + 11 * s);

      ctx.font = "800 " + Math.round(11.5 * s) + "px -apple-system,sans-serif";
      ctx.fillStyle = "#4ade80";
      ctx.fillText(gapStr, px + pw - 9 * s - vsW - 2 * s, py + 11 * s);
      const gapW = ctx.measureText(gapStr).width;

      ctx.fillStyle = "#f8fafc";
      ctx.fillText(leadCode, px + pw - 9 * s - vsW - gapW - 7 * s, py + 11 * s);
    }

    ctx.strokeStyle = "rgba(255, 255, 255, 0.08)";
    ctx.beginPath();
    ctx.moveTo(px + 8 * s, py + 21 * s);
    ctx.lineTo(px + pw - 8 * s, py + 21 * s);
    ctx.stroke();

    // Two mini sector rows inside the top pod
    [
      { car: D.ref, info: rInfo, col: D.ref.color, ry: py + 24 * s },
      { car: D.other, info: oInfo, col: segColor("other"), ry: py + 37.5 * s },
    ].forEach(function (row) {
      ctx.fillStyle = row.col;
      ctx.beginPath();
      ctx.arc(px + 11 * s, row.ry + 4.5 * s, 2.8 * s, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = "#e2e8f0";
      ctx.font = "800 " + Math.round(8.5 * s) + "px -apple-system,sans-serif";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(row.car.code, px + 17 * s, row.ry + 5 * s);

      const barX0 = px + 47 * s;
      const availW = pw - 56 * s;
      const gapW = 4 * s;
      const segW = (availW - gapW * 2) / 3;
      const segH = 8.5 * s;

      for (let j = 0; j < 3; j++) {
        const sx = barX0 + j * (segW + gapW);
        const tEnd = row.info.cross[j];
        const tStart = j === 0 ? 0 : (row.info.cross[j - 1] || 0);
        ctx.fillStyle = "rgba(148, 163, 184, 0.16)";
        ctx.beginPath();
        ctx.roundRect(sx, row.ry + 0.5 * s, segW, segH, 2.5 * s);
        ctx.fill();

        if (tEnd != null && curT >= tEnd) {
          const sw = sectorSwatchStyle(row.info.colors[j]);
          ctx.fillStyle = sw.bar;
          ctx.beginPath();
          ctx.roundRect(sx, row.ry + 0.5 * s, segW, segH, 2.5 * s);
          ctx.fill();
          // OpenF1 publishes final segment colours without individual crossing times.
          // Reveal this thin timing strip only once the driver's sector is complete.
          const mini = row.car.timing_segments?.[j] || [];
          if (mini.length) {
            const w = segW / mini.length;
            mini.forEach(function (code, i) {
              ctx.fillStyle = MINI_STATUS[code]?.[2] || "#64748b";
              ctx.fillRect(sx + i*w, row.ry + segH + s, Math.max(0.5*s, w - s), 2.5*s);
            });
          }
          if (curT - tEnd < 0.4) {
            ctx.strokeStyle = "#ffffff";
            ctx.lineWidth = 1.3 * s;
            ctx.stroke();
            ctx.lineWidth = s;
          }
          if (row.info.secs[j] != null && segW >= 50 * s) {
            ctx.fillStyle = row.info.colors[j] === "yellow" ? "#0f172a" : "#ffffff";
            ctx.font = "800 " + Math.round(7.2 * s) + "px -apple-system,sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(row.info.secs[j].toFixed(3), sx + segW * 0.5, row.ry + 5 * s);
          }
        } else if (tEnd != null && curT > tStart) {
          const frac = Math.max(0.04, Math.min(0.98, (curT - tStart) / Math.max(0.1, tEnd - tStart)));
          ctx.fillStyle = "rgba(226, 232, 240, 0.34)";
          ctx.beginPath();
          ctx.roundRect(sx, row.ry + 0.5 * s, segW * frac, segH, 2.5 * s);
          ctx.fill();
        }
      }
    });

    // 2. F1 TV Broadcast Sector-Complete Split Comparison Popup Card (S1, S2, S3/Finish)
    let activeIdx = -1;
    let tFirst = 0;
    let tSecond = 0;
    let winEnd = 0;
    for (let k = 0; k < 3; k++) {
      const rc = rInfo.cross[k];
      const oc = oInfo.cross[k];
      if (rc == null || oc == null) continue;
      const tf = Math.min(rc, oc);
      const ts = Math.max(rc, oc);
      let nextTf = Infinity;
      if (k < 2 && rInfo.cross[k + 1] != null && oInfo.cross[k + 1] != null) {
        nextTf = Math.min(rInfo.cross[k + 1], oInfo.cross[k + 1]);
      }
      const we = k === 2 ? maxT + 10 : Math.min(nextTf - 0.25, ts + 4.2);
      if (curT >= tf && curT <= we) {
        activeIdx = k;
        tFirst = tf;
        tSecond = ts;
        winEnd = we;
      }
    }

    if (activeIdx >= 0) {
      const enterP = Math.min(1, (curT - tFirst) / 0.22);
      const easeIn = 1 - Math.pow(1 - enterP, 3);
      const fadeOut = activeIdx === 2 ? 1 : Math.min(1, Math.max(0, (winEnd - curT) / 0.42));
      const alpha = easeIn * fadeOut;

      if (alpha > 0.02) {
        const cw = Math.round(Math.min(356 * s, W - 24 * s));
        const ch = Math.round(80 * s);
        const cx = Math.round((W - cw) * 0.5);
        const baseCy = narrow ? Math.round(Math.max(132 * s, py + ph + 8 * s)) : Math.round(py + ph + 7 * s);
        const cy = Math.round(baseCy - (1 - easeIn) * 8 * s);

        ctx.globalAlpha = alpha;
        ctx.fillStyle = "rgba(8, 12, 20, 0.91)";
        const anyPurple = rInfo.colors[activeIdx] === "purple" || oInfo.colors[activeIdx] === "purple";
        ctx.strokeStyle = anyPurple ? "rgba(192, 132, 252, 0.55)" : "rgba(255, 255, 255, 0.22)";
        ctx.lineWidth = 1.2 * s;
        ctx.beginPath();
        ctx.roundRect(cx, cy, cw, ch, 9 * s);
        ctx.fill();
        ctx.stroke();

        // Header strip
        ctx.fillStyle = "rgba(255, 255, 255, 0.05)";
        ctx.beginPath();
        ctx.roundRect(cx, cy, cw, 22 * s, [9 * s, 9 * s, 0, 0]);
        ctx.fill();

        ctx.fillStyle = anyPurple ? "#a855f7" : "#e10600";
        ctx.beginPath();
        ctx.roundRect(cx + 9 * s, cy + 5.5 * s, 3.5 * s, 11 * s, 1.5 * s);
        ctx.fill();

        const hdrTitle = activeIdx === 2 ? "SECTOR 3 · LAP FINISH" : ("SECTOR " + (activeIdx + 1) + " SPLIT");
        ctx.fillStyle = "#f8fafc";
        ctx.font = "800 " + Math.round(9 * s) + "px -apple-system,sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText(hdrTitle, cx + 17 * s, cy + 11.5 * s);

        const bothCrossed = curT >= tSecond - 0.0005;
        const rCum = rInfo.cross[activeIdx];
        const oCum = oInfo.cross[activeIdx];
        ctx.textAlign = "right";
        if (bothCrossed) {
          const cumDiff = rCum - oCum;
          let verdict = "SPLIT EVEN 0.000s";
          let vCol = "#e2e8f0";
          if (Math.abs(cumDiff) >= 0.001) {
            const aheadCode = cumDiff < 0 ? D.ref.code : D.other.code;
            verdict = aheadCode + " -" + Math.abs(cumDiff).toFixed(3) + "s " + (activeIdx === 2 ? "FASTER" : "AHEAD");
            vCol = "#4ade80";
          }
          ctx.fillStyle = vCol;
          ctx.font = "800 " + Math.round(9 * s) + "px -apple-system,sans-serif";
          ctx.fillText(verdict, cx + cw - 10 * s, cy + 11.5 * s);
        } else {
          const firstCar = rCum <= oCum ? D.ref : D.other;
          const liveTick = "+" + Math.max(0, curT - tFirst).toFixed(2) + "s...";
          ctx.fillStyle = "#fcd34d";
          ctx.font = "800 " + Math.round(8.8 * s) + "px -apple-system,sans-serif";
          ctx.fillText(firstCar.code + " IN · " + liveTick, cx + cw - 10 * s, cy + 11.5 * s);
        }

        // Two driver comparison rows
        [
          { car: D.ref, info: rInfo, opp: oInfo, col: D.ref.color, ry: cy + 25 * s },
          { car: D.other, info: oInfo, opp: rInfo, col: segColor("other"), ry: cy + 52 * s },
        ].forEach(function (row) {
          const tCross = row.info.cross[activeIdx];
          const oppCross = row.opp.cross[activeIdx];
          const secVal = row.info.secs[activeIdx];
          const oppSec = row.opp.secs[activeIdx];
          const crossed = curT >= tCross - 0.0005;
          const status = row.info.colors[activeIdx];
          const sw = sectorSwatchStyle(status);

          // Team vertical stripe + driver code
          ctx.fillStyle = row.col;
          ctx.beginPath();
          ctx.roundRect(cx + 9 * s, row.ry + 2 * s, 3.5 * s, 20 * s, 1.5 * s);
          ctx.fill();

          ctx.fillStyle = "#f8fafc";
          ctx.font = "800 " + Math.round(10.5 * s) + "px -apple-system,sans-serif";
          ctx.textAlign = "left";
          ctx.textBaseline = "middle";
          ctx.fillText(row.car.code, cx + 17 * s, row.ry + 12 * s);

          // Official F1 Purple / Green / Yellow sector swatch box
          const compact = cw < 340 * s;
          const bx = cx + (compact ? 50 * s : 56 * s);
          const bw = compact ? 96 * s : 114 * s;
          const bh = 20 * s;
          const by = row.ry + 2 * s;
          if (crossed && secVal != null) {
            ctx.fillStyle = sw.bg;
            ctx.strokeStyle = curT - tCross < 0.35 ? "#ffffff" : sw.stroke;
            ctx.lineWidth = (curT - tCross < 0.35 ? 1.8 : 1.0) * s;
            ctx.beginPath();
            ctx.roundRect(bx, by, bw, bh, 4.5 * s);
            ctx.fill();
            ctx.stroke();
            ctx.lineWidth = s;

            ctx.fillStyle = sw.fg;
            ctx.font = "800 " + Math.round(7.5 * s) + "px -apple-system,sans-serif";
            ctx.textAlign = "left";
            ctx.fillText(sw.tag, bx + 7 * s, by + bh * 0.5 + 0.5);

            ctx.font = "800 " + Math.round(10.5 * s) + "px -apple-system,sans-serif";
            ctx.textAlign = "right";
            ctx.fillText(secVal.toFixed(3) + "s", bx + bw - 7 * s, by + bh * 0.5 + 0.5);
          } else {
            ctx.fillStyle = "rgba(30, 41, 59, 0.75)";
            ctx.strokeStyle = "rgba(148, 163, 184, 0.28)";
            ctx.beginPath();
            ctx.roundRect(bx, by, bw, bh, 4.5 * s);
            ctx.fill();
            ctx.stroke();
            ctx.fillStyle = "#cbd5e1";
            ctx.font = "700 " + Math.round(8.5 * s) + "px -apple-system,sans-serif";
            ctx.textAlign = "center";
            ctx.fillText("RUNNING +" + Math.max(0, curT - tFirst).toFixed(2) + "s", bx + bw * 0.5, by + bh * 0.5 + 0.5);
          }

          // Sector delta column (S1/S2/S3 head-to-head)
          const dxCol = bx + bw + (compact ? 56 * s : 68 * s);
          ctx.textAlign = "right";
          if (bothCrossed && secVal != null && oppSec != null) {
            const sDiff = secVal - oppSec;
            const sLbl = "S" + (activeIdx + 1) + " ";
            if (Math.abs(sDiff) < 0.0005) {
              ctx.fillStyle = "#cbd5e1";
              ctx.font = "700 " + Math.round(9 * s) + "px -apple-system,sans-serif";
              ctx.fillText(sLbl + "0.000s", dxCol, row.ry + 12 * s);
            } else if (sDiff < 0) {
              ctx.fillStyle = status === "purple" ? "#e9d5ff" : "#4ade80";
              ctx.font = "800 " + Math.round(9.5 * s) + "px -apple-system,sans-serif";
              ctx.fillText(sLbl + sDiff.toFixed(3) + "s", dxCol, row.ry + 12 * s);
            } else {
              ctx.fillStyle = "#fcd34d";
              ctx.font = "700 " + Math.round(9 * s) + "px -apple-system,sans-serif";
              ctx.fillText(sLbl + "+" + sDiff.toFixed(3) + "s", dxCol, row.ry + 12 * s);
            }
          }

          // Cumulative split / final lap time column (far right)
          const rxCol = cx + cw - 10 * s;
          if (crossed) {
            if (!bothCrossed || tCross <= oppCross + 0.0005) {
              ctx.fillStyle = "#f8fafc";
              ctx.font = "800 " + Math.round(9.5 * s) + "px -apple-system,sans-serif";
              ctx.fillText(activeIdx === 2 ? fmt(tCross) : ("Split " + tCross.toFixed(3)), rxCol, row.ry + 12 * s);
            } else {
              ctx.fillStyle = "#fda4af";
              ctx.font = "800 " + Math.round(9.5 * s) + "px -apple-system,sans-serif";
              ctx.fillText("+" + (tCross - oppCross).toFixed(3) + "s", rxCol, row.ry + 12 * s);
            }
          }
        });
      }
    }
    ctx.restore();
  }

  function drawTcamHudOverlay(W, H, modes) {
    if (!D || !overlays || stats.view !== "3d-tcam") return;
    const isOther = tcamTarget === "other";
    const car = isOther ? D.other : D.ref;
    const mode = isOther ? modes[1] : modes[0];
    const spd = Math.round(sampleAt(car.speed, curT));
    const gear = car.has_gear === false ? "—" : (stepAt(car.gear, curT) || "-");
    const thr = car.has_throttle === false ? 0 : Math.max(0, Math.min(100, sampleAt(car.throttle, curT)));
    const brk = car.has_brake === false ? 0 : Math.max(0, Math.min(100, sampleAt(car.brake, curT)));
    const s = cvDpr;
    const pw = Math.min(W - 24 * s, 304 * s);
    const ph = 42 * s;
    const px = (W - pw) * 0.5;
    const py = H - ph - 12 * s;

    ctx.save();
    ctx.fillStyle = "rgba(10, 14, 22, 0.78)";
    ctx.strokeStyle = "rgba(255, 255, 255, 0.18)";
    ctx.lineWidth = s;
    ctx.beginPath();
    ctx.roundRect(px, py, pw, ph, 10 * s);
    ctx.fill();
    ctx.stroke();

    // Team accent stripe
    ctx.fillStyle = car.color || "#38bdf8";
    ctx.beginPath();
    ctx.roundRect(px, py, 4 * s, ph, [10 * s, 0, 0, 10 * s]);
    ctx.fill();

    // Driver code + T-CAM tag
    ctx.fillStyle = "#f8fafc";
    ctx.font = "800 " + Math.round(11 * s) + "px -apple-system,sans-serif";
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(car.code, px + 11 * s, py + 15 * s);
    ctx.fillStyle = "rgba(148, 163, 184, 0.85)";
    ctx.font = "700 " + Math.round(7.5 * s) + "px -apple-system,sans-serif";
    ctx.fillText("T-CAM", px + 11 * s, py + 29 * s);

    // Speed & Gear
    ctx.fillStyle = "#f8fafc";
    ctx.font = "800 " + Math.round(15 * s) + "px -apple-system,sans-serif";
    ctx.textAlign = "right";
    ctx.fillText(String(spd), px + 104 * s, py + 18 * s);
    ctx.fillStyle = "rgba(148, 163, 184, 0.85)";
    ctx.font = "600 " + Math.round(7.5 * s) + "px -apple-system,sans-serif";
    ctx.fillText("KM/H", px + 104 * s, py + 31 * s);

    ctx.fillStyle = "#f8fafc";
    ctx.font = "800 " + Math.round(14 * s) + "px -apple-system,sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("G" + gear, px + 132 * s, py + 21 * s);

    // Throttle & Brake bars
    const bx = px + 154 * s;
    const bw = 82 * s;
    ctx.fillStyle = "rgba(148, 163, 184, 0.22)";
    ctx.beginPath();
    ctx.roundRect(bx, py + 11 * s, bw, 6 * s, 3 * s);
    ctx.roundRect(bx, py + 24 * s, bw, 6 * s, 3 * s);
    ctx.fill();
    ctx.fillStyle = "#22c55e";
    ctx.beginPath();
    ctx.roundRect(bx, py + 11 * s, bw * (thr / 100), 6 * s, 3 * s);
    ctx.fill();
    ctx.fillStyle = "#ef4444";
    ctx.beginPath();
    ctx.roundRect(bx, py + 24 * s, bw * (brk / 100), 6 * s, 3 * s);
    ctx.fill();

    // SM / OT lamps
    const smDisabled = !!(D.wet || (mode && mode.smDisabled));
    const lamps = [
      { txt: "SM", on: !smDisabled && !!(mode && mode.sm), disabled: smDisabled, bg: "rgba(14,165,233,0.3)", fg: "#38bdf8", x: px + pw - 56 * s },
      { txt: "OT", on: !!(mode && mode.ot), disabled: false, bg: "rgba(168,85,247,0.34)", fg: "#e9d5ff", x: px + pw - 29 * s },
    ];
    ctx.font = "800 " + Math.round(8.5 * s) + "px -apple-system,sans-serif";
    ctx.textAlign = "center";
    lamps.forEach(function (l) {
      ctx.fillStyle = l.on ? l.bg : (l.disabled ? "rgba(30,58,138,0.22)" : "rgba(100,116,139,0.14)");
      ctx.strokeStyle = l.on ? l.fg : (l.disabled ? "rgba(96,165,250,0.34)" : "rgba(148,163,184,0.22)");
      ctx.beginPath();
      ctx.roundRect(l.x, py + 12 * s, 23 * s, 18 * s, 4 * s);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = l.on ? l.fg : (l.disabled ? "rgba(147,197,253,0.58)" : "rgba(148,163,184,0.45)");
      ctx.fillText(l.txt, l.x + 11.5 * s, py + 21.5 * s);
      if (l.disabled) {
        ctx.strokeStyle = "rgba(248,113,113,0.72)";
        ctx.lineWidth = 1.25 * s;
        ctx.beginPath();
        ctx.moveTo(l.x + 4 * s, py + 26 * s);
        ctx.lineTo(l.x + 19 * s, py + 16 * s);
        ctx.stroke();
        ctx.lineWidth = s;
      }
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
      const modes = getCarModes(curT);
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
        rMode: modes[0],
        oMode: modes[1],
      });
      drawMiniMapOverlay(W, H);
      drawCarLabels3D(W, H, proj);
      drawBroadcastTimingOverlay(W, H);
      drawTcamHudOverlay(W, H, modes);
    } else if (view === "2d") {
      cv3d.style.display = "none";
      drawChase2D(W, H, dt);
      if (D && D.wet) drawRainOverlay2D(W, H, curT);
    } else {
      cv3d.style.display = "none";
      drawFullMap(W, H);
    }
    updateHud();
    if (recorder && recorder.state === "recording" && recCanvas && recCtx) {
      recCtx.clearRect(0, 0, recCanvas.width, recCanvas.height);
      if (view === "3d" && chase3d) recCtx.drawImage(cv3d, 0, 0, recCanvas.width, recCanvas.height);
      recCtx.drawImage(cv2d, 0, 0, recCanvas.width, recCanvas.height);
    }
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

  function drawRainOverlay2D(W, H, t) {
    ctx.save();
    ctx.strokeStyle = "rgba(186, 230, 253, 0.28)";
    ctx.lineWidth = Math.max(1, cvDpr * 1.1);
    const count = 90;
    for (let i = 0; i < count; i++) {
      const seed = (i * 9301 + 49297) % 233280;
      const rx = ((seed / 233280) * W + t * 140 + i * 17) % W;
      const ry = (((seed * 7) % 233280) / 233280 * H + t * 620 + i * 31) % H;
      ctx.beginPath();
      ctx.moveTo(rx, ry);
      ctx.lineTo(rx - 5 * cvDpr, ry + 18 * cvDpr);
      ctx.stroke();
    }
    ctx.restore();
  }

  const MINI_STATUS = {
    2048: ["yellow", "Slower", "#e5b92e"], 2049: ["green", "Personal best", "#19ac73"],
    2051: ["purple", "Session best", "#ae63e8"], 2064: ["pit", "Pit lane", "#8894a6"],
  };

  function renderMiniSectors() {
    const panel = document.getElementById("gp_segments");
    panel.replaceChildren();
    panel.hidden = !/qualif|shootout/i.test(D.session || "");
    if (panel.hidden) return;

    function element(tag, cls, text) {
      const el = document.createElement(tag);
      el.className = cls;
      if (text != null) el.textContent = text;
      return el;
    }

    const cars = [D.ref, D.other];
    const counts = [0, 1, 2].map(i => Math.max(...cars.map(c => (c.timing_segments?.[i] || []).length)));
    panel.append(element("strong", "mini-title", "Mini-sectors"));
    if (counts.some(Boolean)) {
      const legend = element("div", "mini-legend");
      legend.append(element("span", "", "OpenF1 · completed laps"));
      [...Object.values(MINI_STATUS), ["unknown", "Unavailable"]].forEach(([cls, label]) => {
        const key = element("span", "mini-key", label);
        key.prepend(element("i", "mini-cell " + cls));
        legend.append(key);
      });
      panel.append(legend);
      const grid = element("div", "mini-grid");
      grid.style.gridTemplateColumns = "3em " + counts.map(n => "minmax(0," + Math.max(1,n) + "fr)").join(" ");
      grid.append(element("span", ""));
      counts.forEach((_, i) => {
        const heading = element("div", "mini-heading", "S" + (i + 1));
        const times = cars.map(car => car.sectors?.[i]);
        if (times.every(t => Number.isFinite(t) && t > 0)) {
          const milliseconds = Math.round(times[0]*1000) - Math.round(times[1]*1000);
          const winner = milliseconds < 0 ? cars[0] : cars[1];
          const gap = milliseconds === 0 ? "Even" : winner.code + " −" + (Math.abs(milliseconds)/1000).toFixed(3);
          heading.append(element("span", "mini-split", gap));
          heading.title = "Difference in recorded sector times (seconds)";
        }
        grid.append(heading);
      });
      cars.forEach(car => {
        const driver = element("b", "mini-driver", car.code);
        driver.style.borderColor = car.color;
        grid.append(driver);
        counts.forEach((n, i) => {
          const group = element("div", "mini-group");
          const values = car.timing_segments?.[i] || [];
          group.style.gridTemplateColumns = "repeat(" + Math.max(n, 1) + ",minmax(0,1fr))";
          values.forEach((code, j) => {
            const [cls, label] = MINI_STATUS[code] || ["unknown", "Unavailable"];
            const cell = element("i", "mini-cell " + cls);
            cell.title = car.code + " · S" + (i + 1) + " · " + (j + 1) + " · " + label;
            group.append(cell);
          });
          if (!values.length) group.append(element("span", "mini-missing", "—"));
          group.setAttribute("role", "img");
          group.setAttribute("aria-label", car.code + " S" + (i+1) + ": " +
            (values.map(code => MINI_STATUS[code]?.[1] || "Unavailable").join(", ") || "Unavailable"));
          grid.append(group);
        });
      });
      panel.append(grid);
    }
    const segments = D.microsectors || [];
    if (segments.length) {
      panel.append(element("div", "mini-legend", "GPS comparison · " + segments.length +
        " equal distances · driver colour shows who gained · select to replay"));
      const strip = element("div", "mini-strip");
      segments.forEach((ms, i) => {
        const button = element("button", "mini-jump");
        button.type = "button";
        button.style.background = segColor(ms.who);
        const faster = ms.who === "even" ? "Even within 0.004 s" : D[ms.who].code + " faster by " + Math.abs(ms.gain).toFixed(3) + " s";
        button.title = "M" + (i + 1) + " · " + ms.s0 + "–" + ms.s1 + " m · " + faster;
        button.setAttribute("aria-label", button.title);
        button.onclick = function () {
          curT = ms.ref_start;
          renderFrame(0, true);
        };
        strip.append(button);
      });
      panel.append(strip);
    } else if (!counts.some(Boolean)) {
      panel.append(element("div", "mini-legend", "Mini-sector timing unavailable for these laps."));
    }
  }

  function setDuelData(duel, dark) {
    if (destroyed || !duel) return;
    applyTheme(dark !== false);

    const newKey = [duel.motion_version, duel.title, duel.session, duel.wet ? 1 : 0, duel.lap_m, duel.ref.code, duel.other.code, duel.ref.duration, duel.other.duration, duel.ref.lap_number, duel.other.lap_number, duel.ref.part, duel.other.part, JSON.stringify([duel.ref.timing_segments, duel.other.timing_segments, duel.ref.sector_colors, duel.other.sector_colors])].join("|");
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

    renderMiniSectors();
    tMaxEl.textContent = fmt(D.times[D.times.length - 1] || 1);
    const wetEl = document.getElementById("gp_wet");
    if (wetEl) {
      const is2026Plus = !/^20(1\d|2[0-5])\b/.test(D.title || "");
      wetEl.style.display = D.wet ? "inline-flex" : "none";
      wetEl.textContent = D.wet && is2026Plus ? "🌧 WET · SM OFF" : "🌧 WET";
      const baseNote = D.weather_note || "Wet track conditions";
      wetEl.title = is2026Plus ? baseNote + " · Straight Mode (SM) disabled" : baseNote;
    }
    [D.ref, D.other].forEach(function (car, i) {
      document.getElementById("gp_dot" + i).style.background = car.color;
      const tyreEl = document.getElementById("gp_tyre" + i);
      tyreEl.style.borderColor = car.tyre_color;
      tyreEl.textContent = car.tyre;
      document.getElementById("gp_lbl" + i).textContent = car.label;
      const context = document.getElementById("gp_context" + i);
      const identity = document.createElement("div");
      identity.className = "lap-identity";
      const hasLapInLabel = /\bL\d+\b/.test(car.label || "");
      const idParts = [];
      if (car.part) idParts.push(car.part);
      if (!hasLapInLabel && car.lap_number != null) idParts.push("L" + car.lap_number);
      idParts.push(fmt(car.duration));
      identity.textContent = idParts.join(" · ");
      context.replaceChildren(identity);
      if (car.sectors) {
        const sInfo = sectorTimingInfo(car);
        const sectors = document.createElement("div");
        sectors.className = "lap-sectors";
        car.sectors.forEach(function (value, j) {
          const sector = document.createElement("span");
          const colStatus = sInfo.colors[j];
          sector.className = "lap-sector" + (colStatus ? " sec-" + colStatus : "");
          sector.textContent = "S" + (j + 1) + " " + (value == null ? "—" : value.toFixed(3));
          sectors.appendChild(sector);
        });
        context.appendChild(sectors);
      }
    });

    function syncTcamButton() {
      if (!tcamCarBtn || !D) return;
      const onTcam = stats.view === "3d-tcam";
      tcamCarBtn.style.display = onTcam ? "inline-flex" : "none";
      const code = tcamTarget === "other" ? D.other.code : D.ref.code;
      tcamCarBtn.textContent = "⇄ " + code;
    }

    function timeForDistance(targetM) {
      if (!D || !D.ref || !D.ref.s || !D.times || !D.times.length) return 0;
      const arr = D.ref.s;
      for (let i = 0; i < arr.length; i++) {
        if (arr[i] >= targetM) return D.times[i];
      }
      return D.times[D.times.length - 1] || 0;
    }

    function buildJumpChips() {
      if (!jumpsEl || !D) return;
      jumpsEl.replaceChildren();
      const maxT = D.times[D.times.length - 1] || 1;
      const targets = [{ label: "Start", t: 0 }];
      const rCross = sectorTimingInfo(D.ref).cross;
      const oCross = sectorTimingInfo(D.other).cross;
      if (rCross[0] != null && oCross[0] != null) {
        targets.push({ label: "S1 Split", t: Math.max(0, Math.min(rCross[0], oCross[0]) - 0.9), title: "Jump just before Sector 1 split" });
      }
      if (rCross[1] != null && oCross[1] != null) {
        targets.push({ label: "S2 Split", t: Math.max(0, Math.min(rCross[1], oCross[1]) - 0.9), title: "Jump just before Sector 2 split" });
      }
      if (rCross[2] != null && oCross[2] != null) {
        targets.push({ label: "Finish", t: Math.max(0, Math.min(rCross[2], oCross[2]) - 1.1), title: "Jump just before Sector 3 & Finish split" });
      }
      const zones = (D.zones || []).slice(0, 5);
      zones.forEach(function (z) {
        const tm = Math.max(0, timeForDistance(z.s0 || 0) - 1.0);
        const tag = z.type ? z.type.replace(/corner/i, "").trim() : "Zone";
        const delta = z.gain != null ? " " + (z.gain >= 0 ? "+" : "") + z.gain.toFixed(2) + "s" : "";
        targets.push({ label: tag + delta, t: Math.min(maxT, tm), title: (z.type || "") + " (" + D.ref.code + delta + ")" });
      });
      if (!zones.length && D.corners && D.corners.length) {
        const step = Math.max(1, Math.floor(D.corners.length / 5));
        for (let i = 0; i < D.corners.length && targets.length < 8; i += step) {
          const c = D.corners[i];
          targets.push({ label: c.label || ("T" + (i + 1)), t: Math.max(0, timeForDistance(c.d || 0) - 1.2) });
        }
      }
      if (targets.length <= 1) return;
      const lbl = document.createElement("span");
      lbl.className = "jumps-lbl";
      lbl.textContent = "Jump:";
      jumpsEl.appendChild(lbl);
      targets.forEach(function (item) {
        const btn = document.createElement("button");
        btn.className = "jump-chip";
        btn.textContent = item.label;
        if (item.title) btn.title = item.title;
        btn.onclick = function () {
          curT = Math.max(0, Math.min(maxT, item.t));
          snapCamera(curT);
          renderFrame(0.016, true);
        };
        jumpsEl.appendChild(btn);
      });
    }

    if (chase3d) chase3d.setData(D, duelMotion);
    syncTcamButton();
    buildJumpChips();
    resizeCanvases();
    snapCamera(0);
    renderFrame(0.016, true);
    if (playing) startLoop();
    syncFrameHeight();
  }

  function stopRecording() {
    if (recorder && recorder.state === "recording") {
      try {
        recorder.stop();
      } catch (_e) {
        // Ignore already-stopped recorder
      }
    }
    if (recBtn) {
      recBtn.classList.remove("recording");
      recBtn.textContent = "● Rec";
    }
  }

  function destroy() {
    if (destroyed) return;
    destroyed = true;
    stopRecording();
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
      const is3dMode = nextV === "3d" || nextV === "close" || nextV === "drone" || nextV === "tcam";
      if (is3dMode && !chase3d) return;
      view = is3dMode ? "3d" : nextV;
      const profile = nextV === "close" ? "close" : nextV === "drone" ? "drone" : nextV === "tcam" ? "tcam" : "overview";
      if (chase3d && view === "3d") chase3d.setCameraProfile(profile);
      rootEl.dataset.cameraProfile = profile;
      stats.view = nextV === "close" ? "3d-close" : nextV === "drone" ? "3d-drone" : nextV === "tcam" ? "3d-tcam" : view;
      document.querySelectorAll(".cam").forEach(function (x) {
        x.classList.toggle("active", x === b);
      });
      if (tcamCarBtn && D) {
        tcamCarBtn.style.display = stats.view === "3d-tcam" ? "inline-flex" : "none";
        tcamCarBtn.textContent = "⇄ " + (tcamTarget === "other" ? D.other.code : D.ref.code);
      }
      renderFrame(0.016, true);
    };
  });

  if (tcamCarBtn) {
    tcamCarBtn.onclick = function () {
      if (!D || !chase3d) return;
      tcamTarget = tcamTarget === "ref" ? "other" : "ref";
      if (typeof chase3d.setTcamTarget === "function") chase3d.setTcamTarget(tcamTarget);
      tcamCarBtn.textContent = "⇄ " + (tcamTarget === "other" ? D.other.code : D.ref.code);
      renderFrame(0.016, true);
    };
  }

  if (recBtn) {
    if (typeof MediaRecorder === "undefined" || typeof HTMLCanvasElement.prototype.captureStream !== "function") {
      recBtn.style.display = "none";
    } else {
      recBtn.onclick = function () {
        if (!D) return;
        if (recorder && recorder.state === "recording") {
          stopRecording();
          return;
        }
        recCanvas = document.createElement("canvas");
        recCanvas.width = cv2d.width || 1000;
        recCanvas.height = cv2d.height || 440;
        recCtx = recCanvas.getContext("2d");
        recChunks = [];
        try {
          const stream = recCanvas.captureStream(30);
          const mime = MediaRecorder.isTypeSupported("video/webm;codecs=vp9")
            ? "video/webm;codecs=vp9"
            : MediaRecorder.isTypeSupported("video/webm") ? "video/webm" : "";
          recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
          recorder.ondataavailable = function (ev) {
            if (ev.data && ev.data.size > 0) recChunks.push(ev.data);
          };
          recorder.onstop = function () {
            if (!recChunks.length) return;
            const blob = new Blob(recChunks, { type: "video/webm" });
            const a = document.createElement("a");
            a.href = URL.createObjectURL(blob);
            a.download = "gridpulse-3d-" + (D.ref.code || "ref") + "-vs-" + (D.other.code || "other") + ".webm";
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
          };
          recorder.start(200);
          recBtn.classList.add("recording");
          recBtn.textContent = "■ Stop";
          if (!playing) {
            playing = true;
            playBtn.textContent = "Pause";
            playBtn.classList.add("active");
            startLoop();
          }
        } catch (_e) {
          stopRecording();
        }
      };
    }
  }

  ovBtn.onclick = function () {
    overlays = !overlays;
    stats.overlays = overlays;
    ovBtn.classList.toggle("active", overlays);
    renderFrame(0.016, true);
  };

  if (!chase3d) {
    document.querySelectorAll(".cam").forEach(function (b) {
      if (b.dataset.v === "3d" || b.dataset.v === "close" || b.dataset.v === "drone" || b.dataset.v === "tcam") b.disabled = true;
      b.classList.toggle("active", b.dataset.v === view);
    });
  }

  const ro = new ResizeObserver(function () {
    resizeCanvases();
    if (D) renderFrame(0.016, true);
    syncFrameHeight();
  });
  ro.observe(stage);

  window.addEventListener("keydown", function (ev) {
    if (!D || destroyed) return;
    const tag = ev.target && ev.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (ev.code === "Space") {
      ev.preventDefault();
      playBtn.click();
    } else if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
      ev.preventDefault();
      const maxT = D.times[D.times.length - 1] || 1;
      const step = ev.shiftKey ? 2.0 : 0.5;
      curT = Math.max(0, Math.min(maxT, curT + (ev.key === "ArrowRight" ? step : -step)));
      snapCamera(curT);
      renderFrame(0.016, true);
    } else if (ev.key === "r" || ev.key === "R") {
      rstBtn.click();
    } else if (ev.key === "o" || ev.key === "O") {
      ovBtn.click();
    } else if ((ev.key === "c" || ev.key === "C") && tcamCarBtn && stats.view === "3d-tcam") {
      tcamCarBtn.click();
    } else if (ev.key >= "1" && ev.key <= "6") {
      const cams = document.querySelectorAll(".cam");
      const targetBtn = cams[parseInt(ev.key, 10) - 1];
      if (targetBtn && !targetBtn.disabled) targetBtn.click();
    }
  });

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
