/* GridPulse 3D Chase WebGL Engine (Three.js r149)
 * Neutral daylight PBR broadcast CG reconstruction aligned strictly to telemetry keyframes.
 */
(function (global) {
  "use strict";

  function setSRGBTexture(tex) {
    if (!tex || typeof THREE === "undefined") return;
    if ("colorSpace" in tex && THREE.SRGBColorSpace) {
      tex.colorSpace = THREE.SRGBColorSpace;
    } else if (THREE.sRGBEncoding) {
      tex.encoding = THREE.sRGBEncoding;
    }
  }

  function makeSeededRng(seed) {
    let s = seed >>> 0;
    return function () {
      s = (s + 0x6d2b79f5) | 0;
      let t = Math.imul(s ^ (s >>> 15), 1 | s);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function disposeMaterialTextures(mat, sharedSet) {
    if (!mat) return;
    const keys = [
      "map", "bumpMap", "normalMap", "roughnessMap",
      "metalnessMap", "alphaMap", "aoMap", "emissiveMap",
    ];
    for (let i = 0; i < keys.length; i++) {
      const tex = mat[keys[i]];
      if (tex && (!sharedSet || !sharedSet.has(tex)) && typeof tex.dispose === "function") {
        tex.dispose();
      }
    }
  }

  function disposeTree(root, sharedTextures, sharedGeometries) {
    if (!root) return;
    root.traverse(function (obj) {
      if (obj.geometry && (!sharedGeometries || !sharedGeometries.has(obj.geometry))
          && typeof obj.geometry.dispose === "function") {
        obj.geometry.dispose();
      }
      if (obj.material) {
        const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
        for (let i = 0; i < mats.length; i++) {
          disposeMaterialTextures(mats[i], sharedTextures);
          mats[i].dispose();
        }
      }
    });
  }

  function buildAsphaltTextures(maxAniso) {
    const rng = makeSeededRng(20261210);
    const size = 512;

    const colCv = document.createElement("canvas");
    colCv.width = size;
    colCv.height = size;
    const cctx = colCv.getContext("2d");

    const bumpCv = document.createElement("canvas");
    bumpCv.width = size;
    bumpCv.height = size;
    const bctx = bumpCv.getContext("2d");

    const imgCol = cctx.createImageData(size, size);
    const imgBump = bctx.createImageData(size, size);
    const dc = imgCol.data;
    const db = imgBump.data;

    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const idx = (y * size + x) * 4;
        // Subtle weathered aggregate grain (±5 luminance) baked deterministically into tileable 512x512
        const n1 = rng();
        const fine = (n1 - 0.5) * 10;
        const pebble = n1 > 0.94 ? 6 : n1 < 0.06 ? -6 : 0;
        const base = clamp(Math.round(46 + fine + pebble), 36, 62);
        dc[idx] = base - 1;
        dc[idx + 1] = base;
        dc[idx + 2] = base + 3;
        dc[idx + 3] = 255;

        const bv = clamp(Math.round(128 + fine * 3.0 + pebble * 2.5), 80, 185);
        db[idx] = bv;
        db[idx + 1] = bv;
        db[idx + 2] = bv;
        db[idx + 3] = 255;
      }
    }
    cctx.putImageData(imgCol, 0, 0);
    bctx.putImageData(imgBump, 0, 0);

    const colorTex = new THREE.CanvasTexture(colCv);
    colorTex.wrapS = THREE.RepeatWrapping;
    colorTex.wrapT = THREE.RepeatWrapping;
    colorTex.anisotropy = Math.min(8, maxAniso || 1);
    setSRGBTexture(colorTex);

    const bumpTex = new THREE.CanvasTexture(bumpCv);
    bumpTex.wrapS = THREE.RepeatWrapping;
    bumpTex.wrapT = THREE.RepeatWrapping;
    bumpTex.anisotropy = Math.min(8, maxAniso || 1);

    return { colorTex: colorTex, bumpTex: bumpTex };
  }

  function buildGrooveTexture(maxAniso) {
    const canvas=document.createElement("canvas");canvas.width=128;canvas.height=512;
    const ctx=canvas.getContext("2d"),img=ctx.createImageData(128,512),rng=makeSeededRng(7419);
    for(let y=0;y<512;y++)for(let x=0;x<128;x++){
      const edge=Math.sin(Math.PI*x/127)**2;
      const patches=.65+.2*Math.sin(y*Math.PI/64)+.15*(rng()-.5);
      const i=(y*128+x)*4;
      img.data[i]=18;img.data[i+1]=19;img.data[i+2]=20;img.data[i+3]=Math.round(190*edge*patches);
    }
    ctx.putImageData(img,0,0);const tex=new THREE.CanvasTexture(canvas);
    tex.wrapS=THREE.ClampToEdgeWrapping;tex.wrapT=THREE.RepeatWrapping;
    tex.anisotropy=Math.min(8,maxAniso||1);setSRGBTexture(tex);return tex;
  }

  function buildKerbTexture(maxAniso) {
    const cv = document.createElement("canvas");
    cv.width = 64;
    cv.height = 128;
    const ctx = cv.getContext("2d");
    ctx.fillStyle = "#b4322a";
    ctx.fillRect(0, 0, 64, 64);
    ctx.fillStyle = "#d9dde2";
    ctx.fillRect(0, 64, 64, 64);
    const rng = makeSeededRng(77123);
    for (let i = 0; i < 600; i++) {
      const a = rng() > 0.5 ? "rgba(255,255,255,0.03)" : "rgba(0,0,0,0.035)";
      ctx.fillStyle = a;
      ctx.fillRect(rng() * 64, rng() * 128, 2, 2);
    }
    const tex = new THREE.CanvasTexture(cv);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.anisotropy = Math.min(8, maxAniso || 1);
    setSRGBTexture(tex);
    return tex;
  }

  function buildVergeTexture(maxAniso) {
    const rng = makeSeededRng(42069);
    const size = 256;
    const cv = document.createElement("canvas");
    cv.width = size;
    cv.height = size;
    const ctx = cv.getContext("2d");
    const img = ctx.createImageData(size, size);
    const d = img.data;
    for (let i = 0; i < size * size; i++) {
      const n = (rng() - 0.5) * 12;
      const idx = i * 4;
      d[idx] = clamp(Math.round(89 + n), 72, 110);
      d[idx + 1] = clamp(Math.round(108 + n), 90, 128);
      d[idx + 2] = clamp(Math.round(75 + n), 60, 100);
      d[idx + 3] = 255;
    }
    ctx.putImageData(img, 0, 0);
    const tex = new THREE.CanvasTexture(cv);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.anisotropy = Math.min(4, maxAniso || 1);
    setSRGBTexture(tex);
    return tex;
  }

  function buildContactShadowTexture() {
    // 512 (car longitudinal +X = right) x 256 (lateral +Z = down), matching PlaneGeometry(5.8, 2.45) rotated -PI/2 around X
    const w = 512;
    const h = 256;
    const cv = document.createElement("canvas");
    cv.width = w;
    cv.height = h;
    const ctx = cv.getContext("2d");
    ctx.clearRect(0, 0, w, h);

    function softEllipse(cx, cy, rx, ry, alpha) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.scale(rx, ry);
      const grad = ctx.createRadialGradient(0, 0, 0.16, 0, 0, 1.0);
      grad.addColorStop(0.0, "rgba(8,10,14," + alpha.toFixed(3) + ")");
      grad.addColorStop(0.55, "rgba(8,10,14," + (alpha * 0.48).toFixed(3) + ")");
      grad.addColorStop(1.0, "rgba(8,10,14,0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(0, 0, 1.0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    // Floor & rear diffuser AO spine (-2.9..+2.9m along X, -1.225..+1.225m along Z)
    softEllipse(w * 0.47, h * 0.5, w * 0.36, h * 0.30, 0.56);
    softEllipse(w * 0.16, h * 0.5, w * 0.14, h * 0.22, 0.44); // diffuser shadow pocket
    softEllipse(w * 0.90, h * 0.5, w * 0.08, h * 0.34, 0.32); // front wing ground shadow

    // Tight tyre-to-asphalt contact patches + wishbone shadow pockets
    // Rear wheels (~0.16w) & front wheels (~0.76w)
    softEllipse(w * 0.16, h * 0.17, w * 0.088, h * 0.105, 0.78);
    softEllipse(w * 0.16, h * 0.83, w * 0.088, h * 0.105, 0.78);
    softEllipse(w * 0.76, h * 0.17, w * 0.075, h * 0.095, 0.72);
    softEllipse(w * 0.76, h * 0.83, w * 0.075, h * 0.095, 0.72);

    const tex = new THREE.CanvasTexture(cv);
    tex.anisotropy = 4;
    return tex;
  }

  function buildDaylightEnvironment(renderer) {
    const pmrem = new THREE.PMREMGenerator(renderer);
    pmrem.compileEquirectangularShader();

    const envScene = new THREE.Scene();
    envScene.background = new THREE.Color(0xc2d5e8);

    // Soft sky/ground dome inside environment probe so metallic & clearcoat paint reflect sky cleanly
    const domeGeo = new THREE.SphereGeometry(20, 24, 16);
    const pos = domeGeo.attributes.position;
    const cols = new Float32Array(pos.count * 3);
    const zenith = new THREE.Color(0x9abfe2);
    const horizon = new THREE.Color(0xeef2f6);
    const ground = new THREE.Color(0x52585d);
    const tmp = new THREE.Color();
    for (let i = 0; i < pos.count; i++) {
      const y = pos.getY(i) / 20;
      if (y >= 0) {
        tmp.copy(horizon).lerp(zenith, Math.pow(y, 0.65));
      } else {
        tmp.copy(horizon).lerp(ground, Math.min(1, Math.pow(-y, 0.55) * 1.3));
      }
      cols[i * 3] = tmp.r;
      cols[i * 3 + 1] = tmp.g;
      cols[i * 3 + 2] = tmp.b;
    }
    domeGeo.setAttribute("color", new THREE.BufferAttribute(cols, 3));
    const domeMat = new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.BackSide });
    envScene.add(new THREE.Mesh(domeGeo, domeMat));

    // Soft directional daylight bounce panel + side horizon strip for clearcoat specular streaks along sidepods/nose
    const sunDisc = new THREE.Mesh(
      new THREE.PlaneGeometry(10, 6),
      new THREE.MeshBasicMaterial({ color: new THREE.Color(2.2, 2.1, 1.95), side: THREE.DoubleSide })
    );
    sunDisc.position.set(10, 14, 9);
    sunDisc.lookAt(0, 0, 0);
    envScene.add(sunDisc);

    const rimStrip = new THREE.Mesh(
      new THREE.PlaneGeometry(18, 2.2),
      new THREE.MeshBasicMaterial({ color: new THREE.Color(1.4, 1.48, 1.6), side: THREE.DoubleSide })
    );
    rimStrip.position.set(-12, 5, -14);
    rimStrip.lookAt(0, 0, 0);
    envScene.add(rimStrip);

    const rt = pmrem.fromScene(envScene, 0.045);
    disposeTree(envScene, null);
    pmrem.dispose();
    return rt;
  }

  function buildSkyDome() {
    const geo = new THREE.SphereGeometry(520, 28, 16);
    const pos = geo.attributes.position;
    const cols = new Float32Array(pos.count * 3);
    const zenith = new THREE.Color(0x6d98c4);
    const horizon = new THREE.Color(0xd7e1ea);
    const lower = new THREE.Color(0x69706a);
    const c = new THREE.Color();
    for (let i = 0; i < pos.count; i++) {
      const ny = pos.getY(i) / 520;
      if (ny >= 0) {
        c.copy(horizon).lerp(zenith, Math.pow(ny, 0.6));
      } else {
        c.copy(horizon).lerp(lower, Math.min(1, -ny * 4.0));
      }
      cols[i * 3] = c.r;
      cols[i * 3 + 1] = c.g;
      cols[i * 3 + 2] = c.b;
    }
    geo.setAttribute("color", new THREE.BufferAttribute(cols, 3));
    const mat = new THREE.MeshBasicMaterial({
      vertexColors: true,
      side: THREE.BackSide,
      depthWrite: false,
      depthTest: false,
      fog: false,
    });
    const dome = new THREE.Mesh(geo, mat);
    dome.renderOrder = -1000;
    return dome;
  }

  function buildSpritePill(text, bgColor, borderColor, textColor) {
    const cv = document.createElement("canvas");
    cv.width = 160;
    cv.height = 56;
    const ctx = cv.getContext("2d");
    ctx.clearRect(0, 0, cv.width, cv.height);
    ctx.font = "700 24px -apple-system, BlinkMacSystemFont, sans-serif";
    const tw = ctx.measureText(text).width;
    const bw = Math.min(152, Math.max(66, tw + 26));
    const bh = 40;
    const bx = (cv.width - bw) * 0.5;
    const by = (cv.height - bh) * 0.5;
    ctx.fillStyle = bgColor;
    ctx.strokeStyle = borderColor;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(bx, by, bw, bh, 11);
    else ctx.rect(bx, by, bw, bh);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = textColor;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, cv.width * 0.5, cv.height * 0.5 + 1);
    const tex = new THREE.CanvasTexture(cv);
    setSRGBTexture(tex);
    const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: true, depthWrite: false });
    const sp = new THREE.Sprite(mat);
    sp.scale.set(1.55, 0.54, 1);
    return sp;
  }

  // Smooth continuous Catmull-Rom lofted 3D fuselage generator between station profiles { x, wb, wt, y0, y1 }
  function buildLoftGeometry(stations, radialSegs, longSegs) {
    const rSegs = radialSegs || 16;
    const lSegs = longSegs || Math.max(stations.length * 3, 24);
    const pts = stations.map(function (st) {
      return new THREE.Vector4(st.x, st.wb, st.wt, st.y0);
    });
    const tops = stations.map(function (st) {
      return st.y1;
    });

    function catmull1D(vals, t) {
      const n = vals.length - 1;
      const f = clamp(t, 0, 1) * n;
      const i = Math.min(n - 1, Math.floor(f));
      const u = f - i;
      const v0 = vals[Math.max(0, i - 1)];
      const v1 = vals[i];
      const v2 = vals[Math.min(n, i + 1)];
      const v3 = vals[Math.min(n, i + 2)];
      const u2 = u * u;
      const u3 = u2 * u;
      return 0.5 * (2 * v1 + (-v0 + v2) * u + (2 * v0 - 5 * v1 + 4 * v2 - v3) * u2 + (-v0 + 3 * v1 - 3 * v2 + v3) * u3);
    }

    const xs = stations.map(function (s) { return s.x; });
    const wbs = stations.map(function (s) { return s.wb; });
    const wts = stations.map(function (s) { return s.wt; });
    const y0s = stations.map(function (s) { return s.y0; });

    const positions = [];
    const uvs = [];
    const indices = [];

    for (let li = 0; li <= lSegs; li++) {
      const t = li / lSegs;
      const sx = catmull1D(xs, t);
      const wb = Math.max(0.01, catmull1D(wbs, t));
      const wt = Math.max(0.01, catmull1D(wts, t));
      const y0 = catmull1D(y0s, t);
      const y1 = Math.max(y0 + 0.02, catmull1D(tops, t));
      const h = y1 - y0;

      // Cross-section perimeter: smooth super-elliptical arch over top (-Z -> +Y -> +Z) + flat undercut base
      const archSegs = rSegs - 2;
      for (let ri = 0; ri < rSegs; ri++) {
        let py, pz;
        if (ri <= archSegs) {
          const theta = (ri / archSegs) * Math.PI; // 0 (left bottom) -> PI/2 (top) -> PI (right bottom)
          const cosT = Math.cos(theta);
          const sinT = Math.sin(theta);
          const halfW = wb * (1 - 0.35 * sinT) + wt * 0.35 * sinT;
          pz = -Math.sign(cosT) * Math.pow(Math.abs(cosT), 0.78) * halfW;
          py = y0 + Math.pow(sinT, 0.85) * h;
        } else {
          // Flat bottom return chord from right bottom to left bottom
          const frac = (ri - archSegs) / (rSegs - archSegs);
          pz = wb * (1 - 2 * frac);
          py = y0;
        }
        positions.push(sx, py, pz);
        uvs.push(t, ri / rSegs);
      }
    }

    for (let li = 0; li < lSegs; li++) {
      const baseA = li * rSegs;
      const baseB = (li + 1) * rSegs;
      for (let ri = 0; ri < rSegs; ri++) {
        const rNext = (ri + 1) % rSegs;
        indices.push(baseA + ri, baseA + rNext, baseB + rNext);
        indices.push(baseA + ri, baseB + rNext, baseB + ri);
      }
    }
    const endA = 0;
    const endB = lSegs * rSegs;
    for (let ri = 1; ri < rSegs - 1; ri++) {
      indices.push(endA, endA + ri, endA + ri + 1);
      indices.push(endB, endB + ri + 1, endB + ri);
    }
    void pts;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    geo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
    geo.setIndex(indices);
    geo.computeVertexNormals();
    return geo;
  }

  function buildAirfoilGeometry(chord, thickness, span, camber) {
    const halfC = chord * 0.5;
    const shape = new THREE.Shape();
    const steps = 12;
    for (let i = 0; i <= steps; i++) {
      const frac = i / steps; // 0 trailing edge -> 1 leading edge
      const x = -halfC + frac * chord;
      const yt = thickness * 1.45 * (0.2969 * Math.sqrt(frac) - 0.126 * frac - 0.3516 * frac * frac + 0.2843 * Math.pow(frac, 3) - 0.1015 * Math.pow(frac, 4));
      const yc = camber * Math.sin(frac * Math.PI);
      if (i === 0) shape.moveTo(x, yc + yt);
      else shape.lineTo(x, yc + yt);
    }
    for (let i = steps - 1; i >= 0; i--) {
      const frac = i / steps;
      const x = -halfC + frac * chord;
      const yt = thickness * 1.45 * (0.2969 * Math.sqrt(frac) - 0.126 * frac - 0.3516 * frac * frac + 0.2843 * Math.pow(frac, 3) - 0.1015 * Math.pow(frac, 4));
      const yc = camber * Math.sin(frac * Math.PI);
      shape.lineTo(x, yc - yt);
    }
    shape.closePath();
    const geo = new THREE.ExtrudeGeometry(shape, {
      depth: span,
      bevelEnabled: true,
      bevelThickness: 0.004,
      bevelSize: 0.004,
      bevelSegments: 2,
    });
    geo.translate(0, 0, -span * 0.5);
    geo.computeVertexNormals();
    return geo;
  }

  function buildTyreGeometry(radius, halfWidth) {
    // True 64-segment circular Pirelli 18-inch F1 tyre profile with closed inner barrel
    const r = radius;
    const w = halfWidth;
    const pts = [
      new THREE.Vector2(r * 0.53, -w * 0.80),
      new THREE.Vector2(r * 0.56, -w * 0.88),
      new THREE.Vector2(r * 0.68, -w * 0.96),
      new THREE.Vector2(r * 0.84, -w * 0.995),
      new THREE.Vector2(r * 0.945, -w * 0.975),
      new THREE.Vector2(r * 0.986, -w * 0.86),
      new THREE.Vector2(r * 0.998, -w * 0.60),
      new THREE.Vector2(r, 0),
      new THREE.Vector2(r * 0.998, w * 0.60),
      new THREE.Vector2(r * 0.986, w * 0.86),
      new THREE.Vector2(r * 0.945, w * 0.975),
      new THREE.Vector2(r * 0.84, w * 0.995),
      new THREE.Vector2(r * 0.68, w * 0.96),
      new THREE.Vector2(r * 0.56, w * 0.88),
      new THREE.Vector2(r * 0.53, w * 0.80),
      new THREE.Vector2(r * 0.53, -w * 0.80),
    ];
    const geo = new THREE.LatheGeometry(pts, 64);
    geo.rotateX(Math.PI * 0.5);
    geo.computeVertexNormals();
    return geo;
  }

  // Hex paint references are display colours. This bundle uses Three r149's
  // legacy colour management, while the material shader works in linear light.
  function paintColour(hex) {
    const color = new THREE.Color(hex);
    if (THREE.ColorManagement.legacyMode) color.convertSRGBToLinear();
    return color;
  }

  function sidewallInk(car) {
    const names = { S: "SOFT", M: "MEDIUM", H: "HARD", I: "INTERMEDIATE", W: "WET" };
    if (!names[car.tyre]) return null;
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 512;
    const ctx = canvas.getContext("2d");
    ctx.translate(256, 256);
    ctx.strokeStyle = ctx.fillStyle = car.tyre_color;
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.arc(0, 0, 218, 0, Math.PI * 2);
    ctx.stroke();
    ctx.font = "bold 21px sans-serif";
    ctx.textBaseline = "middle";
    ctx.textAlign = "center";
    const family = car.tyre === "I" || car.tyre === "W" ? "CINTURATO" : "P ZERO";
    for (const [word, centre] of [[names[car.tyre], 0], [family, Math.PI]]) {
      const spacing = 0.090;
      Array.from(word).forEach((char, index) => {
        ctx.save();
        ctx.rotate(centre + (index - (word.length - 1) / 2) * spacing);
        ctx.fillText(char, 0, -192);
        ctx.restore();
      });
    }
    const map = new THREE.CanvasTexture(canvas);
    setSRGBTexture(map);
    return new THREE.MeshStandardMaterial({ map: map, alphaTest: 0.35,
      roughness: 0.81, metalness: 0, side: THREE.DoubleSide });
  }

  function addSidewalls(spin, radius, width, ink) {
    if (!ink) return;
    // Follow the three shoulder stations of the rubber mesh. A flat ring at
    // the mean width disappears into the bulging sidewall at grazing angles.
    const profile = [[0.68, 0.96], [0.84, 0.995], [0.945, 0.975]];
    const points = profile.map(([r, w]) => new THREE.Vector2(r * radius, w * width + 0.0015));
    const geometry = new THREE.LatheGeometry(points, 64);
    geometry.rotateX(Math.PI / 2);
    const pos = geometry.attributes.position, uv = geometry.attributes.uv;
    for (let i = 0; i < pos.count; i++) {
      uv.setXY(i, 0.5 + pos.getX(i) / (2 * radius), 0.5 + pos.getY(i) / (2 * radius));
    }
    for (const side of [-1, 1]) {
      const wall = new THREE.Mesh(geometry, ink);
      wall.rotation.y = side < 0 ? Math.PI : 0;
      spin.add(wall);
    }
  }

  function buildWheelBrowGeometry(tyreRadius) {
    // Concentric circular 2026 carbon over-wheel wake deflector (18mm clear of spinning tyre)
    const rIn = tyreRadius + 0.018;
    const rOut = tyreRadius + 0.031;
    const a0 = 0.36 * Math.PI;
    const a1 = 0.96 * Math.PI;
    const shape = new THREE.Shape();
    shape.absarc(0, 0, rOut, a0, a1, false);
    shape.absarc(0, 0, rIn, a1, a0, true);
    shape.closePath();
    const geo = new THREE.ExtrudeGeometry(shape, {
      depth: 0.105,
      bevelEnabled: true,
      bevelThickness: 0.004,
      bevelSize: 0.004,
      bevelSegments: 2,
      curveSegments: 36,
    });
    geo.translate(0, 0, -0.0525);
    geo.computeVertexNormals();
    return geo;
  }

  function stripOuterFrontVanes(sceneRoot) {
    // Remove non-uniformly X-squashed outer wheel-drum/fender triangles (|z| > 0.485)
    // from Carbon_FrontVanes while keeping inboard suspension wishbone fairings intact.
    sceneRoot.traverse(function (obj) {
      if (!obj.isMesh || obj.name !== "Carbon_FrontVanes" || !obj.geometry) return;
      const geo = obj.geometry;
      const pos = geo.attributes && geo.attributes.position;
      if (!pos) return;
      if (geo.index) {
        const src = geo.index.array;
        const kept = [];
        for (let i = 0; i + 2 < src.length; i += 3) {
          const i0 = src[i], i1 = src[i + 1], i2 = src[i + 2];
          const maxAbsZ = Math.max(Math.abs(pos.getZ(i0)), Math.abs(pos.getZ(i1)), Math.abs(pos.getZ(i2)));
          if (maxAbsZ <= 0.485) kept.push(i0, i1, i2);
        }
        geo.setIndex(kept);
      }
      geo.computeBoundingBox();
      geo.computeBoundingSphere();
    });
  }

  function buildSprayTexture() {
    const cv = document.createElement("canvas");
    cv.width = 64;
    cv.height = 64;
    const g = cv.getContext("2d");
    const grad = g.createRadialGradient(32, 32, 2, 32, 32, 31);
    grad.addColorStop(0.0, "rgba(226, 238, 248, 0.58)");
    grad.addColorStop(0.45, "rgba(203, 220, 236, 0.28)");
    grad.addColorStop(1.0, "rgba(180, 200, 220, 0.0)");
    g.fillStyle = grad;
    g.fillRect(0, 0, 64, 64);
    const tex = new THREE.CanvasTexture(cv);
    return tex;
  }

  function buildWetSprayPlume(sprayTex) {
    const count = 34;
    const positions = new Float32Array(count * 3);
    const seeds = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
      seeds[i * 3] = (i / count) + ((i * 17) % 7) * 0.015;
      seeds[i * 3 + 1] = (((i * 29) % 11) / 5.5 - 1.0);
      seeds[i * 3 + 2] = 0.7 + ((i * 13) % 9) * 0.08;
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    const mat = new THREE.PointsMaterial({
      map: sprayTex,
      size: 2.35,
      transparent: true,
      opacity: 0.0,
      depthWrite: false,
      color: 0xdbeafe,
    });
    const points = new THREE.Points(geo, mat);
    points.frustumCulled = false;
    points.renderOrder = 6;
    points.visible = false;
    return { points: points, geo: geo, mat: mat, positions: positions, seeds: seeds, count: count };
  }

  function updateWetSprayPlume(plume, time, speedKmh, active) {
    if (!plume) return;
    const intensity = active ? clamp((speedKmh - 55) / 225, 0, 1) : 0;
    if (intensity <= 0.01) {
      plume.points.visible = false;
      return;
    }
    plume.points.visible = true;
    plume.mat.opacity = 0.42 * intensity;
    plume.mat.size = 1.6 + 1.5 * intensity;
    const pos = plume.positions;
    const seeds = plume.seeds;
    const len = 2.4 + 8.6 * intensity;
    for (let i = 0; i < plume.count; i++) {
      const age = (seeds[i * 3] + time * (1.5 + 1.8 * intensity)) % 1.0;
      const side = seeds[i * 3 + 1];
      const lift = seeds[i * 3 + 2];
      // Local car space: +X is forward, -X is behind rear diffuser/tyres
      pos[i * 3] = -2.25 - age * len;
      pos[i * 3 + 1] = 0.34 + age * (1.45 + 1.35 * intensity) * lift;
      pos[i * 3 + 2] = side * (0.55 + age * (1.25 + 0.9 * intensity));
    }
    plume.geo.attributes.position.needsUpdate = true;
  }

  function buildRainField() {
    const count = 820;
    const positions = new Float32Array(count * 6);
    const seeds = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
      seeds[i * 3] = ((i * 7919) % 1000) / 1000 - 0.5;
      seeds[i * 3 + 1] = ((i * 6271) % 1000) / 1000;
      seeds[i * 3 + 2] = ((i * 4999) % 1000) / 1000 - 0.5;
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    const mat = new THREE.LineBasicMaterial({
      color: 0xcbdcf0,
      transparent: true,
      opacity: 0.34,
      depthWrite: false,
    });
    const lines = new THREE.LineSegments(geo, mat);
    lines.frustumCulled = false;
    lines.renderOrder = 8;
    return { lines: lines, geo: geo, positions: positions, seeds: seeds, count: count };
  }

  function updateRainField(rain, camPos, time) {
    if (!rain) return;
    const spanX = 56, spanY = 26, spanZ = 56;
    const pos = rain.positions, seeds = rain.seeds;
    const fall = time * 24.0;
    for (let i = 0; i < rain.count; i++) {
      const sx = seeds[i * 3] * spanX;
      const sy = ((seeds[i * 3 + 1] * spanY - (fall % spanY) + spanY) % spanY) - 6.0;
      const sz = seeds[i * 3 + 2] * spanZ;
      const x = camPos.x + sx;
      const y = camPos.y + sy;
      const z = camPos.z + sz;
      const o = i * 6;
      pos[o] = x;
      pos[o + 1] = y;
      pos[o + 2] = z;
      pos[o + 3] = x + 0.14;
      pos[o + 4] = y - 1.15;
      pos[o + 5] = z + 0.08;
    }
    rain.geo.attributes.position.needsUpdate = true;
  }

  function buildTrackMeshData(textures, surface, isWet) {
    const group = new THREE.Group();
    const rawFrames = surface.frames;
    if (rawFrames.length < 4) return group;
    // Visual ribbons at ~0.5m spacing have <1.4mm chord sagitta on 22m hairpins while cutting
    // WebGL vertex/triangle build cost and off-road overlap checks dramatically.
    const rawStep = rawFrames.length > 1 ? Math.max(0.05, Math.abs(rawFrames[1].s - rawFrames[0].s)) : 0.25;
    const meshStride = Math.max(1, Math.round(0.5 / rawStep));
    const frames = [];
    for (let i = 0; i < rawFrames.length; i += meshStride) frames.push(rawFrames[i]);
    if (frames[frames.length - 1] !== rawFrames[rawFrames.length - 1]) frames.push(rawFrames[rawFrames.length - 1]);
    const n = frames.length;
    if (n < 4) return group;
    // All surfaces share the envelope used for vehicle grounding and boundary checks.
    function lateral(lat, f) {
      if (lat <= -4.8) return -f.left + lat + 5;
      if (lat >= 4.8) return f.right + lat - 5;
      return lat;
    }

    function isOnAnyRoad(x, z, s, pad) {
      if (surface.sample(x, z, s)) return true;
      if (pad > 0) {
        if (surface.sample(x + pad, z, s) || surface.sample(x - pad, z, s) ||
            surface.sample(x, z + pad, s) || surface.sample(x, z - pad, s)) {
          return true;
        }
      }
      return false;
    }

    function addRibbon(lat0, lat1, y0, y1, mat, opts) {
      const o = opts || {};
      const uvScaleU = o.uvU != null ? o.uvU : 0.25;
      const uvScaleV = o.uvV != null ? o.uvV : 0.25;
      const kerbed = !!o.kerbColors;
      const noFold = !!o.noFold;
      const noRoad = !!o.noRoadOverlap;
      const positions = new Float32Array(n * 2 * 3);
      const uvs = new Float32Array(n * 2 * 2);
      const colors = kerbed ? new Float32Array(n * 2 * 3) : null;
      const indices = [];

      const redC = new THREE.Color(0xb4322b);
      const whtC = new THREE.Color(0xd7dbe0);
      const badVert = noRoad ? new Uint8Array(n) : null;

      for (let i = 0; i < n; i++) {
        const f = frames[i];
        const vOff = i * 6;
        const leftLat = lateral(lat0, f), rightLat = lateral(lat1, f);
        const lx = f.x + f.rx * leftLat, lz = f.z + f.rz * leftLat;
        const rx = f.x + f.rx * rightLat, rz = f.z + f.rz * rightLat;
        positions[vOff] = lx;
        positions[vOff + 1] = typeof y0 === "function" ? y0(f,leftLat) : f.y + y0;
        positions[vOff + 2] = lz;
        positions[vOff + 3] = rx;
        positions[vOff + 4] = typeof y1 === "function" ? y1(f,rightLat) : f.y + y1;
        positions[vOff + 5] = rz;
        if (badVert) {
          const ox = Math.abs(leftLat) > Math.abs(rightLat) ? lx : rx;
          const oz = Math.abs(leftLat) > Math.abs(rightLat) ? lz : rz;
          if (isOnAnyRoad(ox, oz, f.s, 0.25)) badVert[i] = 1;
        }

        const tOff = i * 4;
        uvs[tOff] = leftLat * uvScaleU + (o.uvOffsetU || 0);
        uvs[tOff + 1] = f.s * uvScaleV;
        uvs[tOff + 2] = rightLat * uvScaleU + (o.uvOffsetU || 0);
        uvs[tOff + 3] = f.s * uvScaleV;

        if (kerbed) {
          const isRed = Math.floor(f.s / 3.8) % 2 === 0;
          const kc = isRed ? redC : whtC;
          colors[vOff] = kc.r;
          colors[vOff + 1] = kc.g;
          colors[vOff + 2] = kc.b;
          colors[vOff + 3] = kc.r;
          colors[vOff + 4] = kc.g;
          colors[vOff + 5] = kc.b;
        }

      }
      for (let i = 0; i < n - 1; i++) {
        if (badVert && (badVert[i] || badVert[i + 1])) continue;
        if (noFold) {
          const f = frames[i];
          const p0 = i * 6, p1 = (i + 1) * 6;
          const dl = (positions[p1] - positions[p0]) * f.fx + (positions[p1 + 2] - positions[p0 + 2]) * f.fz;
          const dr = (positions[p1 + 3] - positions[p0 + 3]) * f.fx + (positions[p1 + 5] - positions[p0 + 5]) * f.fz;
          if (dl <= 0.002 || dr <= 0.002) continue;
        }
        const a = i * 2;
        const b = a + 1;
        const c = (i + 1) * 2;
        const d = c + 1;
        indices.push(a, b, c);
        indices.push(b, d, c);
      }

      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
      geo.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
      if (kerbed) {
        geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
      }
      geo.setIndex(indices);
      geo.computeVertexNormals();
      const mesh = new THREE.Mesh(geo, mat);
      mesh.receiveShadow = !!o.receiveShadow;
      mesh.castShadow = !!o.castShadow;
      group.add(mesh);
      return mesh;
    }

    // A single world-space terrain grid replaces the folded wide verge strips.
    const terrain = GridPulseMotion.createTerrainGrid(frames, 8);
    const groundGeo = new THREE.BufferGeometry();
    groundGeo.setAttribute("position", new THREE.BufferAttribute(terrain.positions, 3));
    const groundUv = new Float32Array(terrain.positions.length/3*2);
    for(let i=0;i<terrain.positions.length/3;i++) {
      groundUv[i*2]=terrain.positions[i*3]*.14;groundUv[i*2+1]=terrain.positions[i*3+2]*.14;
    }
    groundGeo.setAttribute("uv", new THREE.BufferAttribute(groundUv,2));
    groundGeo.setIndex(new THREE.BufferAttribute(terrain.indices,1));groundGeo.computeVertexNormals();
    const vergeMat = new THREE.MeshStandardMaterial({map:textures.vergeTex,roughness:.98,metalness:0,envMapIntensity:.3});
    const groundMesh = new THREE.Mesh(groundGeo,vergeMat);groundMesh.receiveShadow=true;group.add(groundMesh);
    // Short stitched banks meet that grid without exposing a floating edge or folding across hairpins.
    addRibbon(-10.5,-7.8,(f,lat)=>Math.min(f.y-.06,terrain.sample(f.x+f.rx*lat,f.z+f.rz*lat)),-.035,vergeMat,{uvU:.14,uvV:.14,receiveShadow:true,noFold:true,noRoadOverlap:true});
    addRibbon(7.8,10.5,-.035,(f,lat)=>Math.min(f.y-.06,terrain.sample(f.x+f.rx*lat,f.z+f.rz*lat)),vergeMat,{uvU:.14,uvV:.14,receiveShadow:true,noFold:true,noRoadOverlap:true});

    // 2. Darker runoff asphalt shoulders (-7.8..-5.85 and +5.85..+7.8)
    const runoffMat = new THREE.MeshStandardMaterial({
      color: isWet ? 0x252a32 : 0x353941,
      map: textures.asphaltColor,
      bumpMap: textures.asphaltBump,
      bumpScale: 0.015,
      roughness: isWet ? 0.34 : 0.90,
      metalness: isWet ? 0.10 : 0.02,
      envMapIntensity: isWet ? 1.25 : 0.45,
    });
    addRibbon(-7.8, -5.85, -0.026, -0.016, runoffMat, { receiveShadow: true, noFold: true, noRoadOverlap: true });
    addRibbon(5.85, 7.8, -0.016, -0.026, runoffMat, { receiveShadow: true, noFold: true, noRoadOverlap: true });

    // 3. Main tarmac follows the shared two-driver envelope, with world-locked UVs.
    const asphaltMat = new THREE.MeshStandardMaterial({
      color: isWet ? 0x9aa4b2 : 0xffffff,
      map: textures.asphaltColor,
      bumpMap: textures.asphaltBump,
      bumpScale: isWet ? 0.012 : 0.018,
      roughness: isWet ? 0.22 : 0.84,
      metalness: isWet ? 0.14 : 0.03,
      envMapIntensity: isWet ? 1.55 : 0.55,
    });
    addRibbon(-5.0, 5.0, 0.0, 0.0, asphaltMat, { receiveShadow: true });

    // 4. Subtle rubbered-in racing groove (low-contrast shading with polygonOffset to avoid flicker)
    const grooveMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      map: textures.grooveTex,
      bumpMap: textures.asphaltBump,
      bumpScale: 0.012,
      transparent: true,
      opacity: isWet ? 0.44 : 0.30,
      roughness: isWet ? 0.16 : 0.72,
      metalness: isWet ? 0.16 : 0.04,
      envMapIntensity: isWet ? 1.65 : 1.0,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    addRibbon(-2.5, 2.5, 0.008, 0.008, grooveMat, { uvU: .2, uvV: 1/32, uvOffsetU: .5, receiveShadow: true });

    // 5. Crisp painted white track-limit lines (-4.98..-4.80, +4.80..+4.98)
    const lineMat = new THREE.MeshStandardMaterial({
      color: 0xd8dde4,
      roughness: 0.72,
      metalness: 0.02,
      envMapIntensity: 0.32,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
    addRibbon(-4.98, -4.80, 0.011, 0.011, lineMat, { receiveShadow: true });
    addRibbon(4.80, 4.98, 0.011, 0.011, lineMat, { receiveShadow: true });

    // 6. Beveled 3D FIA kerbs (±5.0 to ±5.88m) using world-locked UV concrete texture (1 repeat = 8m -> 4m red / 4m white)
    const kerbMat = new THREE.MeshStandardMaterial({
      map: textures.kerbTex,
      roughness: 0.78,
      metalness: 0.02,
      envMapIntensity: 0.30,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    addRibbon(-5.88, -5.0, 0.052, 0.012, kerbMat, { uvU: 1.0, uvV: 0.125, receiveShadow: true, noFold: true });
    addRibbon(5.0, 5.88, 0.012, 0.052, kerbMat, { uvU: 1.0, uvV: 0.125, receiveShadow: true, noFold: true });

    // 7. Trackside metallic safety barriers at ±8.0m (skip tight-corner folds and cross-leg road intrusions)
    const barrierMat = new THREE.MeshStandardMaterial({
      color: 0x6f7782,
      roughness: 0.48,
      metalness: 0.45,
      envMapIntensity: 0.85,
      side: THREE.DoubleSide,
    });
    function addWall(lat) {
      const positions = new Float32Array(n * 2 * 3);
      const blocked = new Uint8Array(n);
      const indices = [];
      for (let i = 0; i < n; i++) {
        const f = frames[i];
        const off = i * 6;
        const wx = f.x + f.rx * lateral(lat, f);
        const wz = f.z + f.rz * lateral(lat, f);
        positions[off] = wx;
        positions[off + 1] = f.y - 0.04;
        positions[off + 2] = wz;
        positions[off + 3] = wx;
        positions[off + 4] = f.y + 0.86;
        positions[off + 5] = wz;
        if (isOnAnyRoad(wx, wz, f.s, 1.25)) blocked[i] = 1;
      }
      for (let i = 0; i < n - 1; i++) {
        if (blocked[i] || blocked[i + 1]) continue;
        const f = frames[i];
        const p0 = i * 6, p1 = (i + 1) * 6;
        const fwd = (positions[p1] - positions[p0]) * f.fx + (positions[p1 + 2] - positions[p0 + 2]) * f.fz;
        if (fwd <= 0.002) continue;
        const a = i * 2;
        const b = a + 1;
        const c = (i + 1) * 2;
        const d = c + 1;
        indices.push(a, b, c);
        indices.push(b, d, c);
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
      geo.setIndex(indices);
      geo.computeVertexNormals();
      const m = new THREE.Mesh(geo, barrierMat);
      m.castShadow = true;
      m.receiveShadow = true;
      group.add(m);
    }
    addWall(-8.0);
    addWall(8.0);

    // 7b. Instanced trackside catch-fence posts every ~28m (never placed on or near any road surface)
    const meshStep = frames.length > 1 ? Math.max(0.1, Math.abs(frames[1].s - frames[0].s)) : 0.5;
    const stride = Math.max(1, Math.round(28 / meshStep));
    if (frames.length > stride) {
      const count = Math.floor(frames.length / stride);
      const placements = [];
      for (let k = 0; k < count; k++) {
        const f = frames[k * stride];
        const yaw = -Math.atan2(f.fz, f.fx);
        [-f.left - 3.05, f.right + 3.05].forEach(function (lat) {
          const px = f.x + f.rx * lat, pz = f.z + f.rz * lat;
          if (!isOnAnyRoad(px, pz, f.s, 1.5)) {
            placements.push([px, f.y + 1.38, pz, yaw]);
          }
        });
      }
      if (placements.length > 0) {
        const postGeo = new THREE.BoxGeometry(0.10, 2.8, 0.10);
        const postMat = new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.55, metalness: 0.45 });
        const posts = new THREE.InstancedMesh(postGeo, postMat, placements.length);
        const dummy = new THREE.Object3D();
        for (let i = 0; i < placements.length; i++) {
          const p = placements[i];
          dummy.position.set(p[0], p[1], p[2]);
          dummy.rotation.set(0, p[3], 0);
          dummy.updateMatrix();
          posts.setMatrixAt(i, dummy.matrix);
        }
        posts.instanceMatrix.needsUpdate = true;
        group.add(posts);
      }
    }

    // 8. Start/finish painted grid line at s = 0
    if (frames.length > 2) {
      const f0 = frames.find(f => f.s >= 0) || frames[0];
      const sfCv = document.createElement("canvas");
      sfCv.width = 256;
      sfCv.height = 32;
      const sctx = sfCv.getContext("2d");
      for (let r = 0; r < 2; r++) {
        for (let c = 0; c < 16; c++) {
          sctx.fillStyle = (r + c) % 2 === 0 ? "#e2e6eb" : "#22262d";
          sctx.fillRect(c * 16, r * 16, 16, 16);
        }
      }
      const sfTex = new THREE.CanvasTexture(sfCv);
      setSRGBTexture(sfTex);
      const sfMesh = new THREE.Mesh(
        new THREE.PlaneGeometry(1.4, f0.left + f0.right - 0.6),
        new THREE.MeshStandardMaterial({
          map: sfTex,
          roughness: 0.70,
          metalness: 0.02,
          polygonOffset: true,
          polygonOffsetFactor: -3,
          polygonOffsetUnits: -3,
        })
      );
      sfMesh.rotation.order = "YXZ";
      sfMesh.rotation.x = -Math.PI * 0.5;
      sfMesh.rotation.y = -Math.atan2(f0.fz, f0.fx);
      sfMesh.position.set(f0.x + f0.rx * (f0.right - f0.left) / 2, f0.y + 0.016, f0.z + f0.rz * (f0.right - f0.left) / 2);
      sfMesh.receiveShadow = true;
      group.add(sfMesh);

      // 8b. Start/finish overhead broadcast gantry arch + 5 F1 start-light pods
      const gantry = new THREE.Group();
      const span = f0.left + f0.right + 7.2;
      const gMat = new THREE.MeshStandardMaterial({ color: 0x262d38, roughness: 0.42, metalness: 0.65 });
      const fasciaMat = new THREE.MeshStandardMaterial({ color: 0x151a22, roughness: 0.36, metalness: 0.25 });
      const stripMat = new THREE.MeshStandardMaterial({ color: 0xe10600, roughness: 0.32, metalness: 0.12 });
      const podMat = new THREE.MeshStandardMaterial({ color: 0x11151c, roughness: 0.45, metalness: 0.5 });
      const leftP = new THREE.Mesh(new THREE.BoxGeometry(0.45, 5.8, 0.45), gMat);
      leftP.position.set(0, 2.9, -span * 0.5);
      const rightP = new THREE.Mesh(new THREE.BoxGeometry(0.45, 5.8, 0.45), gMat);
      rightP.position.set(0, 2.9, span * 0.5);
      const beam = new THREE.Mesh(new THREE.BoxGeometry(0.85, 1.05, span + 0.5), fasciaMat);
      beam.position.set(0, 5.55, 0);
      const accent = new THREE.Mesh(new THREE.BoxGeometry(0.90, 0.14, span + 0.52), stripMat);
      accent.position.set(0, 5.08, 0);
      gantry.add(leftP, rightP, beam, accent);
      for (let lp = -2; lp <= 2; lp++) {
        const pod = new THREE.Mesh(new THREE.BoxGeometry(0.28, 0.42, 0.24), podMat);
        pod.position.set(0.15, 4.72, lp * 0.85);
        gantry.add(pod);
      }
      gantry.rotation.y = -Math.atan2(f0.fz, f0.fx);
      gantry.position.set(f0.x + f0.rx * (f0.right - f0.left) / 2, f0.y, f0.z + f0.rz * (f0.right - f0.left) / 2);
      group.add(gantry);
    }

    return group;
  }

  function buildCarRig(carData, isRef, contactTex) {
    const rig = new THREE.Group();

    const livery = resolveLivery2026(carData);
    const paintColor = paintColour(livery.primary);
    const darkPaint = paintColour(livery.wings);

    // Distinct calibrated PBR materials
    const paintMat = new THREE.MeshPhysicalMaterial({
      color: paintColor,
      metalness: 0.26,
      roughness: 0.20,
      clearcoat: 0.94,
      clearcoatRoughness: 0.07,
      envMapIntensity: 0.95,
    });
    const darkPaintMat = new THREE.MeshPhysicalMaterial({
      color: darkPaint,
      metalness: 0.24,
      roughness: 0.28,
      clearcoat: 0.78,
      clearcoatRoughness: 0.12,
      envMapIntensity: 0.85,
      side: THREE.DoubleSide,
    });
    const trimWhiteMat = new THREE.MeshPhysicalMaterial({
      color: 0xdce1e7,
      metalness: 0.08,
      roughness: 0.24,
      clearcoat: 0.82,
      clearcoatRoughness: 0.10,
      envMapIntensity: 0.72,
    });
    const carbonMat = new THREE.MeshStandardMaterial({
      color: paintColour("#30343a"),
      metalness: 0.04,
      roughness: 0.54,
      envMapIntensity: 0.45,
      side: THREE.DoubleSide,
    });
    const rubberMat = new THREE.MeshStandardMaterial({
      color: paintColour("#24262a"),
      metalness: 0.02,
      roughness: 0.90,
      envMapIntensity: 0.14,
    });
    const rimMetalMat = new THREE.MeshStandardMaterial({
      color: 0x626b78,
      metalness: 0.84,
      roughness: 0.28,
      envMapIntensity: 1.2,
    });
    const exhaustMetalMat = new THREE.MeshStandardMaterial({
      color: 0x9aa4b2,
      metalness: 0.92,
      roughness: 0.22,
      envMapIntensity: 1.35,
    });
    const visorMat = new THREE.MeshPhysicalMaterial({
      color: 0x111722,
      metalness: 0.82,
      roughness: 0.08,
      clearcoat: 1.0,
      envMapIntensity: 1.4,
    });
    const tyreStripeMat = sidewallInk(carData);
    const tailLightMat = new THREE.MeshStandardMaterial({
      color: 0x7c1818,
      emissive: new THREE.Color(0xc81414),
      emissiveIntensity: 0.0,
      roughness: 0.25,
      metalness: 0.1,
    });
    const tCamMat = new THREE.MeshStandardMaterial({
      color: isRef ? 0x22262e : 0xdcb422,
      roughness: 0.35,
      metalness: 0.15,
    });

    const ghostMats = [
      paintMat, darkPaintMat, trimWhiteMat, carbonMat, rubberMat,
      rimMetalMat, exhaustMetalMat, visorMat, tyreStripeMat, tailLightMat, tCamMat,
    ];

    // 1. Soft underbody & tyre contact shadow decal directly anchored at y = +0.006m
    const contactMat = new THREE.MeshBasicMaterial({
      map: contactTex,
      transparent: true,
      opacity: 0.82,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -3,
      polygonOffsetUnits: -3,
    });
    const contactMesh = new THREE.Mesh(new THREE.PlaneGeometry(5.45, 2.28), contactMat);
    contactMesh.rotation.x = -Math.PI * 0.5;
    contactMesh.position.set(0.0, 0.008, 0);
    contactMesh.renderOrder = 1;
    rig.add(contactMesh);

    const bodyGroup = new THREE.Group();
    rig.add(bodyGroup);

    // 2. Sculpted carbon floor & rear Venturi diffuser (sitting faithfully at y = 0.045m ride height)
    const floorShape = new THREE.Shape();
    floorShape.moveTo(-2.35, -0.54);
    floorShape.lineTo(-1.60, -0.92);
    floorShape.lineTo(1.05, -0.88);
    floorShape.lineTo(1.62, -0.44);
    floorShape.lineTo(1.62, 0.44);
    floorShape.lineTo(1.05, 0.88);
    floorShape.lineTo(-1.60, 0.92);
    floorShape.lineTo(-2.35, 0.54);
    floorShape.closePath();
    const floorGeo = new THREE.ExtrudeGeometry(floorShape, {
      depth: 0.042,
      bevelEnabled: true,
      bevelThickness: 0.008,
      bevelSize: 0.015,
      bevelSegments: 2,
    });
    floorGeo.rotateX(Math.PI * 0.5);
    const floorMesh = new THREE.Mesh(floorGeo, carbonMat);
    floorMesh.position.y = 0.088;
    floorMesh.castShadow = true;
    floorMesh.receiveShadow = true;
    bodyGroup.add(floorMesh);

    // Rear Venturi diffuser housing + 3 vertical diffuser strakes
    const diffMesh = new THREE.Mesh(new THREE.BoxGeometry(0.55, 0.16, 1.02), carbonMat);
    diffMesh.position.set(-2.38, 0.17, 0);
    diffMesh.rotation.z = 0.24;
    diffMesh.castShadow = true;
    bodyGroup.add(diffMesh);

    const strakeGeo = new THREE.BoxGeometry(0.46, 0.16, 0.025);
    [-0.34, 0, 0.34].forEach(function (sz) {
      const sMesh = new THREE.Mesh(strakeGeo, carbonMat);
      sMesh.position.set(-2.46, 0.14, sz);
      bodyGroup.add(sMesh);
    });

    // Floor edge aero wings
    const edgeGeo = new THREE.BoxGeometry(2.1, 0.045, 0.06);
    [-0.90, 0.90].forEach(function (ez) {
      const eMesh = new THREE.Mesh(edgeGeo, darkPaintMat);
      eMesh.position.set(-0.35, 0.11, ez);
      eMesh.castShadow = true;
      bodyGroup.add(eMesh);
    });

    // 3. Organic Coke-Bottle Sidepods, Engine Cover Spine & Pointed Monocoque/Nosecone (smooth continuous splines)
    const hullGeo = buildLoftGeometry([
      { x: -2.18, wb: 0.14, wt: 0.08, y0: 0.14, y1: 0.50 },
      { x: -1.45, wb: 0.36, wt: 0.24, y0: 0.12, y1: 0.54 },
      { x: -0.45, wb: 0.72, wt: 0.60, y0: 0.10, y1: 0.53 },
      { x: 0.55, wb: 0.68, wt: 0.56, y0: 0.11, y1: 0.50 },
      { x: 0.98, wb: 0.50, wt: 0.42, y0: 0.12, y1: 0.46 },
      { x: 1.35, wb: 0.26, wt: 0.21, y0: 0.14, y1: 0.45 },
      { x: 2.58, wb: 0.09, wt: 0.07, y0: 0.12, y1: 0.22 },
    ], 18, 28);
    const hullMesh = new THREE.Mesh(hullGeo, paintMat);
    hullMesh.castShadow = true;
    hullMesh.receiveShadow = true;
    bodyGroup.add(hullMesh);

    // Dark sidepod radiator intake mouths
    const intakeGeo = new THREE.BoxGeometry(0.12, 0.25, 0.32);
    [-0.44, 0.44].forEach(function (iz) {
      const im = new THREE.Mesh(intakeGeo, carbonMat);
      im.position.set(0.84, 0.33, iz);
      bodyGroup.add(im);
    });

    // Spine / Airbox + Shark Fin
    const spineGeo = buildLoftGeometry([
      { x: -2.12, wb: 0.11, wt: 0.05, y0: 0.38, y1: 0.56 },
      { x: -0.55, wb: 0.26, wt: 0.14, y0: 0.50, y1: 0.85 },
      { x: 0.18, wb: 0.28, wt: 0.18, y0: 0.52, y1: 0.87 },
      { x: 0.62, wb: 0.24, wt: 0.17, y0: 0.46, y1: 0.58 },
    ], 16, 16);
    const spineMesh = new THREE.Mesh(spineGeo, darkPaintMat);
    spineMesh.castShadow = true;
    bodyGroup.add(spineMesh);

    const sharkFin = new THREE.Mesh(new THREE.BoxGeometry(1.52, 0.26, 0.025), darkPaintMat);
    sharkFin.position.set(-1.26, 0.82, 0);
    sharkFin.rotation.z = 0.09;
    sharkFin.castShadow = true;
    bodyGroup.add(sharkFin);

    // Nosecone highlight stripe & FOM T-cam pod
    const noseStripe = new THREE.Mesh(new THREE.BoxGeometry(1.38, 0.025, 0.11), isRef ? trimWhiteMat : darkPaintMat);
    noseStripe.position.set(1.86, 0.36, 0);
    noseStripe.rotation.z = -0.175;
    bodyGroup.add(noseStripe);

    const tCamStem = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.10, 0.04), carbonMat);
    tCamStem.position.set(0.05, 0.90, 0);
    bodyGroup.add(tCamStem);
    const tCamPod = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.05, 0.34), tCamMat);
    tCamPod.position.set(0.05, 0.96, 0);
    tCamPod.castShadow = true;
    bodyGroup.add(tCamPod);

    // 4. Recessed Cockpit, Driver Helmet + Visor, Curved Halo & Wing Mirrors
    const cockpit = new THREE.Mesh(new THREE.BoxGeometry(0.84, 0.12, 0.38), carbonMat);
    cockpit.position.set(0.24, 0.52, 0);
    bodyGroup.add(cockpit);

    const helmet = new THREE.Mesh(new THREE.SphereGeometry(0.165, 18, 14), trimWhiteMat);
    helmet.scale.set(1.12, 0.96, 0.94);
    helmet.position.set(0.08, 0.68, 0);
    helmet.castShadow = true;
    bodyGroup.add(helmet);

    const visor = new THREE.Mesh(
      new THREE.CylinderGeometry(0.168, 0.168, 0.075, 16, 1, false, -0.75, 1.5),
      visorMat
    );
    visor.rotation.y = Math.PI * 0.5;
    visor.position.set(0.10, 0.69, 0);
    bodyGroup.add(visor);

    // Smooth curved Halo arch via CatmullRomCurve3 + central front hoop strut
    const haloCurve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(-0.14, 0.62, -0.22),
      new THREE.Vector3(0.24, 0.80, -0.19),
      new THREE.Vector3(0.68, 0.77, 0),
      new THREE.Vector3(0.24, 0.80, 0.19),
      new THREE.Vector3(-0.14, 0.62, 0.22),
    ]);
    const haloTube = new THREE.Mesh(new THREE.TubeGeometry(haloCurve, 24, 0.026, 8, false), carbonMat);
    haloTube.castShadow = true;
    bodyGroup.add(haloTube);

    const haloPost = new THREE.Mesh(new THREE.CylinderGeometry(0.024, 0.030, 0.26, 8), carbonMat);
    haloPost.position.set(0.66, 0.65, 0);
    haloPost.rotation.z = -0.22;
    haloPost.castShadow = true;
    bodyGroup.add(haloPost);

    [-0.64, 0.64].forEach(function (mz) {
      const stalk = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.025, 0.20), carbonMat);
      stalk.position.set(0.48, 0.52, mz * 0.82);
      bodyGroup.add(stalk);
      const mir = new THREE.Mesh(new THREE.BoxGeometry(0.10, 0.06, 0.14), paintMat);
      mir.position.set(0.48, 0.55, mz);
      mir.castShadow = true;
      bodyGroup.add(mir);
    });

    // 5. Front Wing (cambered airfoil mainplane & cascade flap + sculpted rounded endplates)
    const fwMain = new THREE.Mesh(buildAirfoilGeometry(0.48, 0.036, 2.0, -0.02), paintMat);
    fwMain.position.set(2.44, 0.10, 0);
    fwMain.castShadow = true;
    bodyGroup.add(fwMain);

    const fwFlap = new THREE.Mesh(buildAirfoilGeometry(0.28, 0.028, 1.92, -0.02), darkPaintMat);
    fwFlap.position.set(2.26, 0.15, 0);
    fwFlap.rotation.z = -0.18;
    fwFlap.castShadow = true;
    bodyGroup.add(fwFlap);

    const fwEndShape = new THREE.Shape();
    fwEndShape.moveTo(-0.30, 0);
    fwEndShape.lineTo(0.28, 0);
    fwEndShape.quadraticCurveTo(0.32, 0.09, 0.22, 0.22);
    fwEndShape.lineTo(-0.24, 0.26);
    fwEndShape.quadraticCurveTo(-0.32, 0.18, -0.30, 0);
    const fwEndGeo = new THREE.ExtrudeGeometry(fwEndShape, {
      depth: 0.032,
      bevelEnabled: true,
      bevelThickness: 0.005,
      bevelSize: 0.005,
      bevelSegments: 2,
    });
    fwEndGeo.translate(0, 0, -0.016);
    [-1.01, 1.01].forEach(function (ez) {
      const ep = new THREE.Mesh(fwEndGeo, darkPaintMat);
      ep.position.set(2.40, 0.08, ez);
      ep.castShadow = true;
      bodyGroup.add(ep);
    });

    // 6. Swan-Neck Rear Wing Assembly (airfoil planes, fixed race attitude — never guesses DRS from speed)
    const beamWing = new THREE.Mesh(buildAirfoilGeometry(0.30, 0.034, 0.88, -0.022), carbonMat);
    beamWing.position.set(-2.36, 0.44, 0);
    beamWing.rotation.z = -0.14;
    beamWing.castShadow = true;
    bodyGroup.add(beamWing);

    const rwPylon = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.46, 0.036), carbonMat);
    rwPylon.position.set(-2.14, 0.68, 0);
    rwPylon.castShadow = true;
    bodyGroup.add(rwPylon);

    const rwMain = new THREE.Mesh(buildAirfoilGeometry(0.34, 0.042, 1.10, -0.03), darkPaintMat);
    rwMain.position.set(-2.38, 0.80, 0);
    rwMain.rotation.z = -0.14;
    rwMain.castShadow = true;
    bodyGroup.add(rwMain);

    const drsPivot = new THREE.Group();
    drsPivot.position.set(-2.34, 0.91, 0);
    const drsFlap = new THREE.Mesh(buildAirfoilGeometry(0.24, 0.032, 1.08, -0.025), paintMat);
    drsFlap.position.set(-0.14, 0.02, 0);
    drsFlap.rotation.z = -0.35;
    drsFlap.castShadow = true;
    drsPivot.add(drsFlap);
    bodyGroup.add(drsPivot);

    const rwEndShape = new THREE.Shape();
    rwEndShape.moveTo(-0.30, 0);
    rwEndShape.lineTo(0.24, 0);
    rwEndShape.quadraticCurveTo(0.30, 0.28, 0.22, 0.64);
    rwEndShape.lineTo(-0.28, 0.68);
    rwEndShape.quadraticCurveTo(-0.34, 0.35, -0.30, 0);
    const rwEndGeo = new THREE.ExtrudeGeometry(rwEndShape, {
      depth: 0.036,
      bevelEnabled: true,
      bevelThickness: 0.005,
      bevelSize: 0.005,
      bevelSegments: 2,
    });
    rwEndGeo.translate(0, 0, -0.018);
    [-0.57, 0.57].forEach(function (ez) {
      const rwEp = new THREE.Mesh(rwEndGeo, darkPaintMat);
      rwEp.position.set(-2.40, 0.34, ez);
      rwEp.castShadow = true;
      bodyGroup.add(rwEp);
    });

    const exhaust = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.062, 0.24, 14), exhaustMetalMat);
    exhaust.rotation.z = Math.PI * 0.5;
    exhaust.position.set(-2.44, 0.41, 0);
    bodyGroup.add(exhaust);

    const tailLight = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.12, 0.06), tailLightMat);
    tailLight.position.set(-2.62, 0.27, 0);
    bodyGroup.add(tailLight);

    // 7. Double-Wishbone Suspension Struts + Uprights + Brake Discs (non-glowing without temp data) + 4 Wheels
    function addStrut(p1, p2) {
      const a = new THREE.Vector3(p1[0], p1[1], p1[2]);
      const b = new THREE.Vector3(p2[0], p2[1], p2[2]);
      const len = a.distanceTo(b);
      const geo = new THREE.CylinderGeometry(0.016, 0.016, len, 8);
      const mesh = new THREE.Mesh(geo, carbonMat);
      mesh.position.copy(a).add(b).multiplyScalar(0.5);
      mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.clone().sub(a).normalize());
      mesh.castShadow = true;
      bodyGroup.add(mesh);
    }

    const steerPivots = [];
    const spinWheels = [];
    const wheelRadii = [];
    const wheelSpecs = [
      { x: 1.52, z: -0.82, r: 0.34, hw: 0.165, front: true, side: -1 },
      { x: 1.52, z: 0.82, r: 0.34, hw: 0.165, front: true, side: 1 },
      { x: -1.48, z: -0.84, r: 0.36, hw: 0.20, front: false, side: -1 },
      { x: -1.48, z: 0.84, r: 0.36, hw: 0.20, front: false, side: 1 },
    ];

    wheelSpecs.forEach(function (ws) {
      const pivot = new THREE.Group();
      pivot.position.set(ws.x, ws.r, ws.z); // bottom of tyre sits exactly at localY = 0.000m!
      bodyGroup.add(pivot);
      if (ws.front) steerPivots.push(pivot);

      // Fixed upright carrier + carbon brake duct + non-glowing dark steel disc inside inner wheel opening
      const inOffZ = -ws.side * (ws.hw * 0.88);
      const upright = new THREE.Mesh(new THREE.CylinderGeometry(ws.r * 0.42, ws.r * 0.42, 0.08, 16), carbonMat);
      upright.rotation.x = Math.PI * 0.5;
      upright.position.z = inOffZ;
      pivot.add(upright);

      const disc = new THREE.Mesh(new THREE.CylinderGeometry(ws.r * 0.36, ws.r * 0.36, 0.03, 18), rimMetalMat);
      disc.rotation.x = Math.PI * 0.5;
      disc.position.z = inOffZ + ws.side * 0.025;
      pivot.add(disc);

      // Upper & lower A-arms + pushrod terminating cleanly at the upright center
      const inX = ws.front ? 1.42 : -1.38;
      const inZ = ws.side * 0.22;
      const outZ = ws.z - ws.side * (ws.hw * 0.88);
      addStrut([inX + 0.18, ws.r + 0.08, inZ], [ws.x, ws.r + 0.075, outZ]);
      addStrut([inX - 0.18, ws.r + 0.08, inZ], [ws.x, ws.r + 0.075, outZ]);
      addStrut([inX + 0.16, ws.r - 0.11, inZ], [ws.x, ws.r - 0.095, outZ]);
      addStrut([inX - 0.16, ws.r - 0.11, inZ], [ws.x, ws.r - 0.095, outZ]);
      addStrut([inX - 0.10, ws.r + 0.18, inZ * 0.95], [ws.x, ws.r - 0.05, outZ]);

      const spin = new THREE.Group();
      pivot.add(spin);
      spinWheels.push(spin);
      wheelRadii.push(ws.r);

      const tyreMesh = new THREE.Mesh(buildTyreGeometry(ws.r, ws.hw), rubberMat);
      tyreMesh.castShadow = true;
      tyreMesh.receiveShadow = true;
      pivot.add(tyreMesh);

      // Recessed alloy wheel cover + center lock nut + Pirelli compound sidewall stripe
      const rimMesh = new THREE.Mesh(
        new THREE.CylinderGeometry(ws.r * 0.56, ws.r * 0.56, ws.hw * 1.92, 24),
        rimMetalMat
      );
      rimMesh.rotation.x = Math.PI * 0.5;
      spin.add(rimMesh);

      const nutMesh = new THREE.Mesh(
        new THREE.CylinderGeometry(ws.r * 0.14, ws.r * 0.14, ws.hw * 2.02, 8),
        exhaustMetalMat
      );
      nutMesh.rotation.x = Math.PI * 0.5;
      spin.add(nutMesh);

      addSidewalls(spin, ws.r, ws.hw, tyreStripeMat);
    });

    const carObj = {
      rig: rig,
      bodyGroup: bodyGroup,
      contactMat: contactMat,
      ghostMats: ghostMats,
      steerPivots: steerPivots,
      spinWheels: spinWheels,
      wheelRadii: wheelRadii,
      drsPivot: drsPivot,
      tailLightMat: tailLightMat,
      materials: {
        paintMat: paintMat,
        darkPaintMat: darkPaintMat,
        trimWhiteMat: trimWhiteMat,
        carbonMat: carbonMat,
        tyreStripeMat: tyreStripeMat,
        visorMat: visorMat,
        tCamMat: tCamMat,
        tailLightMat: tailLightMat,
      },
      pitchRad: 0,
    };
    attachAeroVisuals(carObj, bodyGroup);
    return carObj;
  }

  const TEAM_LIVERIES_2026 = {
    "red bull": { primary: "#102859", secondary: "#0b1734", nose: "#ffd400", accent: "#e10600", wings: "#102044", mode: 1, rough: 0.29, metal: 0.12, coat: 0.58 },
    "racing bulls": { primary: "#f4f6fa", secondary: "#1a306e", nose: "#f4f6fa", accent: "#e10600", wings: "#1a306e", mode: 2, rough: 0.20, metal: 0.10, coat: 0.95 },
    "mercedes": { primary: "#181e27", secondary: "#cfd7e2", nose: "#d4dce6", accent: "#00e5cc", wings: "#181e27", mode: 3, rough: 0.22, metal: 0.36, coat: 0.88 },
    "ferrari": { primary: "#e00606", secondary: "#14171d", nose: "#ffd400", accent: "#f8fafc", wings: "#e00606", mode: 4, rough: 0.27, metal: 0.08, coat: 0.78 },
    "mclaren": { primary: "#ff7e00", secondary: "#181d25", nose: "#ff7e00", accent: "#ff7e00", wings: "#191e27", mode: 5, rough: 0.20, metal: 0.12, coat: 0.92 },
    "aston martin": { primary: "#007361", secondary: "#082824", nose: "#007361", accent: "#d4f000", wings: "#09362f", mode: 6, rough: 0.18, metal: 0.32, coat: 0.96 },
    "alpine": { primary: "#0088d6", secondary: "#151922", nose: "#ff5ca2", accent: "#ff5ca2", wings: "#0074b8", mode: 7, rough: 0.22, metal: 0.22, coat: 0.85 },
    "audi": { primary: "#c8d0da", secondary: "#161a22", nose: "#c8d0da", accent: "#e51b14", wings: "#161a22", mode: 8, rough: 0.24, metal: 0.38, coat: 0.82 },
    "sauber": { primary: "#c8d0da", secondary: "#161a22", nose: "#c8d0da", accent: "#e51b14", wings: "#161a22", mode: 8, rough: 0.24, metal: 0.38, coat: 0.82 },
    "kick sauber": { primary: "#161920", secondary: "#161920", nose: "#52e252", accent: "#52e252", wings: "#161920", mode: 6, rough: 0.28, metal: 0.14, coat: 0.70 },
    "williams": { primary: "#0052cc", secondary: "#092152", nose: "#f59e0b", accent: "#38bdf8", wings: "#092152", mode: 9, rough: 0.20, metal: 0.24, coat: 0.92 },
    "haas": { primary: "#f2f5f9", secondary: "#171b23", nose: "#f2f5f9", accent: "#e10600", wings: "#171b23", mode: 10, rough: 0.22, metal: 0.10, coat: 0.88 },
    "cadillac": { primary: "#222836", secondary: "#131720", nose: "#d0d7e2", accent: "#eab308", wings: "#222836", mode: 11, rough: 0.22, metal: 0.32, coat: 0.90 },
  };

  function resolveLivery2026(carData) {
    const teamRaw = String((carData && carData.team) || "").toLowerCase();
    const keys = Object.keys(TEAM_LIVERIES_2026);
    for (let i = 0; i < keys.length; i++) {
      if (teamRaw.indexOf(keys[i]) !== -1) return TEAM_LIVERIES_2026[keys[i]];
    }
    const base = new THREE.Color((carData && carData.color) || "#2563eb");
    const sec = "#" + base.clone().multiplyScalar(0.32).getHexString();
    const acc = "#" + base.clone().lerp(new THREE.Color(0xffffff), 0.35).getHexString();
    return { primary: "#" + base.getHexString(), secondary: sec, nose: "#" + base.getHexString(), accent: acc, wings: sec, mode: 0 };
  }

  function raceNumberTexture(number) {
    if (!/^[0-9]{1,2}$/.test(number)) return null;
    const canvas = document.createElement("canvas");
    canvas.width = 256;
    canvas.height = 192;
    const ctx = canvas.getContext("2d");
    ctx.font = "italic bold 146px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    ctx.lineWidth = 10;
    ctx.strokeStyle = "#18202a";
    ctx.fillStyle = "#f5f3ec";
    ctx.strokeText(number, 126, 105);
    ctx.fillText(number, 126, 105);
    const texture = new THREE.CanvasTexture(canvas);
    setSRGBTexture(texture);
    return texture;
  }

  function attachLiveryShader(mat, livery, isWing, numberMap) {
    const uSec = { value: paintColour(livery.secondary) };
    const uNose = { value: paintColour(livery.nose) };
    const uAcc = { value: paintColour(livery.accent) };
    const uMode = { value: livery.mode };
    const uWing = { value: isWing ? 1.0 : 0.0 };
    // Project onto the existing body panels in model space so the ink follows their curvature.
    const numberProjection = numberMap ? `
      vec2 numberUV = ax > 0.7
        ? vec2(-vCarPos.z / 0.28, (1.38 - ax) / 0.42) + 0.5
        : vec2((ax + 1.15) * sign(vCarPos.z) / 0.50, (ay - 0.56) / 0.32) + 0.5;
      if ((ax > 0.7 ? ay > 0.25 : az > 0.16) &&
          all(greaterThanEqual(numberUV, vec2(0.0))) && all(lessThanEqual(numberUV, vec2(1.0)))) {
        vec4 ink = texture2D(uRaceNumber, numberUV);
        baseCol = mix(baseCol, ink.rgb, ink.a);
      }` : "";
    mat.customProgramCacheKey = () => numberMap ? "gp_livery_number_v4" : "gp_livery_plain_v4";
    if (numberMap) mat.addEventListener("dispose", function releaseNumber() {
      mat.removeEventListener("dispose", releaseNumber);
      numberMap.dispose();
    });
    mat.onBeforeCompile = function (shader) {
      shader.uniforms.uLiverySec = uSec;
      shader.uniforms.uLiveryNose = uNose;
      shader.uniforms.uLiveryAcc = uAcc;
      shader.uniforms.uLiveryMode = uMode;
      shader.uniforms.uIsWing = uWing;
      if (numberMap) shader.uniforms.uRaceNumber = { value: numberMap };
      shader.vertexShader = "varying vec3 vCarPos;\n" + shader.vertexShader.replace(
        "#include <begin_vertex>",
        "#include <begin_vertex>\n  vCarPos = position;"
      );
      shader.fragmentShader = (
        "varying vec3 vCarPos;\n" + (numberMap ? "uniform sampler2D uRaceNumber;\n" : "") +
        "uniform vec3 uLiverySec;\nuniform vec3 uLiveryNose;\nuniform vec3 uLiveryAcc;\nuniform float uLiveryMode;\nuniform float uIsWing;\n" +
        shader.fragmentShader.replace(
          "#include <color_fragment>",
          "#include <color_fragment>\n" +
          "  vec3 baseCol = diffuseColor.rgb;\n" +
          "  vec3 rawCarbon = vec3(0.020, 0.023, 0.028);\n" +
          "  float ax = vCarPos.x; float ay = vCarPos.y; float az = abs(vCarPos.z);\n" +
          "  float diag = ax * 0.65 + ay * 1.60;\n" +
          "  float lowerCut = (1.0 - smoothstep(0.18, 0.25, ay)) * smoothstep(0.24, 0.36, az) * (1.0 - smoothstep(0.85, 1.15, ax));\n" +
          "  if (uIsWing > 0.5) {\n" +
          "    float isRearWing = 1.0 - smoothstep(-1.6, -1.2, ax);\n" +
          "    float isFrontWing = smoothstep(1.2, 1.6, ax);\n" +
          "    if (uLiveryMode > 0.5 && uLiveryMode < 1.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryNose, isFrontWing * smoothstep(0.36, 0.66, az));\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, isRearWing * max(smoothstep(0.38, 0.45, az), smoothstep(0.82, 0.89, ay)));\n" +
          "    } else if (uLiveryMode > 1.5 && uLiveryMode < 2.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryNose, isFrontWing * 0.88);\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, isRearWing * smoothstep(0.82, 0.89, ay));\n" +
          "    } else if (uLiveryMode > 2.5 && uLiveryMode < 3.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryNose, isFrontWing * 0.48);\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, max(isFrontWing, isRearWing) * (1.0 - smoothstep(0.008, 0.022, abs(az - 0.52))));\n" +
          "    } else if (uLiveryMode > 3.5 && uLiveryMode < 4.5) {\n" +
          "      baseCol = mix(baseCol, uLiverySec, isFrontWing * 0.88);\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, isRearWing * smoothstep(0.80, 0.88, ay));\n" +
          "    } else if (uLiveryMode > 4.5 && uLiveryMode < 5.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, smoothstep(0.42, 0.50, az));\n" +
          "    } else if (uLiveryMode > 5.5 && uLiveryMode < 6.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, max(smoothstep(0.45, 0.53, az), isRearWing * smoothstep(0.84, 0.90, ay)));\n" +
          "    } else if (uLiveryMode > 6.5 && uLiveryMode < 7.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, smoothstep(0.42, 0.52, az));\n" +
          "    } else if (uLiveryMode > 7.5 && uLiveryMode < 8.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, isRearWing);\n" +
          "    } else if (uLiveryMode > 8.5 && uLiveryMode < 9.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, smoothstep(0.42, 0.50, az));\n" +
          "    } else if (uLiveryMode > 9.5 && uLiveryMode < 10.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, isRearWing * smoothstep(0.80, 0.88, ay));\n" +
          "    } else if (uLiveryMode > 10.5) {\n" +
          "      baseCol = mix(baseCol, uLiveryAcc, smoothstep(0.44, 0.52, az));\n" +
          "    }\n" +
          "  } else if (uLiveryMode > 0.5 && uLiveryMode < 1.5) {\n" + // Red Bull: sunburst yellow nose & airbox collar + diagonal crimson bull charge
          "    float noseCone = smoothstep(1.88, 2.04, ax);\n" +
          "    float airboxSun = smoothstep(0.76, 0.83, ay) * smoothstep(-0.35, -0.10, ax) * (1.0 - smoothstep(0.18, 0.34, ax));\n" +
          "    float bullFin = smoothstep(0.63, 0.72, ay) * smoothstep(0.10, 0.17, az) * smoothstep(-1.90, -1.60, ax) * (1.0 - smoothstep(0.05, 0.25, ax));\n" +
          "    float bullSlash = smoothstep(0.26, 0.36, az) * smoothstep(-0.35, -0.10, diag) * (1.0 - smoothstep(0.72, 0.96, diag)) * smoothstep(0.22, 0.30, ay);\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.85);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, max(bullFin, bullSlash));\n" +
          "    baseCol = mix(baseCol, uLiveryNose, max(noseCone, airboxSun));\n" +
          "  } else if (uLiveryMode > 1.5 && uLiveryMode < 2.5) {\n" + // Racing Bulls: pearl white + diagonal navy rear + crimson crest
          "    float navyTail = 1.0 - smoothstep(-0.65, -0.35, diag);\n" +
          "    float redCrest = smoothstep(0.60, 0.68, ay) * smoothstep(-1.60, -1.25, ax) * (1.0 - smoothstep(0.12, 0.30, ax));\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.8);\n" +
          "    baseCol = mix(baseCol, uLiverySec, navyTail);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, redCrest);\n" +
          "  } else if (uLiveryMode > 2.5 && uLiveryMode < 3.5) {\n" + // Mercedes: brushed silver diagonal nose + obsidian + Petronas teal ribbon
          "    float silverFront = smoothstep(0.72, 1.05, diag) * smoothstep(0.20, 0.28, ay);\n" +
          "    float tealRibbon = (1.0 - smoothstep(0.009, 0.021, abs(ay - (0.39 + ax * 0.075)))) * smoothstep(0.25, 0.36, az) * smoothstep(-1.65, -1.30, ax) * (1.0 - smoothstep(0.85, 1.05, ax)) * smoothstep(0.25, 0.33, ay);\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.9);\n" +
          "    baseCol = mix(baseCol, uLiveryNose, silverFront);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, tealRibbon);\n" +
          "  } else if (uLiveryMode > 3.5 && uLiveryMode < 4.5) {\n" + // Ferrari: scarlet nose, white engine cover and dark flank trim
          "    float whiteFin = smoothstep(0.56, 0.64, ay) * smoothstep(-1.75, -1.45, ax) * (1.0 - smoothstep(0.10, 0.28, ax));\n" +
          "    float flankTrim = smoothstep(0.25, 0.30, az) * (1.0 - smoothstep(0.32, 0.37, az)) * smoothstep(-1.45, -1.15, ax) * (1.0 - smoothstep(1.25, 1.48, ax)) * smoothstep(0.28, 0.36, ay);\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.88);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, whiteFin);\n" +
          "    baseCol = mix(baseCol, uLiverySec, flankTrim * 0.70);\n" +
          "  } else if (uLiveryMode > 4.5 && uLiveryMode < 5.5) {\n" + // McLaren: Vivid papaya + diagonal exposed carbon sidepod slash
          "    float carbonSlash = (1.0 - smoothstep(0.35, 0.72, diag)) * smoothstep(0.20, 0.32, az);\n" +
          "    baseCol = mix(baseCol, uLiverySec, max(carbonSlash, lowerCut));\n" +
          "  } else if (uLiveryMode > 5.5 && uLiveryMode < 6.5) {\n" + // Aston Martin: Metallic BRG + razor lime outer lip & nose trim
          "    float limeEdge = max(smoothstep(0.50, 0.58, az) * (1.0 - smoothstep(0.55, 0.78, ax)), smoothstep(1.62, 1.82, ax) * (1.0 - smoothstep(0.20, 0.28, ay)));\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.85);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, limeEdge);\n" +
          "  } else if (uLiveryMode > 6.5 && uLiveryMode < 7.5) {\n" + // Alpine: Electric blue + diagonal BWT pink nose & sidepod wave
          "    float pinkNose = smoothstep(1.25, 1.50, ax);\n" +
          "    float pinkWave = smoothstep(0.30, 0.38, az) * smoothstep(-0.35, 0.0, diag) * (1.0 - smoothstep(0.75, 1.0, diag)) * smoothstep(0.22, 0.30, ay);\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.85);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, max(pinkNose, pinkWave));\n" +
          "  } else if (uLiveryMode > 7.5 && uLiveryMode < 8.5) {\n" + // Audi: Titanium silver front + diagonal carbon mid + lava red tail
          "    float darkMid = (1.0 - smoothstep(0.10, 0.45, diag)) * smoothstep(-0.85, -0.55, diag);\n" +
          "    float redTail = 1.0 - smoothstep(-0.85, -0.52, diag);\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.85);\n" +
          "    baseCol = mix(baseCol, uLiverySec, darkMid);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, redTail);\n" +
          "  } else if (uLiveryMode > 8.5 && uLiveryMode < 9.5) {\n" + // Williams: Royal blue + sky-blue ribbon + copper-gold airbox
          "    float skyStripe = smoothstep(0.28, 0.35, az) * (1.0 - smoothstep(0.46, 0.52, az)) * smoothstep(-1.45, -1.05, ax) * (1.0 - smoothstep(0.72, 0.92, ax)) * smoothstep(0.25, 0.34, ay);\n" +
          "    float copperAirbox = smoothstep(0.76, 0.84, ay) * smoothstep(-0.38, -0.15, ax) * (1.0 - smoothstep(0.16, 0.32, ax));\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.85);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, skyStripe);\n" +
          "    baseCol = mix(baseCol, uLiveryNose, copperAirbox);\n" +
          "  } else if (uLiveryMode > 9.5 && uLiveryMode < 10.5) {\n" + // Haas: Crisp white + black sidepod flanks + crimson spine
          "    float blk = smoothstep(0.28, 0.36, az) * (1.0 - smoothstep(0.45, 0.55, ay));\n" +
          "    float hred = smoothstep(0.60, 0.68, ay) * smoothstep(-1.60, -1.25, ax) * (1.0 - smoothstep(0.15, 0.32, ax));\n" +
          "    baseCol = mix(baseCol, uLiverySec, max(blk, lowerCut));\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, hred);\n" +
          "  } else if (uLiveryMode > 10.5) {\n" + // Cadillac: Satin gunmetal + brushed silver nose + championship gold diagonal trim
          "    float snose = smoothstep(0.90, 1.18, ax);\n" +
          "    float gold = smoothstep(0.35, 0.42, az) * (1.0 - smoothstep(0.48, 0.55, az)) * smoothstep(-1.35, -0.95, ax) * (1.0 - smoothstep(0.62, 0.82, ax)) * smoothstep(0.26, 0.35, ay);\n" +
          "    baseCol = mix(baseCol, rawCarbon, lowerCut * 0.85);\n" +
          "    baseCol = mix(baseCol, uLiveryNose, snose);\n" +
          "    baseCol = mix(baseCol, uLiveryAcc, gold);\n" +
          "  }\n" +
          numberProjection + "\n  diffuseColor.rgb = baseCol;"
        )
      );
    };
  }

  function attachAeroVisuals(carObj, parentGroup) {
    const smMat = new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    const smStreakGroup = new THREE.Group();
    smStreakGroup.visible = false;
    const streakGeo = new THREE.PlaneGeometry(0.95, 0.042);
    [-0.48, 0.48].forEach(function (sz) {
      const sMesh = new THREE.Mesh(streakGeo, smMat);
      sMesh.position.set(-3.06, 0.89, sz);
      smStreakGroup.add(sMesh);
    });
    parentGroup.add(smStreakGroup);

    const otMat = new THREE.MeshBasicMaterial({
      color: 0xa855f7,
      transparent: true,
      opacity: 0,
      depthWrite: false,
    });
    const otBoostGroup = new THREE.Group();
    otBoostGroup.visible = false;
    const otHalo = new THREE.Mesh(new THREE.SphereGeometry(0.24, 14, 10), otMat);
    otHalo.scale.set(1.8, 0.65, 1.35);
    otHalo.position.set(-2.72, 0.36, 0);
    otBoostGroup.add(otHalo);
    [-0.22, 0.22].forEach(function (oz) {
      const jet = new THREE.Mesh(new THREE.BoxGeometry(0.55, 0.032, 0.032), otMat);
      jet.position.set(-2.86, 0.40, oz);
      otBoostGroup.add(jet);
    });
    parentGroup.add(otBoostGroup);

    carObj.smMat = smMat;
    carObj.smStreakGroup = smStreakGroup;
    carObj.otMat = otMat;
    carObj.otBoostGroup = otBoostGroup;
    carObj.smBlend = carObj.smBlend || 0;
    carObj.otBlend = carObj.otBlend || 0;
  }

  function applyGLBCarToRig(carObj, templateScene, carData, isRef, sharedTextures, sharedGeometries) {
    if (!carObj || !templateScene) return;
    while (carObj.bodyGroup.children.length) {
      const child = carObj.bodyGroup.children[0];
      carObj.bodyGroup.remove(child);
      disposeTree(child, sharedTextures, sharedGeometries);
    }

    const mats = carObj.materials;
    mats.tyreStripeMat = sidewallInk(carData);
    const livery = resolveLivery2026(carData);
    mats.paintMat.color.copy(paintColour(livery.primary));
    mats.paintMat.roughness = livery.rough != null ? livery.rough : 0.24;
    mats.paintMat.metalness = livery.metal != null ? livery.metal : 0.16;
    if ("clearcoat" in mats.paintMat) mats.paintMat.clearcoat = livery.coat != null ? livery.coat : 0.85;
    mats.darkPaintMat.color.copy(paintColour(livery.wings));
    attachLiveryShader(mats.paintMat, livery, false, raceNumberTexture(carData.racing_number));
    mats.paintMat.needsUpdate = true;
    attachLiveryShader(mats.darkPaintMat, livery, true);
    mats.darkPaintMat.needsUpdate = true;

    const glb = templateScene.clone(true);
    const ghostMats = [
      mats.paintMat,
      mats.darkPaintMat,
      mats.trimWhiteMat,
      mats.carbonMat,
      mats.tyreStripeMat,
      mats.visorMat,
      mats.tCamMat,
      mats.tailLightMat,
    ];
    const wheelNodes = {};

    glb.traverse(function (obj) {
      if (!obj.isMesh) return;
      if (sharedGeometries) sharedGeometries.add(obj.geometry);
      obj.castShadow = true;
      obj.receiveShadow = true;
      const n = obj.name || "";
      if (n === "Body_EngineSidepods" || n === "Body_Monocoque" || n === "Body_Nose") {
        obj.material = mats.paintMat;
      } else if (n === "Aero_WingsTrim") {
        obj.material = mats.darkPaintMat;
      } else if (n === "Carbon_Floor" || n === "Carbon_SuspHalo" || n === "Carbon_FrontVanes") {
        obj.material = mats.carbonMat;
      } else if (n === "Wheel_FL" || n === "Wheel_FR" || n === "Wheel_RL" || n === "Wheel_RR") {
        wheelNodes[n] = obj;
      } else if (obj.material) {
        const cloned = obj.material.clone();
        if (cloned.map && sharedTextures) {
          setSRGBTexture(cloned.map);
          sharedTextures.add(cloned.map);
        }
        obj.material = cloned;
        ghostMats.push(cloned);
      }
    });

    const steerPivots = [];
    const spinWheels = [];
    const wheelRadii = [];
    const frontTyreGeo = buildTyreGeometry(0.359, 0.178);
    const rearTyreGeo = buildTyreGeometry(0.360, 0.222);
    const frontBrowGeo = buildWheelBrowGeometry(0.359);
    const glbRubberMat = new THREE.MeshStandardMaterial({
      color: paintColour("#24262a"),
      roughness: 0.88,
      metalness: 0.02,
      envMapIntensity: 0.16,
    });
    const alloyMat = new THREE.MeshStandardMaterial({
      color: 0x454d5c,
      roughness: 0.26,
      metalness: 0.86,
      envMapIntensity: 1.05,
    });
    const barrelMat = new THREE.MeshStandardMaterial({
      color: 0x151922,
      roughness: 0.46,
      metalness: 0.55,
      envMapIntensity: 0.45,
    });
    ghostMats.push(glbRubberMat, alloyMat, barrelMat);

    ["Wheel_FL", "Wheel_FR", "Wheel_RL", "Wheel_RR"].forEach(function (wName) {
      const wMesh = wheelNodes[wName];
      if (!wMesh) return;
      const isFront = wName === "Wheel_FL" || wName === "Wheel_FR";
      const isLeft = wName === "Wheel_FL" || wName === "Wheel_RL";
      const wRadius = isFront ? 0.359 : 0.360;
      const hw = isFront ? 0.178 : 0.222;
      const pos = wMesh.position.clone();
      pos.y = wRadius; // Anchor bottom of tyre cleanly to y = 0.000m road plane
      if (wMesh.parent) wMesh.parent.remove(wMesh);

      const carrier = new THREE.Group();
      carrier.position.copy(pos);
      const spin = new THREE.Group();

      // Replace low-poly, brake-duct-contaminated GLB wheel mesh with true 64-segment circular Pirelli tyre
      const tyreMesh = new THREE.Mesh(isFront ? frontTyreGeo : rearTyreGeo, glbRubberMat);
      tyreMesh.castShadow = true;
      tyreMesh.receiveShadow = true;
      // A smooth slick is rotationally symmetric. Keep its tessellation fixed in axle space.
      carrier.add(tyreMesh);

      const outerSide = isLeft ? -1 : 1;
      const faceZ = outerSide * (hw * 0.83);

      addSidewalls(spin, wRadius, hw, mats.tyreStripeMat);

      // Recessed dark wheel barrel + forged 5-spoke alloy rim + machined outer rim lip + center-lock nut
      const barrel = new THREE.Mesh(new THREE.CylinderGeometry(wRadius * 0.54, wRadius * 0.54, hw * 1.56, 36), barrelMat);
      barrel.rotation.x = Math.PI * 0.5;
      spin.add(barrel);

      const hubLip = new THREE.Mesh(new THREE.TorusGeometry(wRadius * 0.545, 0.013, 10, 40), alloyMat);
      hubLip.position.set(0, 0, faceZ);
      spin.add(hubLip);

      const hubCore = new THREE.Mesh(new THREE.CylinderGeometry(0.068, 0.074, 0.028, 20), alloyMat);
      hubCore.rotation.x = Math.PI * 0.5;
      hubCore.position.set(0, 0, faceZ);
      spin.add(hubCore);

      for (let sk = 0; sk < 5; sk++) {
        const a = (sk / 5) * Math.PI * 2;
        [-0.17, 0.17].forEach(function (fork) {
          const spoke = new THREE.Mesh(new THREE.BoxGeometry(0.145, 0.015, 0.014), alloyMat);
          spoke.position.set(Math.cos(a + fork * 0.45) * 0.122, Math.sin(a + fork * 0.45) * 0.122, faceZ);
          spoke.rotation.z = a + fork;
          spin.add(spoke);
        });
      }

      const lockMat = new THREE.MeshStandardMaterial({
        color: isLeft ? 0xe10600 : 0x2563eb,
        roughness: 0.30,
        metalness: 0.72,
      });
      ghostMats.push(lockMat);
      const centerLock = new THREE.Mesh(new THREE.CylinderGeometry(0.034, 0.040, 0.026, 16), lockMat);
      centerLock.rotation.x = Math.PI * 0.5;
      centerLock.position.set(0, 0, faceZ + outerSide * 0.010);
      spin.add(centerLock);

      // Stationary (non-spinning) carbon brake drum inside inner wheel opening
      const drum = new THREE.Mesh(new THREE.CylinderGeometry(0.210, 0.216, hw * 0.95, 32), mats.carbonMat);
      drum.rotation.x = Math.PI * 0.5;
      drum.position.set(0, 0, -outerSide * (hw * 0.42));
      carrier.add(drum);

      if (isFront) {
        // Steering-linked concentric 2026 over-wheel wake deflector (never clips or wobbles!)
        const brow = new THREE.Mesh(frontBrowGeo, mats.carbonMat);
        brow.position.set(0, 0, -outerSide * (hw * 0.68));
        brow.castShadow = true;
        carrier.add(brow);
        steerPivots.push(carrier);
      }
      carrier.add(spin);
      glb.add(carrier);
      spinWheels.push(spin);
      wheelRadii.push(wRadius);
    });

    // Driver helmet (accented per driver), glossy visor, FOM T-cam pod & rear LED rain/ERS brake light
    const helmetMat = mats.trimWhiteMat.clone();
    helmetMat.color.set(isRef ? 0xe6eaf0 : livery.accent);
    ghostMats.push(helmetMat);
    const helmet = new THREE.Mesh(new THREE.SphereGeometry(0.155, 18, 14), helmetMat);
    helmet.scale.set(1.10, 0.96, 0.92);
    helmet.position.set(-0.02, 0.67, 0);
    helmet.castShadow = true;
    glb.add(helmet);

    const visor = new THREE.Mesh(
      new THREE.SphereGeometry(0.158, 28, 8, Math.PI - 1.18, 2.36, Math.PI * 0.36, Math.PI * 0.19),
      mats.visorMat
    );
    visor.scale.copy(helmet.scale);
    visor.position.copy(helmet.position);
    glb.add(visor);

    const tCamBadge = new THREE.Mesh(new THREE.BoxGeometry(0.13, 0.042, 0.32), mats.tCamMat);
    tCamBadge.position.set(0.03, 1.132, 0);
    glb.add(tCamBadge);
    carObj.tCamBadge = tCamBadge;

    const tailLight = new THREE.Mesh(new THREE.BoxGeometry(0.028, 0.09, 0.044), mats.tailLightMat);
    tailLight.position.set(-2.66, 0.31, 0);
    glb.add(tailLight);

    // Sculpted 2026 mechanical details: wing mirrors, titanium exhaust, rear-wing actuator & diffuser strakes
    const metalMat = new THREE.MeshStandardMaterial({ color: 0x6b7280, roughness: 0.25, metalness: 0.88 });
    ghostMats.push(metalMat);
    [-0.45, 0.45].forEach(function (mz) {
      const mPod = new THREE.Mesh(new THREE.SphereGeometry(1, 20, 12), mats.darkPaintMat);
      mPod.scale.set(0.075, 0.032, 0.058);
      mPod.position.set(0.50, 0.67, mz);
      mPod.castShadow = true;
      glb.add(mPod);
      const glass = new THREE.Mesh(new THREE.SphereGeometry(1, 16, 10), metalMat);
      glass.scale.set(0.008, 0.023, 0.043);
      glass.position.set(0.442, 0.67, mz);
      glb.add(glass);
      const mStem = new THREE.Mesh(new THREE.CylinderGeometry(0.010, 0.013, 0.12, 10), mats.carbonMat);
      mStem.rotation.x = Math.sign(mz) * 0.75;
      mStem.position.set(0.49, 0.62, mz - Math.sign(mz) * 0.045);
      glb.add(mStem);
    });
    const exhaustWall = [[0.043, -0.11], [0.047, -0.10], [0.047, 0.10],
                         [0.044, 0.11], [0.037, 0.108], [0.036, -0.11]];
    const exhaustPipe = new THREE.Mesh(new THREE.LatheGeometry(
      exhaustWall.map(([r, y]) => new THREE.Vector2(r, y)), 32), metalMat);
    exhaustPipe.rotation.z = Math.PI * 0.5;
    exhaustPipe.position.set(-2.52, 0.44, 0);
    glb.add(exhaustPipe);
    const rwActuator = new THREE.Mesh(new THREE.BoxGeometry(0.20, 0.065, 0.055), mats.carbonMat);
    rwActuator.position.set(-2.34, 0.90, 0);
    glb.add(rwActuator);
    [-0.28, -0.14, 0.14, 0.28].forEach(function (dz) {
      const strake = new THREE.Mesh(new THREE.BoxGeometry(0.32, 0.12, 0.014), mats.carbonMat);
      strake.position.set(-2.48, 0.13, dz);
      glb.add(strake);
    });

    const glbSmFlapPivot = new THREE.Group();
    glbSmFlapPivot.position.set(-2.34, 0.94, 0);
    const glbSmFlap = new THREE.Mesh(buildAirfoilGeometry(0.20, 0.026, 0.88, -0.02), mats.darkPaintMat);
    glbSmFlap.position.set(-0.12, 0.015, 0);
    glbSmFlap.rotation.z = -0.32;
    glbSmFlap.castShadow = true;
    glbSmFlapPivot.add(glbSmFlap);
    glb.add(glbSmFlapPivot);

    const glbFrontFlapPivot = new THREE.Group();
    glbFrontFlapPivot.position.set(2.38, 0.23, 0);
    const glbFrontFlap = new THREE.Mesh(buildAirfoilGeometry(0.18, 0.022, 1.56, -0.02), mats.darkPaintMat);
    glbFrontFlap.position.set(-0.08, 0.015, 0);
    glbFrontFlap.rotation.z = -0.26;
    glbFrontFlap.castShadow = true;
    glbFrontFlapPivot.add(glbFrontFlap);
    glb.add(glbFrontFlapPivot);

    attachAeroVisuals(carObj, glb);

    carObj.bodyGroup.add(glb);
    carObj.drsPivot = glbSmFlapPivot;
    carObj.frontFlapPivot = glbFrontFlapPivot;
    carObj.steerPivots = steerPivots;
    carObj.spinWheels = spinWheels;
    carObj.wheelRadii = wheelRadii;
    carObj.ghostMats = ghostMats;
  }

  function buildTrailRibbon(colorHex, segments) {
    const count = segments + 1;
    const positions = new Float32Array(count * 2 * 3);
    const colors = new Float32Array(count * 2 * 3);
    const indices = [];
    const baseC = new THREE.Color(colorHex || "#38bdf8");
    // Restrained, desaturated tint so trails guide attention without neon bloom
    const trailC = baseC.clone().lerp(new THREE.Color(0xcbd5e1), 0.30);

    for (let i = 0; i < count; i++) {
      const fade = 1 - i / Math.max(1, segments);
      for (let side = 0; side < 2; side++) {
        const off = (i * 2 + side) * 3;
        colors[off] = trailC.r * fade;
        colors[off + 1] = trailC.g * fade;
        colors[off + 2] = trailC.b * fade;
      }
      if (i < segments) {
        const a = i * 2;
        const b = a + 1;
        const c = (i + 1) * 2;
        const d = c + 1;
        indices.push(a, b, c);
        indices.push(b, d, c);
      }
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    geo.setIndex(indices);
    const mat = new THREE.MeshBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.26,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.frustumCulled = false;
    mesh.renderOrder = 2;
    return { mesh: mesh, geo: geo, positions: positions, segments: segments };
  }

  function createChase3D(canvas, stats) {
    if (typeof THREE === "undefined" || !canvas) return null;

    let renderer = null;
    try {
      renderer = new THREE.WebGLRenderer({
        canvas: canvas,
        antialias: true,
        powerPreference: "high-performance",
      });
    } catch (_err) {
      return null;
    }

    if (stats) {
      stats.webglInitCount += 1;
      try {
        const gl = renderer.getContext();
        const dbg = gl.getExtension("WEBGL_debug_renderer_info");
        stats.renderer = dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
      } catch (_e) {
        stats.renderer = "WebGL";
      }
    }

    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
    if ("outputEncoding" in renderer && THREE.sRGBEncoding) {
      renderer.outputEncoding = THREE.sRGBEncoding;
    } else if (THREE.SRGBColorSpace) {
      renderer.outputColorSpace = THREE.SRGBColorSpace;
    }
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 0.88;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;

    const scene = new THREE.Scene();
    scene.fog = new THREE.Fog(0xd8e2ec, 155, 480);

    const envRT = buildDaylightEnvironment(renderer);
    scene.environment = envRT.texture;

    const skyDome = buildSkyDome();
    scene.add(skyDome);

    // Fixed neutral daylight rig (soft sky/ground fill + angled directional sun casting clear soft shadows)
    const hemi = new THREE.HemisphereLight(0xd4e6fa, 0x3b4046, 0.42);
    scene.add(hemi);

    const sun = new THREE.DirectionalLight(0xfff5e4, 1.48);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.camera.left = -26;
    sun.shadow.camera.right = 26;
    sun.shadow.camera.top = 26;
    sun.shadow.camera.bottom = -26;
    sun.shadow.camera.near = 2;
    sun.shadow.camera.far = 115;
    sun.shadow.bias = -0.00035;
    sun.shadow.normalBias = 0.025;
    sun.shadow.radius = 2.0;
    scene.add(sun);
    scene.add(sun.target);

    const camera = new THREE.PerspectiveCamera(42, 16 / 9, 0.35, 2200);

    const maxAniso = renderer.capabilities.getMaxAnisotropy();
    const asphalt = buildAsphaltTextures(maxAniso);
    const kerbTex = buildKerbTexture(maxAniso);
    const vergeTex = buildVergeTexture(maxAniso);
    const grooveTex = buildGrooveTexture(maxAniso);
    const contactTex = buildContactShadowTexture();
    const sprayTex = buildSprayTexture();
    const sharedTextures = new Set([asphalt.colorTex, asphalt.bumpTex, kerbTex, vergeTex, grooveTex, contactTex, sprayTex, envRT.texture]);
    const sharedGeometries = new Set();
    let glbTemplate = null;
    let glbLoading = false;
    let lastState = null;

    function ensureGLBLoaded() {
      if (glbTemplate || glbLoading || destroyed || !THREE.GLTFLoader) return;
      glbLoading = true;
      new THREE.GLTFLoader().load("./f1_car.glb?v=motion13", function (gltf) {
        glbLoading = false;
        if (destroyed || !gltf || !gltf.scene) return;
        stripOuterFrontVanes(gltf.scene);
        glbTemplate = gltf.scene;
        if (carRef) applyGLBCarToRig(carRef, glbTemplate, duelRef ? duelRef.ref : null, true, sharedTextures, sharedGeometries);
        if (carOther) applyGLBCarToRig(carOther, glbTemplate, duelRef ? duelRef.other : null, false, sharedTextures, sharedGeometries);
        if (stats) stats.carModel = "glb";
        if (lastState && !lastState.playing) {
          renderFrame(lastState);
        }
      }, undefined, function () {
        glbLoading = false;
      });
    }

    let duelGroup = null;
    let carRef = null;
    let carOther = null;
    let trailRef = null;
    let trailOther = null;
    let rainSystem = null;
    let cornerGroup = null;
    let duelRef = null;
    let dataSignature = "";
    let destroyed = false;

    let sharedMotion = null;
    let motionPath = null;
    let cameraRig = null;
    let cameraProfile = "overview";
    let tcamTarget = "ref";
    let roadSurface = null;
    let refTrajectory = null;
    let otherTrajectory = null;
    const _tmpProj = new THREE.Vector3();
    const _tcamEye = new THREE.Vector3();
    const _tcamLook = new THREE.Vector3();
    const _tcamUp = new THREE.Vector3();
    const groundMatrix = new THREE.Matrix4();
    const groundForward = new THREE.Vector3(), groundUp = new THREE.Vector3(), groundSide = new THREE.Vector3();
    function placeCar(rig, pose, station) {
      const placed = pose.ground || GridPulseMotion.placeOnRoad(roadSurface, pose, station);
      groundForward.fromArray(placed.forward); groundUp.fromArray(placed.up); groundSide.fromArray(placed.side);
      rig.quaternion.setFromRotationMatrix(groundMatrix.makeBasis(groundForward, groundUp, groundSide));
      rig.position.set(placed.x, placed.y, placed.z);
      pose.x = placed.x; pose.y = placed.y; pose.z = placed.z;
      if (placed.clamped && stats) stats.surfaceCorrections = (stats.surfaceCorrections || 0) + 1;
    }

    function pathStateAtS(s) {
      return motionPath.sample(s);
    }

    function updateTrail(trail, sNow, trajectory, now, speed) {
      const pos = trail.positions;
      const segs = trail.segments;
      const step = 1.15;
      const w = 0.085;
      for (let i = 0; i <= segs; i++) {
        const metresBehind = 2.65 + i * step;
        const st = trajectory.sample(now - metresBehind / Math.max(5, speed / 3.6));
        const ground = roadSurface.sample(st.x, st.z, st.fraction * duelRef.lap_m);
        st.y = ground ? ground.height : pathStateAtS(sNow - metresBehind).y;
        const off = i * 6;
        pos[off] = st.x - st.nx * w;
        pos[off + 1] = st.y + 0.015;
        pos[off + 2] = st.z - st.nz * w;
        pos[off + 3] = st.x + st.nx * w;
        pos[off + 4] = st.y + 0.015;
        pos[off + 5] = st.z + st.nz * w;
      }
      trail.geo.attributes.position.needsUpdate = true;
    }

    function clearDuelScene() {
      if (duelGroup) {
        scene.remove(duelGroup);
        disposeTree(duelGroup, sharedTextures, sharedGeometries);
        duelGroup = null;
      }
      carRef = null;
      carOther = null;
      trailRef = null;
      trailOther = null;
      rainSystem = null;
      cornerGroup = null;
      cameraRig = null;
    }

    function setCameraProfile(profile) {
      const next = profile === "close" ? "close" : profile === "drone" ? "drone" : profile === "tcam" ? "tcam" : "overview";
      if (next === cameraProfile) return;
      cameraProfile = next;
      camera.fov = cameraProfile === "close" ? 36 : cameraProfile === "drone" ? 48 : cameraProfile === "tcam" ? 46 : 42;
      camera.near = cameraProfile === "tcam" ? 0.22 : 0.35;
      camera.updateProjectionMatrix();
      if (motionPath && cameraProfile !== "tcam") cameraRig = GridPulseMotion.createCameraRig(motionPath, cameraProfile);
    }

    function setTcamTarget(target) {
      tcamTarget = target === "other" ? "other" : "ref";
    }

    function setData(D, motion) {
      if (destroyed || !D) return;
      const isWet = !!D.wet;
      const sig = [D.motion_version, D.title, D.session, isWet ? 1 : 0, D.lap_m, D.ref.code, D.other.code, D.ref.duration, D.other.duration].join("|");
      if (sig === dataSignature && duelGroup) {
        duelRef = D;
        return;
      }
      dataSignature = sig;
      duelRef = D;
      clearDuelScene();
      scene.fog.color.setHex(isWet ? 0x8695a6 : 0xd8e2ec);
      scene.fog.near = isWet ? 95 : 155;
      scene.fog.far = isWet ? 360 : 480;
      hemi.color.setHex(isWet ? 0xa9bfd4 : 0xd4e6fa);
      hemi.intensity = isWet ? 0.50 : 0.42;
      sun.color.setHex(isWet ? 0xd8e3f0 : 0xfff5e4);
      sun.intensity = isWet ? 1.05 : 1.48;

      sharedMotion = motion || GridPulseMotion.createDuelMotion(D);
      motionPath = sharedMotion.path;
      cameraRig = GridPulseMotion.createCameraRig(motionPath, cameraProfile);
      refTrajectory = sharedMotion.trajectories[0];
      otherTrajectory = sharedMotion.trajectories[1];
      roadSurface = sharedMotion.road;
      duelGroup = new THREE.Group();
      scene.add(duelGroup);

      const trackMesh = buildTrackMeshData({
        asphaltColor: asphalt.colorTex,
        asphaltBump: asphalt.bumpTex,
        kerbTex: kerbTex,
        vergeTex: vergeTex,
        grooveTex: grooveTex,
      }, roadSurface, isWet);
      duelGroup.add(trackMesh);

      // Trackside corner marker poles (toggled cleanly by Overlays control)
      cornerGroup = new THREE.Group();
      duelGroup.add(cornerGroup);
      const poleGeo = new THREE.CylinderGeometry(0.04, 0.04, 2.2, 6);
      const poleMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.5, metalness: 0.4 });
      function isRoadClear(x, z, s) {
        return !roadSurface.sample(x, z, s) &&
          !roadSurface.sample(x + 1.2, z, s) && !roadSurface.sample(x - 1.2, z, s) &&
          !roadSurface.sample(x, z + 1.2, s) && !roadSurface.sample(x, z - 1.2, s);
      }
      (D.corners || []).forEach(function (c) {
        const st = pathStateAtS(c.d || 0);
        const outside = roadSurface.frameAt(c.d || 0).right + 1.45;
        const px = st.x + st.nx * outside;
        const pz = st.z + st.nz * outside;
        if (isRoadClear(px, pz, c.d || 0)) {
          const pole = new THREE.Mesh(poleGeo, poleMat);
          pole.position.set(px, st.y + 1.08, pz);
          pole.castShadow = true;
          cornerGroup.add(pole);

          const label = buildSpritePill(c.label || "", "rgba(18, 24, 34, 0.88)", "rgba(255,255,255,0.28)", "#f8fafc");
          label.scale.set(1.85, 0.65, 1);
          label.position.set(px, st.y + 2.35, pz);
          cornerGroup.add(label);
        }

        // 150 / 100 / 50m corner approach braking boards (skip if encroaching on any adjacent road leg)
        const cd = c.d || 0;
        [150, 100, 50].forEach(function (distBefore) {
          if (cd - distBefore < 45) return;
          const bst = pathStateAtS(cd - distBefore);
          const bOut = roadSurface.frameAt(cd - distBefore).right + 1.85;
          const bx = bst.x + bst.nx * bOut;
          const bz = bst.z + bst.nz * bOut;
          if (!isRoadClear(bx, bz, cd - distBefore)) return;
          const bSprite = buildSpritePill(String(distBefore), "rgba(241, 245, 249, 0.92)", "rgba(15, 23, 42, 0.7)", "#0f172a");
          bSprite.scale.set(1.05, 0.42, 1);
          bSprite.position.set(bx, bst.y + 1.05, bz);
          cornerGroup.add(bSprite);
        });
      });

      carRef = buildCarRig(D.ref, true, contactTex);
      carOther = buildCarRig(D.other, false, contactTex);
      carRef.wetSpray = buildWetSprayPlume(sprayTex);
      carOther.wetSpray = buildWetSprayPlume(sprayTex);
      carRef.rig.add(carRef.wetSpray.points);
      carOther.rig.add(carOther.wetSpray.points);
      if (glbTemplate) {
        applyGLBCarToRig(carRef, glbTemplate, D.ref, true, sharedTextures, sharedGeometries);
        applyGLBCarToRig(carOther, glbTemplate, D.other, false, sharedTextures, sharedGeometries);
        if (stats) stats.carModel = "glb";
      } else {
        ensureGLBLoaded();
      }
      duelGroup.add(carOther.rig);
      duelGroup.add(carRef.rig);

      if (isWet) {
        rainSystem = buildRainField();
        duelGroup.add(rainSystem.lines);
      }

      trailRef = buildTrailRibbon(D.ref.color, 12);
      trailOther = buildTrailRibbon(D.other.color, 12);
      duelGroup.add(trailOther.mesh);
      duelGroup.add(trailRef.mesh);
    }

    function resize(cssW, cssH) {
      if (destroyed) return;
      const w = Math.max(320, Math.round(cssW));
      const h = Math.max(200, Math.round(cssH));
      renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    }

    function setGhostOpacity(rigObj, alpha) {
      const isGhost = alpha < 0.99;
      // Keep depthWrite=true even when semi-transparent so the car's outer skin always
      // occludes its own internal chassis/tyre shells (eliminating inside-out X-ray artifacts).
      rigObj.rig.renderOrder = isGhost ? 4 : 1;
      for (let i = 0; i < rigObj.ghostMats.length; i++) {
        const m = rigObj.ghostMats[i];
        if (!m) continue;
        m.transparent = isGhost;
        m.opacity = alpha;
        m.depthWrite = true;
      }
      rigObj.contactMat.opacity = isGhost ? 0.42 : 0.82;
    }

    function projectToScreen(wx, wy, wz, cssW, cssH) {
      _tmpProj.set(wx, wy, wz).project(camera);
      if (_tmpProj.z < -1 || _tmpProj.z > 1) return null;
      return [(_tmpProj.x * 0.5 + 0.5) * cssW, (-_tmpProj.y * 0.5 + 0.5) * cssH];
    }

    function renderFrame(state) {
      if (destroyed || !duelRef || !carRef || !carOther) return null;
      lastState = state;
      const dt = state.dt || 0.016;
      const time = state.time;
      const pRef = sharedMotion.pose(true, time);
      const pOther = sharedMotion.pose(false, time);
      const cameraDistance = pRef.fraction * duelRef.lap_m;
      const otherDistance = pOther.fraction * duelRef.lap_m;
      // Query the actual asphalt triangles at all four tyre contacts.
      placeCar(carRef.rig, pRef, cameraDistance);
      placeCar(carOther.rig, pOther, otherDistance);

      // Update Ref car kinematics strictly from measured travelled distance `rs` & track pitch

      const rSteer = refTrajectory.steeringAt(pRef.distance);
      for (let i = 0; i < carRef.steerPivots.length; i++) carRef.steerPivots[i].rotation.y = rSteer;
      for (let i = 0; i < carRef.spinWheels.length; i++) {
        carRef.spinWheels[i].rotation.z = -(pRef.distance / carRef.wheelRadii[i]);
      }
      function updateAeroState(carObj, mode, brkOn) {
        const smTarget = mode && mode.sm ? 1 : 0;
        const otTarget = mode && mode.ot ? 1 : 0;
        const rate = state.snapped ? 1 : 1 - Math.exp(-dt * 8.5);
        carObj.smBlend += (smTarget - carObj.smBlend) * rate;
        carObj.otBlend += (otTarget - carObj.otBlend) * rate;
        carObj.drsPivot.rotation.z = -0.36 * carObj.smBlend;
        if (carObj.frontFlapPivot) carObj.frontFlapPivot.rotation.z = 0.24 * carObj.smBlend;
        if (carObj.smStreakGroup) {
          carObj.smStreakGroup.visible = carObj.smBlend > 0.02;
          carObj.smMat.opacity = 0.68 * carObj.smBlend;
        }
        if (carObj.otBoostGroup) {
          carObj.otBoostGroup.visible = carObj.otBlend > 0.02;
          carObj.otMat.opacity = carObj.otBlend > 0.02 ? (0.55 + 0.30 * Math.sin(time * 16)) * carObj.otBlend : 0;
        }
        if (brkOn) {
          carObj.tailLightMat.emissive.setHex(0xff1e00);
          carObj.tailLightMat.emissiveIntensity = 1.5;
        } else if (carObj.otBlend > 0.15) {
          carObj.tailLightMat.emissive.setHex(0xa855f7);
          carObj.tailLightMat.emissiveIntensity = 1.7 * carObj.otBlend;
        } else if (duelRef && duelRef.wet) {
          // FIA 4 Hz pulsing red wet-weather rear rain light
          carObj.tailLightMat.emissive.setHex(0xff1e00);
          carObj.tailLightMat.emissiveIntensity = Math.sin(time * Math.PI * 8) > -0.15 ? 1.45 : 0.18;
        } else {
          carObj.tailLightMat.emissiveIntensity = 0.0;
        }
      }

      const rBrk = state.rBrake >= 50;
      carRef.bodyGroup.rotation.z = 0;
      updateAeroState(carRef, state.rMode, rBrk);

      // Update Other comparison car kinematics & overlap ghost transparency (Ref always stays 100% solid)

      const oSteer = otherTrajectory.steeringAt(pOther.distance);
      for (let i = 0; i < carOther.steerPivots.length; i++) carOther.steerPivots[i].rotation.y = oSteer;
      for (let i = 0; i < carOther.spinWheels.length; i++) {
        carOther.spinWheels[i].rotation.z = -(pOther.distance / carOther.wheelRadii[i]);
      }
      const oBrk = state.oBrake >= 50;
      carOther.bodyGroup.rotation.z = 0;
      updateAeroState(carOther, state.oMode, oBrk);

      // Only fade the comparison car during true physical overlap (keep cars ahead in T-Cam 100% solid)
      const sep = Math.hypot(pRef.x - pOther.x, pRef.z - pOther.z);
      const isTcam = cameraProfile === "tcam";
      const fadeStart = isTcam ? 3.5 : 4.6;
      const fadeEnd = isTcam ? 1.9 : 2.4;
      const minAlpha = isTcam ? 0.38 : 0.58;
      const overlapAlpha = sep >= fadeStart ? 1.0 : sep <= fadeEnd ? minAlpha
        : minAlpha + (1.0 - minAlpha) * ((sep - fadeEnd) / (fadeStart - fadeEnd));
      const ridingOther = isTcam && tcamTarget === "other";
      setGhostOpacity(carRef, ridingOther ? overlapAlpha : 1.0);
      setGhostOpacity(carOther, ridingOther ? 1.0 : overlapAlpha);

      const wetActive = !!(duelRef && duelRef.wet);
      updateWetSprayPlume(carRef.wetSpray, time, state.rSpeed || 0, wetActive && !(isTcam && !ridingOther));
      updateWetSprayPlume(carOther.wetSpray, time, state.oSpeed || 0, wetActive && !(isTcam && ridingOther));

      // Restrained trails & trackside markers toggle cleanly with Overlays switch
      const showOv = !!state.overlays;
      trailRef.mesh.visible = showOv;
      trailOther.mesh.visible = showOv;
      if (cornerGroup) cornerGroup.visible = showOv;
      if (showOv) {
        updateTrail(trailRef, cameraDistance, refTrajectory, time, state.rSpeed);
        updateTrail(trailOther, otherDistance, otherTrajectory, time, state.oSpeed);
      }

      if (carRef.tCamBadge) carRef.tCamBadge.visible = !(cameraProfile === "tcam" && !ridingOther);
      if (carOther.tCamBadge) carOther.tCamBadge.visible = !(cameraProfile === "tcam" && ridingOther);
      if (cameraProfile === "tcam") {
        const hostCar = ridingOther ? carOther : carRef;
        // The broadcast pod has a fixed lens and is rigidly mounted to the chassis.
        hostCar.rig.updateMatrixWorld(true);
        _tcamEye.set(-0.26, 1.17, 0.0).applyMatrix4(hostCar.rig.matrixWorld);
        _tcamLook.set(19.0, 0.28, 0).applyMatrix4(hostCar.rig.matrixWorld);
        _tcamUp.set(0, 1, 0).applyQuaternion(hostCar.rig.quaternion).normalize();
        camera.position.copy(_tcamEye);
        camera.up.copy(_tcamUp);
        camera.lookAt(_tcamLook);
        camera.updateMatrixWorld();
      } else {
        // Follow the rendered cars, not a second independent position timeline that can leave them behind.
        const pose = cameraRig.update(cameraDistance, dt, !!state.snapped, {
          anchor: [(pRef.x + pOther.x) / 2, (pRef.y + pOther.y) / 2, (pRef.z + pOther.z) / 2],
          span: sep, fov: camera.fov, aspect: camera.aspect,
        });
        if (cameraProfile === "drone" && roadSurface) {
          const eyeGround = roadSurface.sample(pose.eye[0], pose.eye[2], cameraDistance);
          if (eyeGround) pose.eye[1] = Math.max(pose.eye[1], eyeGround.height + 1.8);
        }
        camera.position.set(pose.eye[0], pose.eye[1], pose.eye[2]);
        camera.up.set(0, 1, 0);
        camera.lookAt(pose.look[0], pose.look[1], pose.look[2]);
        camera.updateMatrixWorld();
      }

      skyDome.position.copy(camera.position);
      if (rainSystem) updateRainField(rainSystem, camera.position, time);
      const texel=52/2048;
      const sx = Math.round(pRef.x/texel)*texel;
      const sy = Math.round(pRef.y/texel)*texel;
      const sz = Math.round(pRef.z/texel)*texel;
      sun.target.position.set(sx, sy, sz);
      sun.target.updateMatrixWorld();
      sun.position.set(sx + 28, sy + 24, sz - 18);

      renderer.render(scene, camera);
      if (stats && renderer.info) {
        stats.drawCalls = renderer.info.render.calls;
        stats.triangles = renderer.info.render.triangles;
      }

      const w = state.cssW || 1000;
      const h = state.cssH || 440;
      return {
        refScreen: (cameraProfile === "tcam" && !ridingOther) ? null : projectToScreen(pRef.x, pRef.y + 1.25, pRef.z, w, h),
        otherScreen: (cameraProfile === "tcam" && ridingOther) ? null : projectToScreen(pOther.x, pOther.y + 1.25, pOther.z, w, h),
      };
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      clearDuelScene();
      if (glbTemplate) {
        disposeTree(glbTemplate, null, null);
        glbTemplate = null;
      }
      sharedGeometries.clear();
      scene.remove(skyDome);
      disposeTree(skyDome, sharedTextures, sharedGeometries);
      scene.environment = null;
      envRT.dispose();
      asphalt.colorTex.dispose();
      asphalt.bumpTex.dispose();
      kerbTex.dispose();
      vergeTex.dispose();
      grooveTex.dispose();
      contactTex.dispose();
      sprayTex.dispose();
      if (renderer.shadowMap && sun.shadow && sun.shadow.map) {
        sun.shadow.map.dispose();
      }
      renderer.renderLists.dispose();
      renderer.dispose();
      if (typeof renderer.forceContextLoss === "function") {
        try {
          renderer.forceContextLoss();
        } catch (_e) {
          // Safe no-op if context already lost
        }
      }
      if (stats) stats.disposeCount += 1;
    }

    return {
      setData: setData,
      setCameraProfile: setCameraProfile,
      setTcamTarget: setTcamTarget,
      resize: resize,
      renderFrame: renderFrame,
      destroy: destroy,
    };
  }

  global.GridPulseChase3D = {
    create: createChase3D,
  };
})(window);
