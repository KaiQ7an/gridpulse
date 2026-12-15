const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = { window: {} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../gridpulse/onboard/duel_player/motion.js'), 'utf8'), context);
const motion = context.window.GridPulseMotion;
test('a purple is replaced only when the later record is visible, including on seek', () => {
  const duel = {
    ref: {code: 'RUS', timing_segments: [[], [2049, 2051, 2051]]},
    other: {code: 'NOR', timing_segments: [[], [2049, 2049, 2051]]},
    purple_holders: [{}, {2: 1}, {}],
  };
  const status = (car, otherDone, slot = 2) => motion.miniStatus(duel, car, 1, slot, otherDone);
  assert.equal(status(0, 2), 2051);
  assert.equal(status(0, 3), 2049);
  assert.equal(status(1, 3), 2051);
  assert.equal(status(0, 3, 1), 2051);
  assert.equal(status(0, 2), 2051);
  assert.equal(duel.ref.timing_segments[1][2], 2051);
  duel.purple_holders[1][2] = null;
  assert.equal(status(0, 3), 'unknownOrder');
  assert.equal(status(1, 3), 'unknownOrder');
});

const close = (a, b, tolerance = 1e-7) => assert.ok(Math.abs(a - b) < tolerance, `${a} != ${b}`);

test('delta labels show negative for the car ahead and positive for the car behind', () => {
  assert.equal(motion.signedDelta(0.17, true, 3), '-0.170');
  assert.equal(motion.signedDelta(0.17, false, 3), '+0.170');
  assert.equal(motion.signedDelta(-0.17, true, 3), '+0.170');
  assert.equal(motion.signedDelta(-0.17, false, 3), '-0.170');
});

function curvedPath() {
  const distances = Array.from({ length: 81 }, (_, i) => i * 5);
  const points = distances.map(s => [80 * Math.sin(s / 80), 80 * (1 - Math.cos(s / 80)), 2 * Math.sin(s / 100)]);
  return motion.createPath(points, distances);
}

test('quarter-metre mesh follows a tangent- and curvature-continuous path', () => {
  const curve = curvedPath(), dense = curve.subdivide(0.25);
  assert.equal(dense.track.length, 1601);
  for (let i = 1; i < dense.distances.length; i++) close(dense.distances[i] - dense.distances[i - 1], 0.25);
  for (let s = 10; s < 390; s += 5) {
    const e = 0.001, l = curve.sample(s - e), p = curve.sample(s), r = curve.sample(s + e);
    close(l.ang, r.ang, 0.0001);
    close((p.x - l.x) / e, (r.x - p.x) / e, 0.0001);
    const secondL = (p.x - 2 * l.x + curve.sample(s - 2 * e).x) / (e * e);
    const secondR = (curve.sample(s + 2 * e).x - 2 * r.x + p.x) / (e * e);
    close(secondL, secondR, 0.0001);
  }
  // Camera look-ahead extrapolates the local tangent; it must not teleport to the lap start.
  const end = curve.sample(400), ahead = curve.sample(410, true);
  close(Math.hypot(ahead.x - end.x, ahead.z - end.z), 10, 0.01);
  close(curve.sample(410).x, end.x);
});

test('display progress preserves keyframes, monotonicity, plateaus and continuous velocity', () => {
  const times = [0, 0.2, 0.5, 0.9, 1.2, 1.5], values = [0, 4, 15, 18, 18, 18];
  const progress = motion.createProgress(times, values);
  times.forEach((t, i) => close(progress(t), values[i]));
  let previous = 0;
  for (let t = 0; t < 1.5; t += 0.001) {
    const p = progress(t);
    assert.ok(p >= previous - 1e-9 && p <= 18);
    previous = p;
  }
  for (const t of times.slice(1, -1)) {
    const e = 1e-6;
    close((progress(t) - progress(t - e)) / e, (progress(t + e) - progress(t)) / e, 0.002);
  }
  close(progress(2), 18);
});

test('each car follows its own observed line with continuous corner heading', () => {
  const times = Array.from({ length: 101 }, (_, i) => i * 0.2);
  const ref = times.map(t => [50 * Math.cos(t / 10), 50 * Math.sin(t / 10), 0]);
  const other = times.map(t => [53 * Math.cos(t / 10), 53 * Math.sin(t / 10), 0]);
  const a = motion.createTrajectory(ref, times), b = motion.createTrajectory(other, times);
  let previous = a.sample(0.5).ang;
  for (let t = 0.501; t < 19.5; t += 0.001) {
    const p = a.sample(t), q = b.sample(t);
    close(Math.hypot(p.x - q.x, p.z - q.z), 3, 0.001);
    const turn = Math.atan2(Math.sin(p.ang - previous), Math.cos(p.ang - previous));
    assert.ok(Math.abs(turn) < 0.001);
    previous = p.ang;
  }
});

test('bursty GPS timestamps cannot catapult a car travelling at constant measured speed', () => {
  const points = [[0, 0, 0], [10, 0, 0], [20, 0, 0], [30, 0, 0]];
  const gpsTimes = [0, 0.01, 0.02, 3];
  const motionData = { times: [0, 1, 2, 3], distances: [0, 10, 20, 30], speeds: [10, 10, 10, 10] };
  const car = motion.createTrajectory(points, gpsTimes, motionData);
  let previous = car.sample(0);
  for (let t = 1 / 120; t <= 3; t += 1 / 120) {
    const p = car.sample(t);
    close(p.x, t * 10, 0.0001);
    close(Math.hypot(p.x - previous.x, p.z - previous.z) * 120, 10, 0.0001);
    close(p.ang, 0);
    previous = p;
  }
  close(car.sample(4).x, 30);
});

test('oblique camera has fixed elevation and smooth yaw through a hairpin and angle wrap', () => {
  const curve = curvedPath(), rig = motion.createCameraRig(curve);
  let prior = rig.update(0, 1 / 120, true);
  for (let s = 0.1; s <= 400; s += 0.1) {
    const pose = rig.update(s, 1 / 120, false);
    assert.ok(Number.isFinite(pose.heading));
    assert.ok(Math.abs(pose.heading - prior.heading) < 0.005);
    close(pose.eye[1] - pose.look[1], 19.85);
    close(Math.hypot(pose.eye[0] - pose.look[0], pose.eye[2] - pose.look[2]), Math.hypot(17, 10));
    prior = pose;
  }
  const snapped = rig.update(20, 1 / 120, true);
  const fresh = motion.createCameraRig(curve).update(20, 1 / 120, true);
  close(snapped.heading, fresh.heading);
  snapped.eye.forEach((v, i) => close(v, fresh.eye[i]));
});

test('camera damping settles identically at 30, 60 and 120 Hz', () => {
  const curve = curvedPath();
  function settled(hz) {
    const rig = motion.createCameraRig(curve);
    rig.update(0, 0, true);
    let pose;
    for (let i = 0; i < hz; i++) pose = rig.update(100, 1 / hz, false);
    return pose;
  }
  const reference = settled(120);
  for (const hz of [30, 60]) {
    const pose = settled(hz);
    close(pose.heading, reference.heading);
    pose.eye.forEach((v, i) => close(v, reference.eye[i]));
  }
});

test('camera frames the displayed cars and retains the same oblique angle as their gap changes', () => {
  const rig = motion.createCameraRig(curvedPath());
  const pose = rig.update(100, 0, true, { anchor: [200, 5, 400], span: 40 });
  const framing = (pose.eye[1] - pose.look[1]) / 19.85;
  assert.ok(framing > 2, "wide gaps must not be capped at twice the chase distance");
  close(pose.eye[1] - pose.look[1], 19.85 * framing);
  close(Math.hypot(pose.eye[0] - pose.look[0], pose.eye[2] - pose.look[2]), Math.hypot(17, 10) * framing);
  close(pose.look[0] + Math.cos(pose.heading) * framing, 200);
  close(pose.look[2] + Math.sin(pose.heading) * framing, 400);
});

test('road envelope contains distinct wide GPS lines without moving them back to the centre', () => {
  const distances = Array.from({length: 101}, (_, i) => i);
  const points = distances.map(s => [s, 0, 0]);
  const line = distances.map(s => [s, 8 * Math.sin(s * Math.PI / 100), 0]);
  const path = motion.createPath(points, distances);
  const road = motion.createRoadSurface(path, path.subdivide(0.25), [points, line]);
  assert.ok(road.frameAt(50).right >= 10.1);
  for (let i = 0; i < line.length; i++) {
    const pose = {x: line[i][0], y: 0, z: line[i][1], ang: 0};
    const placed = motion.placeOnRoad(road, pose, i);
    assert.equal(placed.clamped, false);
    close(placed.x, pose.x); close(placed.z, pose.z);
    assert.ok(road.sample(placed.x, placed.z, i));
  }
});

test('four wheel contacts stay above the drawn road even when the progress height is wrong', () => {
  const distances = Array.from({length: 101}, (_, i) => i);
  const points = distances.map(s => [s, 0, 4 * Math.sin(s / 14)]);
  const path = motion.createPath(points, distances);
  const road = motion.createRoadSurface(path, path.subdivide(0.25), [points]);
  for (let station = 0; station <= 100; station += 0.5) {
    const placed = motion.placeOnRoad(road, {x: station, y: -100, z: 2, ang: 0.05}, station + 20);
    assert.equal(placed.clamped, false);
    for (const [x, z] of [[-1.48,-0.84],[-1.48,0.84],[1.52,-0.82],[1.52,0.82]]) {
      const f = placed.forward, r = placed.side;
      const wx = placed.x + f[0] * x + r[0] * z, wz = placed.z + f[2] * x + r[2] * z;
      const wy = placed.y + f[1] * x + r[1] * z;
      const ground = road.sample(wx, wz, station + x);
      assert.ok(ground, 'wheel must remain on asphalt');
      assert.ok(wy >= ground.height + 0.0149, 'wheel must never penetrate the surface');
    }
  }
});

test('a tight elevated corner contains both racing lines and constrains an out-of-bounds pose', () => {
  const distances = Array.from({length: 181}, (_, i) => i);
  const points = distances.map(s => [22 * Math.sin(s / 22), 22 * (1 - Math.cos(s / 22)), 2 * Math.sin(s / 40)]);
  const path = motion.createPath(points, distances);
  const lines = [-6, 7].map(offset => distances.map(s => {
    const p = path.sample(s);
    return [p.x + offset * p.nx, p.z + offset * p.nz, p.y];
  }));
  const road = motion.createRoadSurface(path, path.subdivide(0.25), lines);
  for (const offset of [-6, 7]) for (let s = 0; s <= 180; s += 0.3) {
    const p = path.sample(s), x = p.x + offset * p.nx, z = p.z + offset * p.nz;
    const q = motion.placeOnRoad(road, {...p, x, z}, s);
    assert.equal(q.clamped, false);
    close(q.x, x); close(q.z, z);
    for (const [wx, wz] of [[-1.48,-0.84],[-1.48,0.84],[1.52,-0.82],[1.52,0.82]]) {
      const f = q.forward, r = q.side;
      const ground = road.sample(q.x + f[0] * wx + r[0] * wz, q.z + f[2] * wx + r[2] * wz, s + wx);
      assert.ok(ground, 'each tyre stays within the curved road');
      assert.ok(q.y + f[1] * wx + r[1] * wz >= ground.height + 0.0149);
    }
  }
  const p = path.sample(80), q = motion.placeOnRoad(road, {...p, x:p.x - 45*p.nx, z:p.z - 45*p.nz}, 80);
  assert.equal(q.clamped, true);
  assert.ok(road.sample(q.x, q.z, 80));
});

test('the camera frustum contains both cars for long gaps and portrait or wide views', () => {
  const dot=(a,b)=>a.reduce((v,x,i)=>v+x*b[i],0), sub=(a,b)=>a.map((x,i)=>x-b[i]);
  const norm=a=>a.map(x=>x/Math.hypot(...a));
  for(const aspect of [0.7,16/9,3]) for(const span of [5,90,260]) for(const angle of [0,1,2]) {
    const anchor=[20,3,40], rig=motion.createCameraRig(curvedPath());
    const p=rig.update(100,0,true,{anchor,span,aspect,fov:42});
    const f=norm(sub(p.look,p.eye)), r=norm([-f[2],0,f[0]]);
    const u=[r[1]*f[2]-r[2]*f[1],r[2]*f[0]-r[0]*f[2],r[0]*f[1]-r[1]*f[0]];
    for(const sign of [-1,1]) {
      const car=[anchor[0]+sign*span/2*Math.cos(angle),anchor[1],anchor[2]+sign*span/2*Math.sin(angle)];
      const v=sub(car,p.eye),depth=dot(v,f),half=depth*Math.tan(21*Math.PI/180);
      assert.ok(Math.abs(dot(v,r)) < half*aspect*.95);
      assert.ok(Math.abs(dot(v,u)) < half*.95);
    }
  }
});

test('closed roads have one continuous finish seam and a faster car keeps rolling after crossing', () => {
  const radius=50, length=2*Math.PI*radius;
  const distances=Array.from({length:201},(_,i)=>length*i/200);
  const points=distances.map(s=>[radius*Math.cos(s/radius),radius*Math.sin(s/radius),0]);
  points[points.length-1]=points[0].slice();
  const path=motion.createPath(points,distances),road=motion.createRoadSurface(path,path.subdivide(.25),[points]);
  assert.equal(path.closed,true);
  close(road.frames[0].s,0); close(road.frames.at(-1).s,length);
  for(const axis of ['x','y','z','left','right','fx','fz']) close(road.frames[0][axis],road.frames.at(-1)[axis]);
  const start=path.sample(0),end=path.sample(length);
  close(Math.sin(start.ang),Math.sin(end.ang),1e-6);
  const make=duration=>motion.createTrajectory(points,distances.map(s=>s/length*duration),
    {times:[0,duration],distances:[0,length],speeds:[length/duration,length/duration]},true);
  const fast=make(30),slow=make(30.2),a=fast.sample(30.2),b=slow.sample(30.2);
  assert.ok(a.z>b.z+1.9,'official winner must be physically ahead at the end of the replay');
  assert.ok(a.distance>length);
  const before=fast.sample(30-1e-5),after=fast.sample(30+1e-5);
  assert.ok(Math.hypot(after.x-before.x,after.z-before.z)<.001,'no finish teleport');
  for(const p of [a,b]) assert.ok(road.sample(p.x,p.z,length));
});

test('one replay engine keeps timing independent of lateral racing-line separation', () => {
  const radius=20,length=2*Math.PI*radius,distances=Array.from({length:81},(_,i)=>length*i/80);
  const points=r=>distances.map(s=>[r*Math.cos(s/radius),r*Math.sin(s/radius),0]);
  const car=(r,duration)=>({duration,trajectory:{points:points(r),times:distances.map(s=>s/length*duration),
    motion:{times:[0,duration],distances:[0,2*Math.PI*r],speeds:[2*Math.PI*r/duration,2*Math.PI*r/duration]},continue_after_finish:true}});
  const data={world_track:points(radius),track_s:distances,lap_m:length,ref:car(radius,12),other:car(radius+3,12)};
  const replay=motion.createDuelMotion(data);
  close(replay.gap(0),0);
  for(const time of [1,4,7,11]) {
    const a=replay.pose(true,time),b=replay.pose(false,time);
    assert.ok(Math.hypot(a.x-b.x,a.z-b.z)>2.9);
    assert.ok(Math.abs(replay.gap(time))<.001,'lateral separation must not become a false time gap');
    assert.equal(replay.pose(true,time),a,'all views reuse the identical pose');
  }
  data.other=car(radius+3,12.2);
  const slower=motion.createDuelMotion(data);
  close(slower.gap(12.2),.2);
  assert.ok(Math.abs(slower.gap(6)-.1)<.001);
});

test('optional close chase stays lower and keeps stable attitude through corners', () => {
  const path=curvedPath(), low=motion.createCameraRig(path,'close'), high=motion.createCameraRig(path);
  const a=low.update(100,0,true),b=high.update(100,0,true);
  assert.ok(a.eye[1]-a.look[1] < (b.eye[1]-b.look[1])*.5);
  let previous=low.update(0,0,true);
  for(let s=.1;s<400;s+=.1){const p=low.update(s,1/120,false);
    close(p.eye[1]-p.look[1],2);
    close(Math.hypot(p.eye[0]-p.look[0],p.eye[2]-p.look[2]),Math.hypot(12,3.2));
    assert.ok(Math.abs(p.heading-previous.heading)<.005);previous=p;
  }
});

test('terrain uses shared regular-grid vertices and remains below the entire paved corridor', () => {
  const path=curvedPath(), dense=path.subdivide(.25),road=motion.createRoadSurface(path,dense,[dense.track]);
  const ground=motion.createTerrainGrid(road.frames,8),p=ground.positions;
  assert.equal(p.length,ground.nx*ground.nz*3);
  assert.equal(ground.indices.length,(ground.nx-1)*(ground.nz-1)*6);
  for(let i=0;i<ground.indices.length;i+=3){
    const a=ground.indices[i]*3,b=ground.indices[i+1]*3,c=ground.indices[i+2]*3;
    const up=(p[b+2]-p[a+2])*(p[c]-p[a])-(p[b]-p[a])*(p[c+2]-p[a+2]);
    assert.ok(up>0,'terrain must never fold over itself in XZ');
  }
  for(const f of road.frames)for(const lat of [-f.left,0,f.right]) {
    assert.ok(ground.sample(f.x+f.rx*lat,f.z+f.rz*lat)<f.y-.14,'terrain cannot cover the asphalt');
  }
});

test('close chase frames both cars across long gaps and narrow viewports', () => {
  const dot=(a,b)=>a.reduce((v,x,i)=>v+x*b[i],0),sub=(a,b)=>a.map((x,i)=>x-b[i]);
  const norm=a=>a.map(x=>x/Math.hypot(...a));
  for(const aspect of [.7,3])for(const span of [1,40,200])for(const angle of [0,1,2]){
    const anchor=[20,3,40],p=motion.createCameraRig(curvedPath(),'close').update(100,0,true,{anchor,span,aspect,fov:42});
    close(p.eye[1]-anchor[1],2.8);
    close(p.look[1]-anchor[1],.8);
    const f=norm(sub(p.look,p.eye)),r=norm([-f[2],0,f[0]]);
    const u=[r[1]*f[2]-r[2]*f[1],r[2]*f[0]-r[0]*f[2],r[0]*f[1]-r[1]*f[0]];
    for(const sign of [-1,1]){
      const car=[anchor[0]+sign*span/2*Math.cos(angle),anchor[1],anchor[2]+sign*span/2*Math.sin(angle)];
      const v=sub(car,p.eye),half=dot(v,f)*Math.tan(21*Math.PI/180);
      assert.ok(Math.abs(dot(v,r))<half*aspect*.95);assert.ok(Math.abs(dot(v,u))<half*.95);
    }
  }
});

test('drone camera varies near-far framing smoothly and keeps both cars in frame', () => {
  const path=curvedPath(), drone=motion.createCameraRig(path,'drone');
  const dists=[], heights=[];
  for(let i=0;i<=120;i++){
    const p=drone.update(i*3,1/30,i===0);
    dists.push(Math.hypot(p.eye[0]-p.look[0],p.eye[2]-p.look[2]));
    heights.push(p.eye[1]-p.look[1]);
  }
  assert.ok(Math.max(...dists)-Math.min(...dists)>2.5,'drone should sweep closer and farther');
  assert.ok(Math.max(...heights)-Math.min(...heights)>1.5,'drone should vary altitude smoothly');
  const dot=(a,b)=>a.reduce((v,x,i)=>v+x*b[i],0),sub=(a,b)=>a.map((x,i)=>x-b[i]);
  const norm=a=>a.map(x=>x/Math.hypot(...a));
  const anchor=[20,3,40], span=80, aspect=16/9, fov=48;
  const p=motion.createCameraRig(path,'drone').update(100,0,true,{anchor,span,aspect,fov});
  const f=norm(sub(p.look,p.eye)),r=norm([-f[2],0,f[0]]);
  const u=[r[1]*f[2]-r[2]*f[1],r[2]*f[0]-r[0]*f[2],r[0]*f[1]-r[1]*f[0]];
  for(const sign of [-1,1]){
    const car=[anchor[0]+sign*span/2,anchor[1],anchor[2]];
    const v=sub(car,p.eye),half=dot(v,f)*Math.tan((fov/2)*Math.PI/180);
    assert.ok(Math.abs(dot(v,r))<half*aspect*.98);assert.ok(Math.abs(dot(v,u))<half*.98);
  }
});

test('classify2026Mode lights up SM and OT flags cleanly without a corner badge, and disables SM in wet conditions', () => {
  const pick = (r) => ({ available: r.available, sm: r.sm, smDisabled: !!r.smDisabled, ot: r.ot, tag: r.tag });
  assert.deepEqual(pick(motion.classify2026Mode({hasThrottle:false,throttle:100,speed:310})),{available:false,sm:false,smDisabled:false,ot:false,tag:''});
  assert.deepEqual(pick(motion.classify2026Mode({hasThrottle:true,throttle:45,brake:0,speed:140,turnRate:0.08})),{available:true,sm:false,smDisabled:false,ot:false,tag:''});
  assert.deepEqual(pick(motion.classify2026Mode({hasThrottle:true,throttle:100,brake:0,speed:295,turnRate:0.01,isRaceLike:false,gapBehind:0.4})),{available:true,sm:true,smDisabled:false,ot:false,tag:'SM'});
  assert.deepEqual(pick(motion.classify2026Mode({hasThrottle:true,throttle:100,brake:0,speed:295,turnRate:0.01,isRaceLike:true,gapBehind:0.65})),{available:true,sm:true,smDisabled:false,ot:true,tag:'SM · OT'});
  assert.deepEqual(pick(motion.classify2026Mode({hasThrottle:true,throttle:100,brake:0,speed:295,turnRate:0.01,isRaceLike:true,gapBehind:1.35})),{available:true,sm:true,smDisabled:false,ot:false,tag:'SM'});
  // Wet session: Straight Mode (SM) is disabled by Race Control, while electrical Overtake Mode (OT) can still engage within 1.0s in a race
  assert.deepEqual(pick(motion.classify2026Mode({hasThrottle:true,throttle:100,brake:0,speed:285,turnRate:0.005,isRaceLike:false,gapBehind:0.3,wet:true})),{available:true,sm:false,smDisabled:true,ot:false,tag:''});
  assert.deepEqual(pick(motion.classify2026Mode({hasThrottle:true,throttle:100,brake:0,speed:260,turnRate:0.005,isRaceLike:true,gapBehind:0.7,wet:true})),{available:true,sm:false,smDisabled:true,ot:true,tag:'OT'});
});

test('front-wheel steering follows curvature at a station independently of the lap clock', () => {
  const stations = Array.from({length: 60}, (_, i) => i * 2);
  const radius = 50;
  const points = stations.map(s => [radius*Math.sin(s/radius), radius*(1-Math.cos(s/radius)), 0]);
  const slow = motion.createTrajectory(points, stations);
  const fast = motion.createTrajectory(points, stations.map(t => t/3));
  for (let s = 20; s < 95; s += 0.25) {
    close(slow.steeringAt(s), -Math.atan(3.1/radius), 0.001);
    close(slow.steeringAt(s), fast.steeringAt(s));
  }
});

test('playback preserves speed at low and high refresh rates without oversized camera steps', () => {
  for (const fps of [5, 10, 30, 60, 120]) {
    for (const speed of [0.5, 1, 2, 4]) {
      let time = 0;
      for (let i = 1; i <= fps; ++i) {
        const frame = motion.playbackFrame(time, (i - 1) * 1000 / fps, i * 1000 / fps, speed, 90);
        assert.ok(frame.cameraDt <= 0.1);
        time = frame.time;
      }
      assert.ok(Math.abs(time - speed) < 1e-9);
    }
  }
});

test('resume drops background time and a long visible frame stops at the finish', () => {
  assert.equal(motion.playbackFrame(8, null, 90000, 4, 90).time, 8);
  const frame = motion.playbackFrame(89, 1000, 1500, 4, 90);
  assert.equal(frame.time, 90);
  assert.equal(frame.elapsed, 0.5);
  assert.equal(frame.snap, true);
});

test('stepping through uneven replay samples handles exact times, seeks and endpoints', () => {
  const times = [0, 0.03, 0.19, 0.5];
  for (const [t, prev, next] of [[0,0,0.03], [0.03,0,0.19], [0.1,0.03,0.19], [0.5,0.19,0.5]]) {
    assert.equal(motion.adjacentSample(times, t, -1), prev);
    assert.equal(motion.adjacentSample(times, t, 1), next);
  }
  assert.equal(motion.adjacentSample([0], 0, 1), 0);
});
