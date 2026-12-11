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

  function disposeTree(root, sharedTextures) {
    if (!root) return;
    root.traverse(function (obj) {
      if (obj.geometry && typeof obj.geometry.dispose === "function") {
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
    // Rear wheels at x = -1.48m (~0.24w), z = ±0.84m (~0.16h, 0.84h)
    softEllipse(w * 0.24, h * 0.16, w * 0.085, h * 0.105, 0.78);
    softEllipse(w * 0.24, h * 0.84, w * 0.085, h * 0.105, 0.78);
    // Front wheels at x = +1.52m (~0.76w), z = ±0.82m (~0.17h, 0.83h)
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

    // Soft directional daylight bounce panel for clearcoat specular streaks along sidepods/nose
    const sunDisc = new THREE.Mesh(
      new THREE.PlaneGeometry(8, 5),
      new THREE.MeshBasicMaterial({ color: 0xfff8ec, side: THREE.DoubleSide })
    );
    sunDisc.position.set(10, 13, 8);
    sunDisc.lookAt(0, 0, 0);
    envScene.add(sunDisc);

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
      fog: false,
    });
    return new THREE.Mesh(geo, mat);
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
    // Smooth rounded cylindrical tread crown + rounded shoulder profile (36 radial segments)
    const r = radius;
    const w = halfWidth;
    const pts = [
      new THREE.Vector2(r * 0.44, -w * 0.84),
      new THREE.Vector2(r * 0.65, -w * 0.94),
      new THREE.Vector2(r * 0.84, -w * 0.99),
      new THREE.Vector2(r * 0.94, -w * 0.98),
      new THREE.Vector2(r * 0.985, -w * 0.86),
      new THREE.Vector2(r * 0.998, -w * 0.62),
      new THREE.Vector2(r, 0),
      new THREE.Vector2(r * 0.998, w * 0.62),
      new THREE.Vector2(r * 0.985, w * 0.86),
      new THREE.Vector2(r * 0.94, w * 0.98),
      new THREE.Vector2(r * 0.84, w * 0.99),
      new THREE.Vector2(r * 0.65, w * 0.94),
      new THREE.Vector2(r * 0.44, w * 0.84),
    ];
    const geo = new THREE.LatheGeometry(pts, 36);
    geo.rotateX(Math.PI * 0.5);
    geo.computeVertexNormals();
    return geo;
  }

  function buildTrackMeshData(textures, surface) {
    const group = new THREE.Group();
    const frames = surface.frames;
    const n = frames.length;
    if (n < 4) return group;
    // All surfaces share the envelope used for vehicle grounding and boundary checks.
    function lateral(lat, f) {
      if (lat <= -4.8) return -f.left + lat + 5;
      if (lat >= 4.8) return f.right + lat - 5;
      return lat;
    }

    function addRibbon(lat0, lat1, y0, y1, mat, opts) {
      const o = opts || {};
      const uvScaleU = o.uvU != null ? o.uvU : 0.25;
      const uvScaleV = o.uvV != null ? o.uvV : 0.25;
      const kerbed = !!o.kerbColors;
      const positions = new Float32Array(n * 2 * 3);
      const uvs = new Float32Array(n * 2 * 2);
      const colors = kerbed ? new Float32Array(n * 2 * 3) : null;
      const indices = [];

      const redC = new THREE.Color(0xb4322b);
      const whtC = new THREE.Color(0xd7dbe0);

      for (let i = 0; i < n; i++) {
        const f = frames[i];
        const vOff = i * 6;
        const leftLat = lateral(lat0, f), rightLat = lateral(lat1, f);
        positions[vOff] = f.x + f.rx * leftLat;
        positions[vOff + 1] = typeof y0 === "function" ? y0(f,leftLat) : f.y + y0;
        positions[vOff + 2] = f.z + f.rz * leftLat;
        positions[vOff + 3] = f.x + f.rx * rightLat;
        positions[vOff + 4] = typeof y1 === "function" ? y1(f,rightLat) : f.y + y1;
        positions[vOff + 5] = f.z + f.rz * rightLat;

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

        if (i < n - 1) {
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
    // Short stitched banks meet that grid without exposing a floating edge at road elevation changes.
    addRibbon(-10.5,-7.8,(f,lat)=>terrain.sample(f.x+f.rx*lat,f.z+f.rz*lat),-.02,vergeMat,{uvU:.14,uvV:.14,receiveShadow:true});
    addRibbon(7.8,10.5,-.02,(f,lat)=>terrain.sample(f.x+f.rx*lat,f.z+f.rz*lat),vergeMat,{uvU:.14,uvV:.14,receiveShadow:true});

    // 2. Darker runoff asphalt shoulders (-7.8..-5.85 and +5.85..+7.8)
    const runoffMat = new THREE.MeshStandardMaterial({
      color: 0x353941,
      map: textures.asphaltColor,
      bumpMap: textures.asphaltBump,
      bumpScale: 0.015,
      roughness: 0.90,
      metalness: 0.02,
      envMapIntensity: 0.45,
    });
    addRibbon(-7.8, -5.85, -0.012, -0.005, runoffMat, { receiveShadow: true });
    addRibbon(5.85, 7.8, -0.005, -0.012, runoffMat, { receiveShadow: true });

    // 3. Main tarmac follows the shared two-driver envelope, with world-locked UVs.
    const asphaltMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      map: textures.asphaltColor,
      bumpMap: textures.asphaltBump,
      bumpScale: 0.018,
      roughness: 0.84,
      metalness: 0.03,
      envMapIntensity: 0.55,
    });
    addRibbon(-5.0, 5.0, 0.0, 0.0, asphaltMat, { receiveShadow: true });

    // 4. Subtle rubbered-in racing groove (low-contrast shading with polygonOffset to avoid flicker)
    const grooveMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      map: textures.grooveTex,
      bumpMap: textures.asphaltBump,
      bumpScale: 0.012,
      transparent: true,
      opacity: 0.30,
      roughness: 0.72,
      metalness: 0.04,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    addRibbon(-2.5, 2.5, 0.002, 0.002, grooveMat, { uvU: .2, uvV: 1/32, uvOffsetU: .5, receiveShadow: true });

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
    addRibbon(-4.98, -4.80, 0.003, 0.003, lineMat, { receiveShadow: true });
    addRibbon(4.80, 4.98, 0.003, 0.003, lineMat, { receiveShadow: true });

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
    addRibbon(-5.88, -5.0, 0.035, 0.004, kerbMat, { uvU: 1.0, uvV: 0.125, receiveShadow: true });
    addRibbon(5.0, 5.88, 0.004, 0.035, kerbMat, { uvU: 1.0, uvV: 0.125, receiveShadow: true });

    // 7. Trackside metallic safety barriers at ±8.0m
    const barrierMat = new THREE.MeshStandardMaterial({
      color: 0x6f7782,
      roughness: 0.48,
      metalness: 0.45,
      envMapIntensity: 0.85,
      side: THREE.DoubleSide,
    });
    function addWall(lat) {
      const positions = new Float32Array(n * 2 * 3);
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
        if (i < n - 1) {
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
      geo.setIndex(indices);
      geo.computeVertexNormals();
      const m = new THREE.Mesh(geo, barrierMat);
      m.castShadow = true;
      m.receiveShadow = true;
      group.add(m);
    }
    addWall(-8.0);
    addWall(8.0);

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
      sfMesh.position.set(f0.x + f0.rx * (f0.right - f0.left) / 2, f0.y + 0.005, f0.z + f0.rz * (f0.right - f0.left) / 2);
      sfMesh.receiveShadow = true;
      group.add(sfMesh);
    }

    return group;
  }

  function buildCarRig(carData, isRef, contactTex) {
    const rig = new THREE.Group();

    // Base color luminance guard so pure white liveries never clip out highlights
    const paintColor = new THREE.Color(carData.color || (isRef ? "#2563eb" : "#10b981"));
    const darkPaint = paintColor.clone().multiplyScalar(0.55);
    const tyreAccent = new THREE.Color(carData.tyre_color || "#ef4444");

    // Distinct calibrated PBR materials
    const paintMat = new THREE.MeshPhysicalMaterial({
      color: paintColor,
      metalness: 0.25,
      roughness: 0.26,
      clearcoat: 0.88,
      clearcoatRoughness: 0.12,
      envMapIntensity: 0.52,
    });
    const darkPaintMat = new THREE.MeshPhysicalMaterial({
      color: darkPaint,
      metalness: 0.22,
      roughness: 0.34,
      clearcoat: 0.68,
      clearcoatRoughness: 0.16,
      envMapIntensity: 0.50,
    });
    const trimWhiteMat = new THREE.MeshPhysicalMaterial({
      color: 0xdce1e7,
      metalness: 0.06,
      roughness: 0.28,
      clearcoat: 0.75,
      clearcoatRoughness: 0.14,
      envMapIntensity: 0.55,
    });
    const carbonMat = new THREE.MeshStandardMaterial({
      color: 0x15181e,
      metalness: 0.10,
      roughness: 0.56,
      envMapIntensity: 0.30,
    });
    const rubberMat = new THREE.MeshStandardMaterial({
      color: 0x101216, // Rich dark charcoal rubber so sidewall curvature & alloy rim read clearly without greying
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
    const tyreStripeMat = new THREE.MeshStandardMaterial({
      color: tyreAccent,
      roughness: 0.45,
      metalness: 0.05,
    });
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
    const contactMesh = new THREE.Mesh(new THREE.PlaneGeometry(5.8, 2.45), contactMat);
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
      spin.add(tyreMesh);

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

      const ringMesh = new THREE.Mesh(
        new THREE.TorusGeometry(ws.r * 0.72, 0.018, 8, 28),
        tyreStripeMat
      );
      ringMesh.position.z = ws.side * (ws.hw * 0.98);
      spin.add(ringMesh);
    });

    return {
      rig: rig,
      bodyGroup: bodyGroup,
      contactMat: contactMat,
      ghostMats: ghostMats,
      steerPivots: steerPivots,
      spinWheels: spinWheels,
      wheelRadii: wheelRadii,
      drsPivot: drsPivot,
      tailLightMat: tailLightMat,
      pitchRad: 0,
    };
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

    const camera = new THREE.PerspectiveCamera(42, 16 / 9, 0.35, 10000);

    const maxAniso = renderer.capabilities.getMaxAnisotropy();
    const asphalt = buildAsphaltTextures(maxAniso);
    const kerbTex = buildKerbTexture(maxAniso);
    const vergeTex = buildVergeTexture(maxAniso);
    const grooveTex = buildGrooveTexture(maxAniso);
    const contactTex = buildContactShadowTexture();
    const sharedTextures = new Set([asphalt.colorTex, asphalt.bumpTex, kerbTex, vergeTex, grooveTex, contactTex, envRT.texture]);

    let duelGroup = null;
    let carRef = null;
    let carOther = null;
    let trailRef = null;
    let trailOther = null;
    let cornerGroup = null;
    let duelRef = null;
    let dataSignature = "";
    let destroyed = false;

    let sharedMotion = null;
    let motionPath = null;
    let cameraRig = null;
    let cameraProfile = "overview";
    let roadSurface = null;
    let refTrajectory = null;
    let otherTrajectory = null;
    const _tmpProj = new THREE.Vector3();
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
        disposeTree(duelGroup, sharedTextures);
        duelGroup = null;
      }
      carRef = null;
      carOther = null;
      trailRef = null;
      trailOther = null;
      cornerGroup = null;
      cameraRig = null;
    }

    function setCameraProfile(profile) {
      const next=profile === "close" ? "close" : "overview";
      if(next===cameraProfile)return;
      cameraProfile=next;
      if(motionPath)cameraRig=GridPulseMotion.createCameraRig(motionPath,cameraProfile);
    }

    function setData(D, motion) {
      if (destroyed || !D) return;
      const sig = [D.motion_version, D.title, D.session, D.lap_m, D.ref.code, D.other.code, D.ref.duration, D.other.duration].join("|");
      if (sig === dataSignature && duelGroup) {
        duelRef = D;
        return;
      }
      dataSignature = sig;
      duelRef = D;
      clearDuelScene();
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
      }, roadSurface);
      duelGroup.add(trackMesh);

      // Trackside corner marker poles (toggled cleanly by Overlays control)
      cornerGroup = new THREE.Group();
      duelGroup.add(cornerGroup);
      const poleGeo = new THREE.CylinderGeometry(0.04, 0.04, 2.2, 6);
      const poleMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.5, metalness: 0.4 });
      (D.corners || []).forEach(function (c) {
        const st = pathStateAtS(c.d || 0);
        const outside = roadSurface.frameAt(c.d || 0).right + 1.45;
        const px = st.x + st.nx * outside;
        const pz = st.z + st.nz * outside;
        const pole = new THREE.Mesh(poleGeo, poleMat);
        pole.position.set(px, st.y + 1.08, pz);
        pole.castShadow = true;
        cornerGroup.add(pole);

        const label = buildSpritePill(c.label || "", "rgba(18, 24, 34, 0.88)", "rgba(255,255,255,0.28)", "#f8fafc");
        label.scale.set(1.85, 0.65, 1);
        label.position.set(px, st.y + 2.35, pz);
        cornerGroup.add(label);
      });

      carRef = buildCarRig(D.ref, true, contactTex);
      carOther = buildCarRig(D.other, false, contactTex);
      duelGroup.add(carOther.rig);
      duelGroup.add(carRef.rig);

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
      for (let i = 0; i < rigObj.ghostMats.length; i++) {
        const m = rigObj.ghostMats[i];
        m.transparent = isGhost;
        m.opacity = alpha;
        m.depthWrite = !isGhost;
      }
      rigObj.contactMat.opacity = isGhost ? 0.42 : 0.82;
    }

    function angDiff(a, b) {
      return Math.atan2(Math.sin(a - b), Math.cos(a - b));
    }

    function projectToScreen(wx, wy, wz, cssW, cssH) {
      _tmpProj.set(wx, wy, wz).project(camera);
      if (_tmpProj.z < -1 || _tmpProj.z > 1) return null;
      return [(_tmpProj.x * 0.5 + 0.5) * cssW, (-_tmpProj.y * 0.5 + 0.5) * cssH];
    }

    function renderFrame(state) {
      if (destroyed || !duelRef || !carRef || !carOther) return null;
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

      const rSteer = clamp(-angDiff(refTrajectory.sample(time + 0.18).ang, pRef.ang) * 1.35, -0.34, 0.34);
      for (let i = 0; i < carRef.steerPivots.length; i++) carRef.steerPivots[i].rotation.y = rSteer;
      for (let i = 0; i < carRef.spinWheels.length; i++) {
        carRef.spinWheels[i].rotation.z = -(pRef.distance / carRef.wheelRadii[i]);
      }
      const rBrk = state.rBrake >= 50;
      // Fixed race-trim wing flap (no unverified DRS heuristic); subtle illustrative suspension pitch decoupled from path
      carRef.drsPivot.rotation.z = 0.0;
      // No measured suspension travel: do not add synthetic braking/acceleration rocking.
      carRef.bodyGroup.rotation.z = 0;
      carRef.tailLightMat.emissiveIntensity = rBrk ? 1.5 : 0.0;

      // Update Other comparison car kinematics & overlap ghost transparency (Ref always stays 100% solid)

      const oSteer = clamp(-angDiff(otherTrajectory.sample(time + 0.18).ang, pOther.ang) * 1.35, -0.34, 0.34);
      for (let i = 0; i < carOther.steerPivots.length; i++) carOther.steerPivots[i].rotation.y = oSteer;
      for (let i = 0; i < carOther.spinWheels.length; i++) {
        carOther.spinWheels[i].rotation.z = -(pOther.distance / carOther.wheelRadii[i]);
      }
      const oBrk = state.oBrake >= 50;
      carOther.drsPivot.rotation.z = 0.0;
      carOther.bodyGroup.rotation.z = 0;
      carOther.tailLightMat.emissiveIntensity = oBrk ? 1.5 : 0.0;

      // Smooth fade on comparison car only when overlapping (|rs - os| in 3.5..6.5m)
      const sep = Math.hypot(pRef.x - pOther.x, pRef.z - pOther.z);
      const overlapAlpha = sep >= 6.5 ? 1.0 : sep <= 3.5 ? 0.50 : 0.50 + 0.50 * ((sep - 3.5) / 3.0);
      setGhostOpacity(carOther, overlapAlpha);

      // Restrained trails & trackside markers toggle cleanly with Overlays switch
      const showOv = !!state.overlays;
      trailRef.mesh.visible = showOv;
      trailOther.mesh.visible = showOv;
      if (cornerGroup) cornerGroup.visible = showOv;
      if (showOv) {
        updateTrail(trailRef, cameraDistance, refTrajectory, time, state.rSpeed);
        updateTrail(trailOther, otherDistance, otherTrajectory, time, state.oSpeed);
      }

      // Follow the rendered cars, not a second independent position timeline that can leave them behind.
      const pose = cameraRig.update(cameraDistance, dt, !!state.snapped, {
        anchor: [(pRef.x + pOther.x) / 2, (pRef.y + pOther.y) / 2, (pRef.z + pOther.z) / 2],
        span: sep, fov: camera.fov, aspect: camera.aspect,
      });
      camera.position.set(pose.eye[0], pose.eye[1], pose.eye[2]);
      camera.up.set(0, 1, 0);
      camera.lookAt(pose.look[0], pose.look[1], pose.look[2]);
      camera.updateMatrixWorld();

      skyDome.position.copy(camera.position);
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
        refScreen: projectToScreen(pRef.x, pRef.y + 1.25, pRef.z, w, h),
        otherScreen: projectToScreen(pOther.x, pOther.y + 1.25, pOther.z, w, h),
      };
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      clearDuelScene();
      scene.remove(skyDome);
      disposeTree(skyDome, sharedTextures);
      scene.environment = null;
      envRT.dispose();
      asphalt.colorTex.dispose();
      asphalt.bumpTex.dispose();
      kerbTex.dispose();
      vergeTex.dispose();
      grooveTex.dispose();
      contactTex.dispose();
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
      resize: resize,
      renderFrame: renderFrame,
      destroy: destroy,
    };
  }

  global.GridPulseChase3D = {
    create: createChase3D,
  };
})(window);
