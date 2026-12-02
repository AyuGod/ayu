(function (global) {
    'use strict';
    if (global.HoloOrb) return;

    const VERSION = '0.1.0';
    const GROUPS = 8;

    const NOISE = `
vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 permute(vec4 x) { return mod289(((x * 34.0) + 1.0) * x); }
vec4 taylorInvSqrt(vec4 r) { return 1.79284291400159 - 0.85373472095314 * r; }
float snoise(vec3 v) {
  const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
  const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);
  vec3 i = floor(v + dot(v, C.yyy));
  vec3 x0 = v - i + dot(i, C.xxx);
  vec3 g = step(x0.yzx, x0.xyz);
  vec3 l = 1.0 - g;
  vec3 i1 = min(g.xyz, l.zxy);
  vec3 i2 = max(g.xyz, l.zxy);
  vec3 x1 = x0 - i1 + C.xxx;
  vec3 x2 = x0 - i2 + C.yyy;
  vec3 x3 = x0 - D.yyy;
  i = mod289(i);
  vec4 p = permute(permute(permute(
    i.z + vec4(0.0, i1.z, i2.z, 1.0)) +
    i.y + vec4(0.0, i1.y, i2.y, 1.0)) +
    i.x + vec4(0.0, i1.x, i2.x, 1.0));
  float n_ = 0.142857142857;
  vec3 ns = n_ * D.wyz - D.xzx;
  vec4 j = p - 49.0 * floor(p * ns.z * ns.z);
  vec4 x_ = floor(j * ns.z);
  vec4 y_ = floor(j - 7.0 * x_);
  vec4 x = x_ * ns.x + ns.yyyy;
  vec4 y = y_ * ns.x + ns.yyyy;
  vec4 h = 1.0 - abs(x) - abs(y);
  vec4 b0 = vec4(x.xy, y.xy);
  vec4 b1 = vec4(x.zw, y.zw);
  vec4 s0 = floor(b0) * 2.0 + 1.0;
  vec4 s1 = floor(b1) * 2.0 + 1.0;
  vec4 sh = -step(h, vec4(0.0));
  vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
  vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;
  vec3 p0 = vec3(a0.xy, h.x);
  vec3 p1 = vec3(a0.zw, h.y);
  vec3 p2 = vec3(a1.xy, h.z);
  vec3 p3 = vec3(a1.zw, h.w);
  vec4 norm = taylorInvSqrt(vec4(dot(p0, p0), dot(p1, p1), dot(p2, p2), dot(p3, p3)));
  p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
  vec4 m = max(0.6 - vec4(dot(x0, x0), dot(x1, x1), dot(x2, x2), dot(x3, x3)), 0.0);
  m = m * m;
  return 42.0 * dot(m * m, vec4(dot(p0, x0), dot(p1, x1), dot(p2, x2), dot(p3, x3)));
}
`;

    const LINE_VS = `#version 300 es
layout(location = 0) in vec2 aCorner;
layout(location = 1) in vec3 aA;
layout(location = 2) in vec3 aB;
layout(location = 3) in vec4 aData;
layout(location = 4) in vec4 aAnim;
uniform mat4 uProj;
uniform mat4 uView;
uniform mat3 uRot[8];
uniform vec2 uRes;
uniform float uDpr;
uniform float uTime;
uniform float uScale;
uniform float uCamDist;
uniform float uFlow;
out float vAcross;
out float vAlpha;
out float vHead;
out float vW;
float sq(float x) { return x * x; }
void main() {
  int g = clamp(int(aData.z + 0.5), 0, 7);
  vec3 a = uRot[g] * aA * uScale;
  vec3 b = uRot[g] * aB * uScale;
  vec4 va = uView * vec4(a, 1.0);
  vec4 vb = uView * vec4(b, 1.0);
  vec4 ca = uProj * va;
  vec4 cb = uProj * vb;
  vec2 sa = ca.xy / ca.w * 0.5 * uRes;
  vec2 sb = cb.xy / cb.w * 0.5 * uRes;
  vec2 d = sb - sa;
  float len = length(d);
  vec2 dir = len > 0.0001 ? d / len : vec2(1.0, 0.0);
  vec2 nrm = vec2(-dir.y, dir.x);
  float w = 7.5 * uDpr;
  vec4 c = mix(ca, cb, aCorner.x);
  vec2 sp = mix(sa, sb, aCorner.x) + nrm * aCorner.y * w ;
  gl_Position = vec4(sp / (0.5 * uRes) * c.w, c.z, c.w);
  vAcross = aCorner.y;
  vW = w;

  float kind = aData.w;
  float s = mix(aData.x, aData.y, aCorner.x);
  float alpha = aAnim.z;
  float head = 0.0;
  if (kind < 0.5) {
    alpha *= 0.62 + 0.38 * sin(s * 18.85 - uFlow * 1.4 + aAnim.x * 10.0);
  } else if (kind < 1.5) {
    float ph = fract((uFlow - aAnim.x) / aAnim.y);
    float reveal = smoothstep(0.0, 0.22, ph) * 1.04;
    float fade = 1.0 - smoothstep(0.82, 1.0, ph);
    float vis = 1.0 - smoothstep(reveal - 0.015, reveal + 0.015, s);
    head = exp(-sq((s - reveal) * 16.0)) * (1.0 - step(0.24, ph));
    alpha *= vis * fade + head * 1.4;
  } else {
    alpha *= 0.72 + 0.28 * sin(uTime * 6.0 + aAnim.x * 31.0) * sin(uTime * 2.3 + aAnim.x * 7.0);
  }
  float z = (uView * vec4(mix(a, b, aCorner.x), 1.0)).z + uCamDist;
  float depth = clamp(0.5 + z / 3.2, 0.0, 1.0);
  alpha *= mix(0.28, 1.0, depth);
  vAlpha = alpha;
  vHead = head;
}
`;

    const LINE_FS = `#version 300 es
precision highp float;
in float vAcross;
in float vAlpha;
in float vHead;
in float vW;
uniform vec3 uColor;
uniform vec3 uHot;
uniform float uGlow;
uniform float uDpr;
uniform float uGain;
out vec4 outColor;
void main() {
  float d = abs(vAcross) * vW;
  float c1 = 0.75 * uDpr;
  float c2 = 2.6 * uDpr;
  float core = exp(-(d * d) / (c1 * c1));
  float halo = exp(-(d * d) / (c2 * c2));
  float I = (core + 0.42 * uGlow * halo) * vAlpha * uGain;
  vec3 col = mix(uColor, uHot, clamp(vHead * 0.8 + core * 0.3, 0.0, 1.0));
  outColor = vec4(col * I, I);
}
`;

    const POINT_VS = `#version 300 es
layout(location = 0) in vec3 aPos;
uniform mat4 uProj;
uniform mat4 uView;
uniform mat3 uRot[8];
uniform float uTime;
uniform float uRadius;
uniform float uSizeMin;
uniform float uSizeMax;
uniform float uResY;
uniform float uScale;
uniform float uCamDist;
out float vN;
out float vDepth;
${NOISE}
void main() {
  vec3 p = aPos;
  float n = snoise(vec3(p.x * 0.6 + uTime * 0.2, p.y * 0.4 + uTime * 0.3, p.z * 0.2 + uTime * 0.2));
  p += n * 0.4;
  p *= uRadius / length(p);
  vec4 mv = uView * vec4(uRot[7] * p * uScale, 1.0);
  gl_Position = uProj * mv;
  float s = mix(uSizeMin, uSizeMax, clamp(n * 0.5 + 0.5, 0.0, 1.0));
  gl_PointSize = max(1.0, s * uResY * 0.5 * uProj[1][1] / -mv.z);
  vN = n;
  vDepth = clamp(0.5 + (mv.z + uCamDist) / (2.0 * uRadius), 0.0, 1.0);
}
`;

    const POINT_FS = `#version 300 es
precision highp float;
in float vN;
in float vDepth;
uniform vec3 uCore;
uniform vec3 uHot;
uniform float uGain;
out vec4 outColor;
void main() {
  vec2 q = gl_PointCoord - 0.5;
  float r = length(q);
  float a = 1.0 - smoothstep(0.32, 0.5, r);
  if (a <= 0.0) discard;
  float k = a * mix(0.35, 1.0, vDepth) * uGain;
  vec3 col = mix(uCore, uHot, clamp(vN * 0.6, 0.0, 0.6));
  outColor = vec4(col * k, k);
}
`;

    const PALETTES = {
        ember: { color: '#ff9a3d', hot: '#ffe6c2', core: '#ff7a2a' },
        ocean: { color: '#3d7bff', hot: '#cfe0ff', core: '#2048d8' },
        aurora: { color: '#22e6a8', hot: '#d6fff0', core: '#1a9f8a' },
        ice: { color: '#7fd8ff', hot: '#f2fbff', core: '#3a8fd8' },
        indigo: { color: '#6366f1', hot: '#e0e7ff', core: '#4338ca' },
        mint_lagoon: { color: '#00f5d4', hot: '#dffff8', core: '#007f7a' },
        arctic_mist: { color: '#9cebe5', hot: '#effdfc', core: '#308287' },
        aztec_purple: { color: '#8f39ff', hot: '#f5d8ff', core: '#6719b0' },
        electric_pink: { color: '#ff2a8d', hot: '#ffe5f3', core: '#cc0066' }
    };

    const LAYERS_ALL = { core: false, iris: true, inner: true, shell: true, caps: true, band: true, streak: true, arcs: true };
    const PRESETS = {
        jarvis: { palette: 'ember', layers: LAYERS_ALL },
        kamai: { palette: 'ocean', layers: { core: true, iris: false, inner: false, shell: false, caps: true, band: true, streak: true, arcs: true } },
        minimal: { palette: 'arctic_mist', layers: { core: true, iris: false, inner: false, shell: false, caps: false, band: true, streak: false, arcs: true } }
    };

    const DEFAULTS = {
        container: null,
        preset: 'jarvis',
        palette: null,
        color: null,
        hot: null,
        coreColor: null,
        layers: null,
        density: 1,
        glow: 1,
        brightness: 1,
        speed: 1,
        seed: 7,
        interactive: true,
        autoRotate: true,
        coreRadius: 0.95,
        maxDpr: 2,
        state: 'idle'
    };

    function rng(seed) {
        let s = (seed >>> 0) || 1;
        return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
    }

    const probe = document.createElement('canvas').getContext('2d');
    function rgb(v) {
        if (Array.isArray(v)) return v.slice(0, 3).map(Number);
        probe.fillStyle = '#000';
        probe.fillStyle = String(v);
        const s = String(probe.fillStyle);
        if (s[0] === '#') {
            const n = parseInt(s.slice(1, 7), 16);
            return [(n >> 16) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
        }
        const m = (s.match(/[\d.]+/g) || []).map(Number);
        return [m[0] / 255, m[1] / 255, m[2] / 255];
    }

    const M3 = {
        id: () => [1, 0, 0, 0, 1, 0, 0, 0, 1],
        rx: a => { const c = Math.cos(a), s = Math.sin(a); return [1, 0, 0, 0, c, s, 0, -s, c]; },
        ry: a => { const c = Math.cos(a), s = Math.sin(a); return [c, 0, -s, 0, 1, 0, s, 0, c]; },
        rz: a => { const c = Math.cos(a), s = Math.sin(a); return [c, s, 0, -s, c, 0, 0, 0, 1]; },
        mul(a, b) {
            const o = new Array(9);
            for (let c = 0; c < 3; c++) {
                for (let r = 0; r < 3; r++) {
                    o[c * 3 + r] = a[r] * b[c * 3] + a[3 + r] * b[c * 3 + 1] + a[6 + r] * b[c * 3 + 2];
                }
            }
            return o;
        },
        chain(...ms) { return ms.reduce((acc, m) => M3.mul(acc, m), M3.id()); }
    };

    function perspective(fov, aspect, near, far) {
        const f = 1 / Math.tan(fov / 2), nf = 1 / (near - far);
        return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
    }

    class Builder {
        constructor(rand) {
            this.r = rand;
            this.data = [];
            this.count = 0;
        }
        seg(a, b, s0, s1, group, kind, birth, period, bright) {
            this.data.push(a[0], a[1], a[2], b[0], b[1], b[2], s0, s1, group, kind, birth, period, bright, 0);
            this.count++;
        }
        path(points, group, kind, birth, period, bright) {
            const n = points.length - 1;
            if (n < 1) return;
            for (let i = 0; i < n; i++) this.seg(points[i], points[i + 1], i / n, (i + 1) / n, group, kind, birth, period, bright);
        }
    }

    function sph(lat, lon, r) {
        const cl = Math.cos(lat);
        return [r * cl * Math.cos(lon), r * Math.sin(lat), r * cl * Math.sin(lon)];
    }

    function basis(n) {
        const len = Math.hypot(n[0], n[1], n[2]) || 1;
        const N = [n[0] / len, n[1] / len, n[2] / len];
        const t = Math.abs(N[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0];
        let u = [N[1] * t[2] - N[2] * t[1], N[2] * t[0] - N[0] * t[2], N[0] * t[1] - N[1] * t[0]];
        const ul = Math.hypot(u[0], u[1], u[2]);
        u = u.map(x => x / ul);
        const v = [N[1] * u[2] - N[2] * u[1], N[2] * u[0] - N[0] * u[2], N[0] * u[1] - N[1] * u[0]];
        return [u, v];
    }

    function ring(B, opts) {
        const r = B.r;
        const [u, v] = basis(opts.normal);
        const rad = opts.radius;
        const step = (opts.step || 2) * Math.PI / 180;
        const start = opts.from != null ? opts.from : 0;
        const end = opts.to != null ? opts.to : Math.PI * 2;
        let th = start + (opts.fragmented ? r() * 0.3 : 0);
        while (th < end) {
            const on = opts.fragmented ? (opts.onMin + r() * (opts.onMax - opts.onMin)) * Math.PI / 180 : end - start;
            const stop = Math.min(end, th + on);
            const pts = [];
            for (let a = th; a <= stop + 1e-6; a += step) {
                const c = Math.cos(a), s = Math.sin(a);
                pts.push([rad * (u[0] * c + v[0] * s), rad * (u[1] * c + v[1] * s), rad * (u[2] * c + v[2] * s)]);
            }
            if (pts.length > 1) {
                const n = pts.length - 1;
                for (let i = 0; i < n; i++) {
                    const s0 = (th + (stop - th) * i / n) / (Math.PI * 2);
                    const s1 = (th + (stop - th) * (i + 1) / n) / (Math.PI * 2);
                    B.seg(pts[i], pts[i + 1], s0, s1, opts.group, opts.kind || 0, r(), 1, opts.bright);
                }
            }
            if (!opts.fragmented) break;
            th = stop + (opts.offMin + r() * (opts.offMax - opts.offMin)) * Math.PI / 180;
        }
    }

    function trace(B, opts) {
        const r = B.r;
        const D = Math.PI / 180;
        const step = (opts.step || 2.4) * D;
        const latMax = (opts.latMax != null ? opts.latMax : 72) * D;
        const latMin = (opts.latMin || 0) * D;
        let lat;
        do {
            lat = (r() * 2 - 1) * latMax;
        } while (Math.abs(lat) < latMin);
        let lon = r() * Math.PI * 2;
        const rad = opts.radius;
        const dirs = [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]];
        let d = (r() * 4 | 0) * 2;
        const len = opts.minLen + (r() * (opts.maxLen - opts.minLen) | 0);
        const pts = [sph(lat, lon, rad)];
        let zig = 0;
        for (let i = 0; i < len; i++) {
            const roll = r();
            if (zig > 0) {
                d = (d + (zig % 2 ? 2 : 6)) % 8;
                zig--;
            } else if (roll < 0.1) {
                d = (d + (r() < 0.5 ? 2 : 6)) % 8;
            } else if (roll < 0.2) {
                d = (d + (r() < 0.5 ? 1 : 7)) % 8;
            } else if (roll < 0.235) {
                zig = 4 + (r() * 6 | 0);
            }
            const [dl, dp] = dirs[d];
            const k = dl !== 0 && dp !== 0 ? 0.7071 : 1;
            let nlat = lat + dp * step * k;
            if (Math.abs(nlat) > latMax || Math.abs(nlat) < latMin) {
                d = (d + 4) % 8;
                continue;
            }
            lat = nlat;
            lon += dl * step * k / Math.max(0.2, Math.cos(lat));
            pts.push(sph(lat, lon, rad));
        }
        const birth = r() * 40;
        const period = opts.period * (0.7 + r() * 0.6);
        B.path(pts, opts.group, 1, birth, period, opts.bright * (0.6 + r() * 0.6));
        if (r() < 0.55) {
            const end = pts[pts.length - 1];
            const [u, v] = basis(end);
            const cr = rad * 0.011;
            const cpts = [];
            for (let a = 0; a <= 8; a++) {
                const t = a / 8 * Math.PI * 2;
                cpts.push([end[0] + cr * (u[0] * Math.cos(t) + v[0] * Math.sin(t)), end[1] + cr * (u[1] * Math.cos(t) + v[1] * Math.sin(t)), end[2] + cr * (u[2] * Math.cos(t) + v[2] * Math.sin(t))]);
            }
            for (let i = 0; i < 8; i++) B.seg(cpts[i], cpts[i + 1], 0.999, 0.999, opts.group, 1, birth, period, opts.bright);
        }
    }

    function buildStructure(layers, density, seed) {
        const B = new Builder(rng(seed));
        const r = B.r;
        const D = Math.PI / 180;
        const k = Math.max(0.1, density);

        if (layers.inner) {
            for (let i = 0; i < 70 * k; i++) trace(B, { radius: 0.5 + r() * 0.12, group: 5, minLen: 6, maxLen: 26, period: 9, bright: 0.5, step: 3.2 });
        }
        if (layers.iris) {
            for (let i = 0; i < 22; i++) {
                ring(B, { normal: [0, 0, 1], radius: 0.14 + i * 0.024 + r() * 0.008, group: 4, bright: 0.4, fragmented: true, onMin: 20, onMax: 140, offMin: 6, offMax: 40, step: 3 });
            }
        }
        if (layers.shell) {
            for (let i = 0; i < 240 * k; i++) trace(B, { radius: 0.98 + r() * 0.05, group: 0, minLen: 5, maxLen: 34, period: 12, bright: 0.5 });
            ring(B, { normal: [0.15, 1, 0.1], radius: 1.0, group: 0, bright: 0.28, fragmented: true, onMin: 30, onMax: 120, offMin: 10, offMax: 50 });
        }
        if (layers.caps) {
            for (let i = 0; i < 170 * k; i++) trace(B, { radius: 1.24 + r() * 0.06, group: 1, minLen: 6, maxLen: 30, period: 14, bright: 0.48, latMin: 30, latMax: 78 });
            for (let i = 0; i < 6; i++) {
                ring(B, { normal: [0, 1, 0], radius: 1.3 + i * 0.012, group: 1, bright: 0.3, fragmented: true, onMin: 15, onMax: 70, offMin: 15, offMax: 60, from: 0, to: Math.PI * 2 });
            }
        }
        if (layers.band) {
            for (let i = 0; i < 16; i++) {
                const jitter = (r() - 0.5) * 0.06;
                ring(B, { normal: [jitter, 1, jitter * 0.5], radius: 1.42 + r() * 0.16, group: 2, bright: 0.26, fragmented: true, onMin: 25, onMax: 160, offMin: 4, offMax: 30, step: 2 });
            }
            for (let i = 0; i < 40 * k; i++) {
                const lon = r() * Math.PI * 2;
                const rad = 1.45 + r() * 0.12;
                const pts = [];
                const len = 4 + (r() * 10 | 0);
                let lat = (r() - 0.5) * 0.08;
                let lo = lon;
                for (let j = 0; j < len; j++) {
                    pts.push(sph(lat, lo, rad));
                    lo += 1.6 * D;
                    if (r() < 0.25) lat += (r() < 0.5 ? 1 : -1) * 1.2 * D;
                }
                B.path(pts, 2, 1, r() * 30, 6 + r() * 6, 0.5);
            }
        }
        if (layers.streak) {
            for (let i = 0; i < 12; i++) {
                const span = 70 + r() * 40;
                const c = (r() - 0.5) * 14;
                ring(B, { normal: [1, (r() - 0.5) * 0.04, (r() - 0.5) * 0.04], radius: 0.9 + i * 0.01, group: 3, bright: 0.75, kind: 2, from: (90 - span / 2 + c) * D, to: (90 + span / 2 + c) * D, step: 1.5 });
            }
        }
        if (layers.arcs) {
            const arcs = [[150, 250, 1.55], [300, 30, 1.6], [200, 290, 1.66], [20, 110, 1.5]];
            arcs.forEach(([a0, a1, rad], j) => {
                const from = a0 * D;
                const to = (a1 < a0 ? a1 + 360 : a1) * D;
                for (let i = 0; i < 4; i++) {
                    ring(B, { normal: [0.08 * j, 0.1, 1], radius: rad + i * 0.018, group: 6, bright: 0.34, fragmented: true, onMin: 14, onMax: 60, offMin: 2, offMax: 9, from, to, step: 2 });
                }
            });
        }
        return B;
    }

    function fibonacci(n) {
        const out = new Float32Array(n * 3);
        const g = Math.PI * (3 - Math.sqrt(5));
        for (let i = 0; i < n; i++) {
            const y = 1 - (i / (n - 1)) * 2;
            const rr = Math.sqrt(1 - y * y);
            const t = g * i;
            out[i * 3] = Math.cos(t) * rr;
            out[i * 3 + 1] = y;
            out[i * 3 + 2] = Math.sin(t) * rr;
        }
        return out;
    }

    const STYLES = `

.ho-canvas{position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none}
.ho-fallback{background:radial-gradient(circle at 50% 50%,rgba(255,140,60,.35),rgba(255,140,60,0) 45%)}
`;
    let styled = false;
    function injectStyle() {
        if (styled) return;
        styled = true;
        const s = document.createElement('style');
        s.id = 'holo-orb-style';
        s.textContent = STYLES;
        document.head.appendChild(s);
    }

    class HoloOrb {
        constructor(opts) {
            injectStyle();
            this.o = Object.assign({}, DEFAULTS, opts || {});
            const c = this.o.container;
            this.host = typeof c === 'string' ? document.querySelector(c) : c;
            if (!this.host) {
                this.host = document.createElement('div');
                this.host.style.height = '520px';
                document.body.appendChild(this.host);
            }
            this.host.classList.add('ho-host');
            if (getComputedStyle(this.host).position === 'static') this.host.style.position = 'relative';

            this.canvas = document.createElement('canvas');
            this.canvas.className = 'ho-canvas';
            this.canvas.setAttribute('aria-hidden', 'true');
            this.host.appendChild(this.canvas);

            const gl = this.canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false });
            if (!gl) {
                this.host.classList.add('ho-fallback');
                this.ok = false;
                return;
            }
            this.gl = gl;
            try {
                this.lineProg = this.link(LINE_VS, LINE_FS);
                this.pointProg = this.link(POINT_VS, POINT_FS);
            } catch (e) {
                console.error('[HoloOrb]', e);
                this.host.classList.add('ho-fallback');
                this.ok = false;
                return;
            }
            this.lu = {};
            this.pu = {};

            this.lineVao = gl.createVertexArray();
            gl.bindVertexArray(this.lineVao);
            const corner = gl.createBuffer();
            gl.bindBuffer(gl.ARRAY_BUFFER, corner);
            gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, -1, 1, -1, 0, 1, 1, 1]), gl.STATIC_DRAW);
            gl.enableVertexAttribArray(0);
            gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
            this.instBuf = gl.createBuffer();
            gl.bindBuffer(gl.ARRAY_BUFFER, this.instBuf);
            const stride = 14 * 4;
            [[1, 3, 0], [2, 3, 12], [3, 4, 24], [4, 4, 40]].forEach(([loc, size, off]) => {
                gl.enableVertexAttribArray(loc);
                gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, off);
                gl.vertexAttribDivisor(loc, 1);
            });

            this.pointVao = gl.createVertexArray();
            gl.bindVertexArray(this.pointVao);
            this.pointBuf = gl.createBuffer();
            gl.bindBuffer(gl.ARRAY_BUFFER, this.pointBuf);
            gl.enableVertexAttribArray(0);
            gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
            gl.bindVertexArray(null);

            this.time = 0;
            this.flow = 0;
            this.speedNow = 1;
            this.gainNow = 1;
            this.level = 0;
            this.levelSet = 0;
            this.pointer = [0, 0];
            this.tilt = [0, 0];
            this.visible = true;
            this.last = performance.now();
            this.ok = true;

            this.applyLook();
            this.rebuild();

            this.onPointer = e => {
                const b = this.host.getBoundingClientRect();
                this.pointer = [((e.clientX - b.left) / b.width - 0.5) * 2, ((e.clientY - b.top) / b.height - 0.5) * 2];
            };
            if (this.o.interactive) global.addEventListener('pointermove', this.onPointer, { passive: true });
            this.ro = new ResizeObserver(() => this.resize());
            this.ro.observe(this.host);
            this.io = new IntersectionObserver(([en]) => { this.visible = !!(en && en.isIntersecting); });
            this.io.observe(this.host);
            this.resize();
            this.loop = this.loop.bind(this);
            this.raf = requestAnimationFrame(this.loop);
        }

        link(vs, fs) {
            const gl = this.gl;
            const sh = (type, src) => {
                const s = gl.createShader(type);
                gl.shaderSource(s, src);
                gl.compileShader(s);
                if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || 'shader error');
                return s;
            };
            const p = gl.createProgram();
            gl.attachShader(p, sh(gl.VERTEX_SHADER, vs));
            gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
            gl.linkProgram(p);
            if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || 'link error');
            return p;
        }

        applyLook() {
            const preset = PRESETS[this.o.preset] || PRESETS.jarvis;
            const pal = PALETTES[this.o.palette || preset.palette] || PALETTES.ember;
            this.layers = Object.assign({}, preset.layers, this.o.layers || {});
            this.colors = {
                color: rgb(this.o.color || pal.color),
                hot: rgb(this.o.hot || pal.hot),
                core: rgb(this.o.coreColor || pal.core)
            };
        }

        rebuild() {
            const gl = this.gl;
            const B = buildStructure(this.layers, this.o.density, this.o.seed);
            this.lineCount = B.count;
            gl.bindBuffer(gl.ARRAY_BUFFER, this.instBuf);
            gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(B.data), gl.STATIC_DRAW);
            const n = Math.round(14000 * Math.max(0.2, this.o.density));
            this.pointCount = this.layers.core ? n : 0;
            if (this.pointCount) {
                gl.bindBuffer(gl.ARRAY_BUFFER, this.pointBuf);
                gl.bufferData(gl.ARRAY_BUFFER, fibonacci(n), gl.STATIC_DRAW);
            }
        }

        resize() {
            if (!this.ok) return;
            const w = Math.max(1, this.host.clientWidth), h = Math.max(1, this.host.clientHeight);
            this.dpr = Math.min(global.devicePixelRatio || 1, this.o.maxDpr);
            this.canvas.width = Math.round(w * this.dpr);
            this.canvas.height = Math.round(h * this.dpr);
            this.aspect = w / h;
            const fov = 32 * Math.PI / 180;
            this.camDist = 1.9 / Math.tan(fov / 2) / Math.min(1, this.aspect);
            this.proj = perspective(fov, this.aspect, 0.1, 100);
            this.view = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, -this.camDist, 1];
        }

        set(opts) {
            opts = opts || {};
            const rebuild = ['preset', 'layers', 'density', 'seed'].some(k => k in opts);
            if (opts.layers) {
                this.o.layers = Object.assign({}, this.layers, opts.layers);
            }
            if ('palette' in opts && !('color' in opts)) {
                this.o.color = null;
                this.o.hot = null;
                this.o.coreColor = null;
            }
            Object.assign(this.o, opts);
            if (!this.ok) return this;
            this.applyLook();
            if (rebuild) this.rebuild();
            if ('maxDpr' in opts) this.resize();
            if ('interactive' in opts) {
                global.removeEventListener('pointermove', this.onPointer);
                if (this.o.interactive) global.addEventListener('pointermove', this.onPointer, { passive: true });
            }
            return this;
        }

        setState(state) {
            this.o.state = state;
            return this;
        }

        setLevel(v) {
            this.levelSet = Math.max(0, Math.min(1, +v || 0));
            this.levelStamp = performance.now();
            return this;
        }

        rotations(t) {
            const o = this.o;
            const auto = o.autoRotate ? t * 0.06 : 0;
            const G = M3.chain(M3.rx(this.tilt[1] * 0.35 + 0.12), M3.ry(this.tilt[0] * 0.45 + auto));
            const R = [
                M3.mul(G, M3.ry(t * 0.1)),
                M3.mul(G, M3.chain(M3.rx(0.22), M3.ry(-t * 0.07))),
                M3.mul(G, M3.chain(M3.rz(-0.07), M3.rx(0.1), M3.ry(t * 0.32))),
                M3.chain(M3.rx(this.tilt[1] * 0.2), M3.ry(this.tilt[0] * 0.2), M3.rz(0.55), M3.ry(0.1), M3.rx(t * 0.3)),
                M3.chain(M3.rx(this.tilt[1] * 0.15), M3.ry(this.tilt[0] * 0.15), M3.rz(t * 0.12)),
                M3.mul(G, M3.chain(M3.ry(-t * 0.18), M3.rx(t * 0.05))),
                M3.chain(M3.rx(this.tilt[1] * 0.25), M3.ry(this.tilt[0] * 0.25), M3.rz(-t * 0.03)),
                M3.mul(G, M3.ry(t * 0.2))
            ];
            const out = new Float32Array(9 * GROUPS);
            R.forEach((m, i) => out.set(m, i * 9));
            return out;
        }

        loop() {
            this.raf = requestAnimationFrame(this.loop);
            const now = performance.now();
            const dt = Math.min(0.05, (now - this.last) / 1000);
            this.last = now;
            if (!this.visible || document.hidden) return;
            const o = this.o;
            const st = o.state;
            const targetSpeed = (st === 'thinking' ? 2.6 : st === 'speaking' ? 1.5 : 1) * o.speed;
            this.speedNow += (targetSpeed - this.speedNow) * Math.min(1, dt * 3);
            this.time += dt * o.speed;
            this.flow += dt * this.speedNow;

            let lvl = 0;
            if (st === 'speaking') {
                const fresh = this.levelStamp && now - this.levelStamp < 400;
                lvl = fresh ? this.levelSet : Math.max(0, Math.sin(this.time * 9.1) * 0.5 + Math.sin(this.time * 13.7) * 0.35 + Math.sin(this.time * 3.3) * 0.3);
            }
            this.level += (lvl - this.level) * Math.min(1, dt * 14);
            const targetGain = (st === 'thinking' ? 1.25 : 1) + this.level * 0.7;
            this.gainNow += (targetGain - this.gainNow) * Math.min(1, dt * 6);
            this.tilt[0] += (this.pointer[0] - this.tilt[0]) * Math.min(1, dt * 2.5);
            this.tilt[1] += (this.pointer[1] - this.tilt[1]) * Math.min(1, dt * 2.5);

            const gl = this.gl;
            const W = this.canvas.width, H = this.canvas.height;
            gl.viewport(0, 0, W, H);
            gl.clearColor(0, 0, 0, 0);
            gl.clear(gl.COLOR_BUFFER_BIT);
            gl.disable(gl.DEPTH_TEST);
            gl.enable(gl.BLEND);
            gl.blendFunc(gl.ONE, gl.ONE);

            const rot = this.rotations(this.time);
            const scale = 1 + this.level * 0.045;
            const gain = this.gainNow * o.brightness;

            if (this.pointCount) {
                const p = this.pointProg;
                const u = k => this.loc(p, this.pu, k);
                gl.useProgram(p);
                gl.bindVertexArray(this.pointVao);
                gl.uniformMatrix4fv(u('uProj'), false, this.proj);
                gl.uniformMatrix4fv(u('uView'), false, this.view);
                gl.uniformMatrix3fv(u('uRot'), false, rot);
                gl.uniform1f(u('uTime'), this.flow * 0.6);
                gl.uniform1f(u('uRadius'), o.coreRadius);
                gl.uniform1f(u('uSizeMin'), 0.004);
                gl.uniform1f(u('uSizeMax'), 0.03);
                gl.uniform1f(u('uResY'), H);
                gl.uniform1f(u('uScale'), scale);
                gl.uniform1f(u('uCamDist'), this.camDist);
                gl.uniform3fv(u('uCore'), this.colors.core);
                gl.uniform3fv(u('uHot'), this.colors.hot);
                gl.uniform1f(u('uGain'), 0.42 * gain);
                gl.drawArrays(gl.POINTS, 0, this.pointCount);
            }

            if (this.lineCount) {
                const p = this.lineProg;
                const u = k => this.loc(p, this.lu, k);
                gl.useProgram(p);
                gl.bindVertexArray(this.lineVao);
                gl.uniformMatrix4fv(u('uProj'), false, this.proj);
                gl.uniformMatrix4fv(u('uView'), false, this.view);
                gl.uniformMatrix3fv(u('uRot'), false, rot);
                gl.uniform2f(u('uRes'), W, H);
                gl.uniform1f(u('uDpr'), this.dpr);
                gl.uniform1f(u('uTime'), this.time);
                gl.uniform1f(u('uFlow'), this.flow);
                gl.uniform1f(u('uScale'), scale);
                gl.uniform1f(u('uCamDist'), this.camDist);
                gl.uniform3fv(u('uColor'), this.colors.color);
                gl.uniform3fv(u('uHot'), this.colors.hot);
                gl.uniform1f(u('uGlow'), o.glow);
                gl.uniform1f(u('uGain'), gain);
                gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.lineCount);
            }
            gl.bindVertexArray(null);
        }

        loc(p, cache, name) {
            if (!(name in cache)) {
                let l = this.gl.getUniformLocation(p, name);
                if (l === null && !name.endsWith('[0]')) {
                    l = this.gl.getUniformLocation(p, name + '[0]');
                }
                cache[name] = l;
            }
            return cache[name];
        }

        destroy() {
            cancelAnimationFrame(this.raf);
            if (this.ro) this.ro.disconnect();
            if (this.io) this.io.disconnect();
            global.removeEventListener('pointermove', this.onPointer);
            this.canvas.remove();
            this.host.classList.remove('ho-host', 'ho-fallback');
        }
    }

    function readAttrs(el) {
        const d = el.dataset, o = {};
        const map = { holoOrbPreset: 'preset', holoOrbPalette: 'palette', holoOrbColor: 'color', holoOrbDensity: 'density', holoOrbGlow: 'glow', holoOrbSpeed: 'speed', holoOrbSeed: 'seed', holoOrbBrightness: 'brightness' };
        Object.keys(map).forEach(k => {
            if (d[k] == null) return;
            const v = d[k];
            o[map[k]] = v !== '' && !isNaN(v) ? +v : v;
        });
        return o;
    }

    function autoInit() {
        document.querySelectorAll('[data-holo-orb]').forEach(el => {
            if (el.__holoOrb) return;
            el.__holoOrb = new HoloOrb(Object.assign({ container: el }, readAttrs(el)));
        });
    }

    HoloOrb.VERSION = VERSION;
    HoloOrb.PRESETS = PRESETS;
    HoloOrb.PALETTES = PALETTES;
    HoloOrb.init = autoInit;
    global.HoloOrb = HoloOrb;

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', autoInit);
    else autoInit();
})(window);