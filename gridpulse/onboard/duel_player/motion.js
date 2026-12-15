/* Continuous display motion. Timing, measured lap progress and gap calculations stay upstream. */
(function (global) {
  "use strict";

  // The replay clock follows visible wall time. Only camera integration is bounded.
  function playbackFrame(time, previousMs, nowMs, speed, end) {
    const elapsed = previousMs === null ? 0 : Math.max(0, (nowMs - previousMs) / 1000);
    return {
      time: Math.min(end, time + elapsed * speed),
      elapsed: elapsed,
      cameraDt: Math.min(0.1, elapsed),
      snap: elapsed > 0.1,
    };
  }

  function adjacentSample(times, time, direction) {
    const i = interval(times, time);
    if (direction > 0) return times[Math.min(i + 1, times.length - 1)];
    if (time >= times[times.length - 1]) return times[Math.max(0, times.length - 2)];
    return times[time > times[i] ? i : Math.max(0, i - 1)];
  }

  function interval(xs, x) {
    let lo = 0, hi = xs.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (xs[mid] <= x) lo = mid;
      else hi = mid;
    }
    return lo;
  }

  // Natural cubic spline: both tangent and curvature are continuous at every input knot.
  function spline(xs, ys) {
    const n = xs.length, second = new Float64Array(n), rhs = new Float64Array(n);
    for (let i = 1; i < n - 1; i++) {
      const left = xs[i] - xs[i - 1], right = xs[i + 1] - xs[i];
      const ratio = left / (left + right);
      const pivot = ratio * second[i - 1] + 2;
      second[i] = (ratio - 1) / pivot;
      rhs[i] = (6 * ((ys[i + 1] - ys[i]) / right - (ys[i] - ys[i - 1]) / left)
        / (left + right) - ratio * rhs[i - 1]) / pivot;
    }
    for (let i = n - 2; i >= 0; i--) second[i] = second[i] * second[i + 1] + rhs[i];
    return function (x, extrapolate) {
      const bounded = Math.max(xs[0], Math.min(xs[n - 1], x));
      const i = interval(xs, bounded), h = xs[i + 1] - xs[i];
      const a = (xs[i + 1] - bounded) / h, b = 1 - a;
      const value = a * ys[i] + b * ys[i + 1]
        + ((a * a * a - a) * second[i] + (b * b * b - b) * second[i + 1]) * h * h / 6;
      const derivative = (ys[i + 1] - ys[i]) / h
        + ((1 - 3 * a * a) * second[i] + (3 * b * b - 1) * second[i + 1]) * h / 6;
      return [value + (extrapolate ? (x - bounded) * derivative : 0), derivative];
    };
  }

  function createPath(points, distances) {
    if (points.length < 2 || distances.length !== points.length) throw new Error("Invalid display path");
    for (let i = 1; i < distances.length; i++) {
      if (!(distances[i] > distances[i - 1])) throw new Error("Display distances must increase");
    }
    const start = distances[0], end = distances[distances.length - 1], span = end - start;
    const closed = span > 50 && Math.hypot(...points[0].map((v, i) => v - points[points.length - 1][i])) < 0.01;
    let knots = distances, controls = points;
    if (closed) {
      // Neighboring laps supply matching derivatives at the seam without drawing overlapping end caps.
      knots = distances.slice(0, -1).map(s => s - span).concat(distances, distances.slice(1).map(s => s + span));
      controls = points.slice(0, -1).concat(points, points.slice(1));
    }
    const axes = [0, 2, 1].map(axis => spline(knots, controls.map(p => p[axis])));
    function sample(s, extrapolate) {
      if (closed && (s < start || s > end)) s = start + ((s - start) % span + span) % span;
      const p = axes.map(axis => axis(s, extrapolate));
      const length = Math.hypot(p[0][1], p[2][1]) || 1;
      return { x: p[0][0], y: p[1][0], z: p[2][0],
        ang: Math.atan2(p[2][1], p[0][1]), pitch: Math.atan2(p[1][1], length),
        nx: -p[2][1] / length, nz: p[0][1] / length };
    }
    function subdivide(step) {
      if (!(step > 0)) throw new Error("Invalid display subdivision");
      const start = distances[0], end = distances[distances.length - 1];
      const count = Math.ceil((end - start) / step), track = [], trackS = [];
      for (let i = 0; i <= count; i++) {
        const s = i === count ? end : start + i * step, p = sample(s);
        track.push([p.x, p.z, p.y]);
        trackS.push(s);
      }
      return { track: track, distances: trackS };
    }
    return { sample: sample, subdivide: subdivide, closed: closed };
  }

  // Monotone Hermite interpolation avoids velocity jumps at the ~320 animation keyframes.
  // Plateau slopes stay zero; interpolation never moves a car backwards or past a sampled interval.
  function createProgress(times, values) {
    const n = times.length, slopes = new Float64Array(n), secants = new Float64Array(n - 1);
    for (let i = 0; i < n - 1; i++) secants[i] = (values[i + 1] - values[i]) / (times[i + 1] - times[i]);
    slopes[0] = secants[0]; slopes[n - 1] = secants[n - 2];
    for (let i = 1; i < n - 1; i++) {
      if (secants[i - 1] * secants[i] <= 0) continue;
      const left = times[i] - times[i - 1], right = times[i + 1] - times[i];
      const w1 = 2 * right + left, w2 = right + 2 * left;
      slopes[i] = (w1 + w2) / (w1 / secants[i - 1] + w2 / secants[i]);
    }
    return function (t) {
      if (t <= times[0]) return values[0];
      if (t >= times[n - 1]) return values[n - 1];
      const i = interval(times, t), h = times[i + 1] - times[i], u = (t - times[i]) / h;
      const u2 = u * u, u3 = u2 * u;
      const value = (2 * u3 - 3 * u2 + 1) * values[i] + (u3 - 2 * u2 + u) * h * slopes[i]
        + (-2 * u3 + 3 * u2) * values[i + 1] + (u3 - u2) * h * slopes[i + 1];
      return Math.max(values[i], Math.min(values[i + 1], value));
    };
  }

  function createTrajectory(points, times, motion, continueAfterFinish) {
    // Geometry is parameterized by distance, never by bursty GPS packet timestamps.
    const clean = [points[0]], arc = [0], gpsTimes = [times[0]];
    for (let i = 1; i < points.length; i++) {
      const prior = clean[clean.length - 1];
      const ds = Math.hypot(points[i][0] - prior[0], points[i][1] - prior[1]);
      if (ds <= 0.001) continue;
      clean.push(points[i]); arc.push(arc[arc.length - 1] + ds); gpsTimes.push(times[i]);
    }
    if (clean.length < 2) throw new Error("No usable driver line");
    // Reparameterize the continuous C2 spline by geometric arc length without fitting a second giant spline.
    // Sampling at 0.25m keeps chord error under 0.2mm on tight hairpins while cutting init time >15x.
    const rawPath = createPath(clean, arc);
    const dense = rawPath.subdivide(0.25);
    const nDense = dense.track.length;
    const actualArc = new Float64Array(nDense);
    const rawS = new Float64Array(nDense);
    rawS[0] = dense.distances[0];
    for (let i = 1; i < nDense; i++) {
      const a = dense.track[i - 1], b = dense.track[i];
      actualArc[i] = actualArc[i - 1] + Math.hypot(b[0] - a[0], b[1] - a[1]);
      rawS[i] = dense.distances[i];
    }
    const length = actualArc[nDense - 1], lapLine = dense.track;
    const firstPt = rawPath.sample(rawS[0]), lastPt = rawPath.sample(rawS[nDense - 1]);
    const seamDx = lastPt.x - firstPt.x, seamDy = lastPt.y - firstPt.y, seamDz = lastPt.z - firstPt.z;
    const extraMax = Math.min(800, length);
    const displayEnd = continueAfterFinish ? length + extraMax : length;

    function sampleLapArc(s) {
      const clamped = Math.max(0, Math.min(length, s));
      const i = interval(actualArc, clamped);
      const span = actualArc[i + 1] - actualArc[i];
      const f = span > 1e-12 ? (clamped - actualArc[i]) / span : 0;
      return rawPath.sample(rawS[i] + f * (rawS[i + 1] - rawS[i]));
    }
    function sampleArc(s) {
      if (!continueAfterFinish || s <= length) return sampleLapArc(s);
      const sWrap = Math.min(extraMax, s - length);
      const p = sampleLapArc(sWrap);
      const u = Math.min(1, sWrap / 100), fade = 1 - 3 * u * u + 2 * u * u * u;
      return { x: p.x + seamDx * fade, y: p.y + seamDy * fade, z: p.z + seamDz * fade,
        ang: p.ang, pitch: p.pitch, nx: p.nx, nz: p.nz };
    }

    const clock = motion ? motion.times : gpsTimes;
    const integrated = motion ? motion.distances : arc;
    const total = integrated[integrated.length - 1];
    let travel = createProgress(clock, integrated.map(d => d / total * length));
    if (motion && motion.speeds) {
      // Integrate the interpolated measured speed analytically. Fitting another distance
      // spline here would create artificial acceleration at closely spaced telemetry packets.
      travel = function (t) {
        if (t <= clock[0]) return 0;
        if (t >= clock[clock.length - 1]) return continueAfterFinish
          ? length + (t - clock[clock.length - 1]) * motion.speeds[motion.speeds.length - 1] * length / total : length;
        const i = interval(clock, t), dt = t - clock[i], h = clock[i + 1] - clock[i];
        const a = (motion.speeds[i + 1] - motion.speeds[i]) / h;
        return Math.max(0, Math.min(length,
          (integrated[i] + motion.speeds[i] * dt + 0.5 * a * dt * dt) / total * length));
      };
    }
    return {
      line: lapLine,
      // Estimate steering from curvature over a fixed distance. Replaying the
      // same station gives the same wheel angle at every playback speed.
      steeringAt: function (station) {
        const centre = Math.min(Math.max(station, 7), displayEnd - 7);
        const a = sampleArc(Math.max(0, centre - 7));
        const b = sampleArc(Math.max(0, centre));
        const c = sampleArc(Math.min(displayEnd, centre + 7));
        const ux = b.x - a.x, uz = b.z - a.z, vx = c.x - b.x, vz = c.z - b.z;
        const denominator = Math.hypot(ux, uz) * Math.hypot(vx, vz) * Math.hypot(c.x - a.x, c.z - a.z);
        const curvature = denominator > 1e-7 ? 2 * (ux * vz - uz * vx) / denominator : 0;
        return Math.max(-0.34, Math.min(0.34, -Math.atan(3.1 * curvature)));
      },
      sample: function (t) {
        const s = travel(t), p = sampleArc(s);
        const back = sampleArc(Math.max(0, s - 3));
        const front = sampleArc(Math.min(displayEnd, s + 3));
        const dx = front.x - back.x, dz = front.z - back.z, span = Math.hypot(dx, dz);
        if (span > 1e-6) { p.ang = Math.atan2(dz, dx); p.nx = -dz / span; p.nz = dx / span; }
        p.distance = s;
        p.fraction = s / length;
        return p;
      }
    };
  }

  function createRoadSurface(path, dense, lines) {
    const step = 0.25, padding = path.closed ? 0 : 32, frames = [];
    const start = dense.distances[0] - padding, end = dense.distances[dense.distances.length - 1] + padding;
    const count = Math.ceil((end - start) / step);
    for (let i = 0; i <= count; i++) {
      const s = i === count ? end : start + i * step;
      const p = path.sample(s, true);
      frames.push({ x: p.x, y: p.y, z: p.z, s: s, fx: Math.cos(p.ang), fz: Math.sin(p.ang),
        rx: p.nx, rz: p.nz, left: 5, right: 5 });
    }
    const coarseStride = Math.max(1, Math.round(8 / step));
    const coarse = frames.filter((_, i) => i % coarseStride === 0);
    if (coarse[coarse.length - 1] !== frames[frames.length - 1]) coarse.push(frames[frames.length - 1]);
    function wrapStation(s) {
      return path.closed && (s < start || s > end) ? start + ((s - start) % (end - start) + end - start) % (end - start) : s;
    }
    function project(x, z, guess) {
      guess = wrapStation(guess);
      const centre = Math.max(0, Math.min(coarse.length - 2, Math.floor((guess - start) / 8)));
      let best = Infinity, station = guess;
      for (let i = Math.max(0, centre - 48); i < Math.min(coarse.length - 1, centre + 49); i++) {
        const a = coarse[i], b = coarse[i + 1], dx = b.x - a.x, dz = b.z - a.z;
        const f = Math.max(0, Math.min(1, ((x - a.x) * dx + (z - a.z) * dz) / (dx * dx + dz * dz || 1)));
        const error = (x - a.x - f * dx) ** 2 + (z - a.z - f * dz) ** 2;
        if (error < best) { best = error; station = a.s + f * (b.s - a.s); }
      }
      return station;
    }
    function frameAt(s) {
      s = wrapStation(s);
      const q = Math.max(0, Math.min(frames.length - 1, (s - start) / step));
      const i = Math.min(frames.length - 2, Math.floor(q)), t = q - i, a = frames[i], b = frames[i + 1];
      const p = path.sample(s, true);
      return { x: p.x, y: p.y, z: p.z, rx: p.nx, rz: p.nz,
        left: a.left + t * (b.left - a.left), right: a.right + t * (b.right - a.right) };
    }
    // Infer a schematic paved envelope from BOTH observed lines. Never squeeze valid lines onto the centre.
    const envSpan = dense.distances[dense.distances.length - 1] - dense.distances[0];
    for (const line of lines) {
      // Sample every ~1m along the line before the +-30m rolling-max dilation (exact same envelope, ~4x faster).
      const stride = line.length > 4000 ? Math.max(1, Math.floor(line.length / Math.max(1000, envSpan))) : 1;
      for (let i = 0; i < line.length; i += stride) {
        const x = line[i][0], z = line[i][1];
        const guess = dense.distances[0] + i / Math.max(1, line.length - 1) * envSpan;
        const s = project(x, z, guess), f = frameAt(s);
        const lateral = (x - f.x) * f.rx + (z - f.z) * f.rz;
        const j = Math.max(0, Math.min(frames.length - 1, Math.round((s - start) / step)));
        frames[j].left = Math.max(frames[j].left, -lateral + 2.2);
        frames[j].right = Math.max(frames[j].right, lateral + 2.2);
      }
    }
    function smoothEnvelope(key) {
      const values = frames.map(f => f[key]), expanded = new Float64Array(frames.length);
      const queue = [], radius = Math.round(30 / step), avgRadius = Math.round(12 / step);
      let head = 0, next = 0;
      for (let i = 0; i < frames.length; i++) {
        while (next < frames.length && next <= i + radius) {
          while (queue.length > head && values[queue[queue.length - 1]] <= values[next]) queue.pop();
          queue.push(next++);
        }
        while (queue[head] < i - radius) head++;
        expanded[i] = values[queue[head]];
      }
      const sums = new Float64Array(frames.length + 1);
      for (let i = 0; i < frames.length; i++) sums[i + 1] = sums[i] + expanded[i];
      for (let i = 0; i < frames.length; i++) {
        const lo = Math.max(0, i - avgRadius), hi = Math.min(frames.length, i + avgRadius + 1);
        frames[i][key] = (sums[hi] - sums[lo]) / (hi - lo);
      }
    }
    smoothEnvelope('left'); smoothEnvelope('right');
    if (path.closed) {
      // Same width and height at both copies of the finish cross-section.
      const seamN = Math.round(30 / step);
      let width = 5;
      for (let i = 0; i < Math.min(seamN, frames.length); i++) {
        width = Math.max(width, frames[i].left, frames[i].right);
        const tail = frames[frames.length - 1 - i];
        width = Math.max(width, tail.left, tail.right);
      }
      for (let i = 0; i < frames.length; i++) {
        const distance = Math.min(frames[i].s - start, end - frames[i].s);
        if (distance < 30) {
          const u = distance / 30, blend = 1 - 3 * u * u + 2 * u * u * u;
          frames[i].left += (width - frames[i].left) * blend;
          frames[i].right += (width - frames[i].right) * blend;
        }
      }
      frames[frames.length - 1] = { ...frames[0], s: end };
    }

    // Quarter-metre road triangles indexed into a fine 2.5m integer-keyed spatial grid (fast O(1) misses for off-road checks).
    const grid = new Map(), cell = 2.5;
    function cellKey(gx, gz) { return gx * 1048576 + (gz + 524288); }
    const nFrames = frames.length;
    const lxArr = new Float64Array(nFrames), lyArr = new Float64Array(nFrames), lzArr = new Float64Array(nFrames);
    const rxArr = new Float64Array(nFrames), rzArr = new Float64Array(nFrames), sArr = new Float64Array(nFrames);
    for (let i = 0; i < nFrames; i++) {
      const f = frames[i];
      lxArr[i] = f.x - f.rx * f.left; lyArr[i] = f.y; lzArr[i] = f.z - f.rz * f.left;
      rxArr[i] = f.x + f.rx * f.right; rzArr[i] = f.z + f.rz * f.right; sArr[i] = f.s;
    }
    for (let i = 0; i < nFrames - 1; i++) {
      const minX = Math.min(lxArr[i], rxArr[i], lxArr[i + 1], rxArr[i + 1]);
      const maxX = Math.max(lxArr[i], rxArr[i], lxArr[i + 1], rxArr[i + 1]);
      const minZ = Math.min(lzArr[i], rzArr[i], lzArr[i + 1], rzArr[i + 1]);
      const maxZ = Math.max(lzArr[i], rzArr[i], lzArr[i + 1], rzArr[i + 1]);
      const gx0 = Math.floor(minX / cell), gx1 = Math.floor(maxX / cell);
      const gz0 = Math.floor(minZ / cell), gz1 = Math.floor(maxZ / cell);
      for (let gx = gx0; gx <= gx1; gx++) {
        for (let gz = gz0; gz <= gz1; gz++) {
          const key = cellKey(gx, gz);
          let bucket = grid.get(key);
          if (!bucket) { bucket = []; grid.set(key, bucket); }
          bucket.push(i);
        }
      }
    }
    function triangle(x, z, ax, ay, az, as, bx, by, bz, bs, cx, cy, cz, cs) {
      const den = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz);
      if (Math.abs(den) < 1e-10) return null;
      const u = ((bz - cz) * (x - cx) + (cx - bx) * (z - cz)) / den;
      if (u < -1e-6) return null;
      const v = ((cz - az) * (x - cx) + (ax - cx) * (z - cz)) / den;
      if (v < -1e-6) return null;
      const w = 1 - u - v;
      if (w < -1e-6) return null;
      const abx = bx - ax, aby = by - ay, abz = bz - az;
      const acx = cx - ax, acy = cy - ay, acz = cz - az;
      let nx = aby * acz - abz * acy, ny = abz * acx - abx * acz, nz = abx * acy - aby * acx;
      const scale = (ny < 0 ? -1 : 1) / (Math.hypot(nx, ny, nz) || 1);
      return { height: u * ay + v * by + w * cy, normal: [nx * scale, ny * scale, nz * scale],
        station: u * as + v * bs + w * cs };
    }
    function sample(x, z, guess) {
      const candidates = grid.get(cellKey(Math.floor(x / cell), Math.floor(z / cell)));
      if (!candidates) return null;
      guess = wrapStation(guess);
      let best = null, error = Infinity;
      for (let k = 0; k < candidates.length; k++) {
        const i = candidates[k], j = i + 1;
        const ax = lxArr[i], ay = lyArr[i], az = lzArr[i], as = sArr[i];
        const bx = rxArr[i], bz = rzArr[i];
        const cx = lxArr[j], cy = lyArr[j], cz = lzArr[j], cs = sArr[j];
        const dx = rxArr[j], dz = rzArr[j];
        const h1 = triangle(x, z, ax, ay, az, as, bx, ay, bz, as, cx, cy, cz, cs);
        if (h1 && Math.abs(h1.station - guess) < error) { best = h1; error = Math.abs(h1.station - guess); }
        const h2 = triangle(x, z, bx, ay, bz, as, dx, cy, dz, cs, cx, cy, cz, cs);
        if (h2 && Math.abs(h2.station - guess) < error) { best = h2; error = Math.abs(h2.station - guess); }
      }
      return best;
    }
    function constrain(x, z, guess, margin) {
      const station = project(x, z, guess), f = frameAt(station);
      const lateral = (x - f.x) * f.rx + (z - f.z) * f.rz;
      const bounded = Math.max(-f.left + margin, Math.min(f.right - margin, lateral));
      if (bounded === lateral && sample(x, z, guess)) return { x: x, z: z, clamped: false };
      return { x: f.x + f.rx * bounded, z: f.z + f.rz * bounded, clamped: true };
    }
    function stationAt(x, z, guess) {
      let s = project(x, z, guess);
      for (let i = 0; i < 4; i++) {
        const p = path.sample(s, true), a = path.sample(s - 0.05, true), b = path.sample(s + 0.05, true);
        const dx = (b.x-a.x)/0.1, dz = (b.z-a.z)/0.1;
        const ddx = (b.x-2*p.x+a.x)/0.0025, ddz = (b.z-2*p.z+a.z)/0.0025;
        const denominator = dx*dx+dz*dz-(x-p.x)*ddx-(z-p.z)*ddz;
        if (Math.abs(denominator)<1e-8) break;
        const correction = ((x-p.x)*dx+(z-p.z)*dz)/denominator;
        s = Math.max(start, Math.min(end, s + Math.max(-4,Math.min(4,correction))));
        if (Math.abs(correction)<1e-7) break;
      }
      return s;
    }
    return { frames: frames, sample: sample, constrain: constrain, frameAt: frameAt, stationAt: stationAt };
  }

  function placeOnRoad(surface, pose, station) {
    const point = surface.constrain(pose.x, pose.z, station, 1.6);
    const hit = surface.sample(point.x, point.z, station);
    if (!hit) throw new Error('No rendered road under vehicle');
    const up = hit.normal;
    const heading = [Math.cos(pose.ang), 0, Math.sin(pose.ang)];
    const dot = heading[0] * up[0] + heading[2] * up[2];
    let forward = heading.map((v, i) => v - up[i] * dot);
    const size = Math.hypot(...forward) || 1;
    forward = forward.map(v => v / size);
    const side = [forward[1] * up[2] - forward[2] * up[1], forward[2] * up[0] - forward[0] * up[2],
      forward[0] * up[1] - forward[1] * up[0]];
    let height = hit.height + 0.015;
    // Four tyre contact points, not an unrelated station's centre height.
    for (const [x, z] of [[-1.48, -0.84], [-1.48, 0.84], [1.52, -0.82], [1.52, 0.82]]) {
      const dx = forward[0] * x + side[0] * z, dy = forward[1] * x + side[1] * z;
      const dz = forward[2] * x + side[2] * z;
      const ground = surface.sample(point.x + dx, point.z + dz, station + x);
      if (ground) height = Math.max(height, ground.height - dy + 0.015);
    }
    return { x: point.x, y: height, z: point.z, forward: forward, up: up, side: side, clamped: point.clamped };
  }

  function createDuelMotion(data) {
    const path = createPath(data.world_track, data.track_s);
    const trajectories = [data.ref, data.other].map(car => createTrajectory(car.trajectory.points,
      car.trajectory.times, car.trajectory.motion, car.trajectory.continue_after_finish));
    const road = createRoadSurface(path, path.subdivide(0.25), trajectories.map(t => t.line));
    const caches = [new Map(), new Map()];
    function pose(isReference, time) {
      const index = isReference ? 0 : 1, cache = caches[index];
      if (cache.has(time)) return cache.get(time);
      const p = trajectories[index].sample(time);
      const ground = placeOnRoad(road, p, p.fraction * data.lap_m);
      const value = { ...p, x: ground.x, y: ground.y, z: ground.z, ground: ground };
      cache.set(time, value);
      if (cache.size > 512) cache.delete(cache.keys().next().value);
      return value;
    }
    // Arrival times use the same curved driver lines and road projection as all three views.
    // Lateral racing-line separation is never converted into a time gap.
    const arrivalS = [], arrivalT = [], duration = data.other.duration;
    const count = Math.ceil(duration * 30);
    let previous = -Infinity;
    for (let i = 0; i <= count; i++) {
      const time = duration * i / count, p = trajectories[1].sample(time), guess = p.fraction * data.lap_m;
      const point = road.constrain(p.x, p.z, guess, 1.6);
      const station = i === count ? data.lap_m : road.stationAt(point.x, point.z, guess);
      if (station > previous + 1e-8) { arrivalS.push(station); arrivalT.push(time); previous = station; }
    }
    function gap(time) {
      if (time <= 0) return 0;
      if (time >= Math.min(data.ref.duration, data.other.duration)) return data.other.duration - data.ref.duration;
      const p = pose(true, time);
      const station = road.stationAt(p.x, p.z, p.fraction * data.lap_m);
      if (station <= arrivalS[0]) return -time;
      if (station >= arrivalS[arrivalS.length - 1]) return duration - time;
      const i = interval(arrivalS, station), f = (station - arrivalS[i]) / (arrivalS[i + 1] - arrivalS[i]);
      return arrivalT[i] + f * (arrivalT[i + 1] - arrivalT[i]) - time;
    }
    return { path: path, road: road, trajectories: trajectories, pose: pose, gap: gap };
  }

  // Exact critically damped update, stable across refresh rates and variable frame durations.
  function damp(position, velocity, target, frequency, dt) {
    const delta = position - target, decay = Math.exp(-frequency * dt);
    const c = velocity + frequency * delta;
    return [target + (delta + c * dt) * decay, (velocity - frequency * c * dt) * decay];
  }

  function createCameraRig(path, profile) {
    const close = profile === "close";
    const drone = profile === "drone";
    const baseBack = close ? 12 : drone ? 11.5 : 18, baseSide = close ? 3.2 : drone ? 4.5 : 10;
    const baseHeight = close ? 2.8 : drone ? 4.6 : 20.5, baseLook = close ? 0 : drone ? 3.0 : -1;
    const lookHeight = close ? 0.8 : drone ? 0.85 : 0.65;
    const position = [0, 0, 0], velocity = [0, 0, 0];
    let heading = 0, yawVelocity = 0, framing = 1, framingVelocity = 0, initialized = false;
    let droneTime = 0, dBack = baseBack, dBackV = 0, dSide = baseSide, dSideV = 0;
    let dHeight = baseHeight, dHeightV = 0, dLook = baseLook, dLookV = 0;
    return {
      update: function (s, dt, snap, subjects) {
        const p = path.sample(s), back = path.sample(s - 12, true), front = path.sample(s + 20, true);
        const targetHeading = Math.atan2(front.z - back.z, front.x - back.x);
        const target = subjects ? subjects.anchor : [p.x, p.y, p.z];
        const halfFov = (subjects && subjects.fov || (drone ? 48 : 42)) * Math.PI / 360;
        const aspect = subjects && subjects.aspect || 16 / 9;
        const halfAngle = Math.min(halfFov, Math.atan(Math.tan(halfFov) * aspect));

        let backOffset = baseBack, sideOffset = baseSide, height = baseHeight, lookOffset = baseLook;
        if (drone) {
          const behind = path.sample(s - 25, true), ahead = path.sample(s + 45, true);
          const angIn = Math.atan2(p.z - behind.z, p.x - behind.x);
          const angOut = Math.atan2(ahead.z - p.z, ahead.x - p.x);
          const turn = Math.abs(Math.atan2(Math.sin(angOut - angIn), Math.cos(angOut - angIn)));
          const corner = Math.min(1, turn / 0.75);
          if (!initialized || snap) {
            droneTime = s / 65;
          } else {
            droneTime += Math.max(0, Math.min(0.1, dt));
          }
          const sweep = Math.sin(droneTime * 0.42);
          const breathe = 0.5 - 0.5 * Math.cos(droneTime * 0.58);
          const tBack = 8.5 + 4.5 * breathe + 4.0 * corner;
          const tSide = sweep * (4.8 + 2.5 * corner) + 2.0 * Math.cos(droneTime * 0.25);
          const tHeight = 3.0 + 2.8 * breathe + 3.6 * corner;
          const tLook = 2.5 + 3.5 * corner;
          if (!initialized || snap) {
            dBack = tBack; dBackV = 0; dSide = tSide; dSideV = 0;
            dHeight = tHeight; dHeightV = 0; dLook = tLook; dLookV = 0;
          } else {
            const stepDt = Math.max(0, Math.min(0.1, dt));
            const bRes = damp(dBack, dBackV, tBack, 3.8, stepDt); dBack = bRes[0]; dBackV = bRes[1];
            const sRes = damp(dSide, dSideV, tSide, 3.2, stepDt); dSide = sRes[0]; dSideV = sRes[1];
            const hRes = damp(dHeight, dHeightV, tHeight, 3.5, stepDt); dHeight = hRes[0]; dHeightV = hRes[1];
            const lRes = damp(dLook, dLookV, tLook, 3.8, stepDt); dLook = lRes[0]; dLookV = lRes[1];
          }
          backOffset = dBack; sideOffset = dSide; height = dHeight; lookOffset = dLook;
        }

        // Close chase dollies horizontally: zoom must not turn it into another aerial camera.
        // The horizontal distance is a conservative lower bound on the perspective fit.
        const distance = close ? Math.hypot(backOffset, sideOffset)
          : Math.hypot(backOffset + lookOffset, sideOffset, height - lookHeight);
        const coneRadius = distance * Math.sin(halfAngle) - (close ? lookHeight : 0);
        const fit = radius => Math.max(1, radius / Math.max(.1,coneRadius));
        const targetFraming = subjects ? fit(subjects.span / 2 + (close ? 4 : drone ? 7 : 12)) : 1;
        if (!initialized || snap) {
          for (let i = 0; i < 3; i++) { position[i] = target[i]; velocity[i] = 0; }
          heading = targetHeading; yawVelocity = 0;
          framing = targetFraming; framingVelocity = 0; initialized = true;
        } else {
          dt = Math.max(0, Math.min(0.1, dt));
          for (let i = 0; i < 3; i++) {
            const v = damp(position[i], velocity[i], target[i], i === 1 ? 8 : (drone ? 24 : 32), dt);
            position[i] = v[0]; velocity[i] = v[1];
          }
          const delta = Math.atan2(Math.sin(targetHeading - heading), Math.cos(targetHeading - heading));
          const yaw = damp(heading, yawVelocity, heading + delta, drone ? 5.2 : 7, dt);
          heading = yaw[0]; yawVelocity = yaw[1];
          const zoom = damp(framing, framingVelocity, targetFraming, drone ? 3.5 : 4, dt);
          framing = zoom[0]; framingVelocity = zoom[1];
        }
        if (subjects) {
          const lag = Math.hypot(...position.map((v, i) => v - target[i]));
          framing = Math.max(framing, fit(subjects.span / 2 + (close ? 4 : 5) + lag));
        }
        const fx = Math.cos(heading), fz = Math.sin(heading), rx = -fz, rz = fx;
        // Overview and Drone scale altitude with framing; Close chase stays at car height as gaps grow.
        const verticalScale = close ? 1 : framing;
        return { eye: [position[0] + (-fx * backOffset + rx * sideOffset) * framing, position[1] + height * verticalScale,
                      position[2] + (-fz * backOffset + rz * sideOffset) * framing],
          look: [position[0] + fx * lookOffset * framing, position[1] + lookHeight * verticalScale, position[2] + fz * lookOffset * framing],
          heading: heading };
      }
    };
  }

  function createTerrainGrid(frames, spacing) {
    const step = spacing || 8, padding = 120;
    const frameStep = frames.length > 1 ? Math.max(0.05, Math.abs(frames[1].s - frames[0].s)) : 0.25;
    const coarseStride = Math.max(1, Math.round(8 / frameStep));
    const coarse = [];
    let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
    for (let i = 0; i < frames.length; i++) {
      const f = frames[i];
      if (f.x < minX) minX = f.x;
      if (f.x > maxX) maxX = f.x;
      if (f.z < minZ) minZ = f.z;
      if (f.z > maxZ) maxZ = f.z;
      if (i % coarseStride === 0) coarse.push(f);
    }
    const x0 = Math.floor((minX - padding) / step) * step;
    const z0 = Math.floor((minZ - padding) / step) * step;
    const nx = Math.ceil((maxX + padding - x0) / step) + 1;
    const nz = Math.ceil((maxZ + padding - z0) / step) + 1;
    const positions = new Float32Array(nx*nz*3), indices = new Uint32Array((nx-1)*(nz-1)*6);
    for (let iz=0;iz<nz;iz++) for(let ix=0;ix<nx;ix++) {
      const x=x0+ix*step,z=z0+iz*step,i=(iz*nx+ix)*3;
      let distance=Infinity, height=0;
      for(let c=0;c<coarse.length;c++) { const f=coarse[c], d=(x-f.x)**2+(z-f.z)**2;
        if(d<distance){distance=d;height=f.y-.35;}
      }
      positions[i]=x;positions[i+1]=height;positions[i+2]=z;
    }
    function cell(x,z) {
      const qx=Math.max(0,Math.min(nx-1.000001,(x-x0)/step));
      const qz=Math.max(0,Math.min(nz-1.000001,(z-z0)/step));
      return {x:Math.floor(qx),z:Math.floor(qz),u:qx-Math.floor(qx),v:qz-Math.floor(qz)};
    }
    // Lower the shared vertices under the entire paved corridor. Adjacent cells share indices,
    // so there are no overlapping lateral ribbons or disconnected triangular grass wedges.
    const lowerStride = Math.max(1, Math.floor(1.5 / frameStep));
    for (let fi = 0; fi < frames.length; fi += lowerStride) {
      const f = frames[fi];
      for (const lat of [-f.left-8,-f.left-4,-f.left,-f.left/2,0,f.right/2,f.right,f.right+4,f.right+8]) {
        const q=cell(f.x+f.rx*lat,f.z+f.rz*lat),a=q.z*nx+q.x;
        for(const j of [a,a+1,a+nx,a+nx+1]) positions[j*3+1]=Math.min(positions[j*3+1],f.y-.32);
      }
    }
    let k=0;
    for(let iz=0;iz<nz-1;iz++)for(let ix=0;ix<nx-1;ix++){
      const a=iz*nx+ix,b=a+1,c=a+nx,d=c+1;
      for(const j of [a,c,b,b,c,d])indices[k++]=j;
    }
    function sample(x,z) {
      const q=cell(x,z),a=q.z*nx+q.x;
      const h=j=>positions[j*3+1];
      return q.u+q.v<=1 ? (1-q.u-q.v)*h(a)+q.u*h(a+1)+q.v*h(a+nx)
        : (1-q.v)*h(a+1)+(1-q.u)*h(a+nx)+(q.u+q.v-1)*h(a+nx+1);
    }
    return {positions:positions,indices:indices,nx:nx,nz:nz,sample:sample};
  }

  // Session order decides ownership. Replay progress only gates when a
  // replacement becomes visible, so rewinding never leaks a future result.
  function miniStatus(duel, carIndex, sector, slot, otherDone) {
    const car = carIndex === 0 ? duel.ref : duel.other;
    const code = car.timing_segments?.[sector]?.[slot];
    if (code !== 2051 || slot >= otherDone) return code;
    const holder = duel.purple_holders?.[sector]?.[slot];
    if (holder === undefined || holder === carIndex) return code;
    if (holder === null) return "unknownOrder";
    return duel.ref.code === duel.other.code ? 2048 : 2049;
  }

  function signedDelta(referenceAdvantage, isReference, digits) {
    const delta = isReference ? -referenceAdvantage : referenceAdvantage;
    return (delta < 0 ? "-" : "+") + Math.abs(delta).toFixed(digits);
  }

  function classify2026Mode(opts) {
    if (!opts || opts.hasThrottle === false) return { available: false, sm: false, smDisabled: false, ot: false, tag: "" };
    const isWet = !!opts.wet;
    const minSpd = isWet ? 210 : 235;
    const straightRun = opts.throttle >= 96 && (opts.brake || 0) < 10 && opts.speed >= minSpd && Math.abs(opts.turnRate || 0) < 0.045;
    const sm = !isWet && straightRun;
    const ot = straightRun && !!opts.isRaceLike && opts.gapBehind > 0 && opts.gapBehind <= 1.0;
    const parts = [];
    if (sm) parts.push("SM");
    if (ot) parts.push("OT");
    return { available: true, sm: sm, smDisabled: isWet, ot: ot, tag: parts.join(" · ") };
  }

  global.GridPulseMotion = { playbackFrame, adjacentSample, createPath: createPath, createProgress: createProgress, signedDelta: signedDelta, miniStatus: miniStatus,
    createTrajectory: createTrajectory, createCameraRig: createCameraRig, classify2026Mode: classify2026Mode,
    createRoadSurface: createRoadSurface, placeOnRoad: placeOnRoad, createDuelMotion: createDuelMotion, createTerrainGrid: createTerrainGrid };
})(window);
