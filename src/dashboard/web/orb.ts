/**
 * HoloOrb Remastered - High-Performance Procedural WebGL2 Holographic AI Orb
 * TypeScript Translation (Clean, Fully Typed, Zero Logic Dropped)
 *
 * @version 0.2.0-remastered
 */

/* =========================================================================
 * SECTION 1: INTERFACES & TYPE DEFINITIONS
 * ========================================================================= */

export type PaletteName =
    | 'ember'
    | 'ocean'
    | 'aurora'
    | 'ice'
    | 'indigo'
    | 'mint_lagoon'
    | 'arctic_mist'
    | 'aztec_purple'
    | 'electric_pink'
    | (string & {});

export interface Palette {
    color: string;
    hot: string;
    core: string;
}

export type PalettesMap = Record<string, Palette>;

export interface OrbLayers {
    core?: boolean;
    iris?: boolean;
    inner?: boolean;
    shell?: boolean;
    caps?: boolean;
    band?: boolean;
    streak?: boolean;
    arcs?: boolean;
}

export type PresetName = 'jarvis' | 'kamai' | 'minimal' | (string & {});

export interface Preset {
    palette: string;
    layers: Required<OrbLayers>;
}

export type PresetsMap = Record<string, Preset>;

export type OrbState = 'idle' | 'thinking' | 'speaking' | (string & {});

export type NormalizedRGB = [number, number, number];

export interface OrbColors {
    color: NormalizedRGB;
    hot: NormalizedRGB;
    core: NormalizedRGB;
}

export interface HoloOrbOptions {
    container?: HTMLElement | string | null;
    preset?: PresetName;
    palette?: PaletteName | null;
    color?: string | NormalizedRGB | number[] | null;
    hot?: string | NormalizedRGB | number[] | null;
    coreColor?: string | NormalizedRGB | number[] | null;
    layers?: OrbLayers | null;
    density?: number;
    glow?: number;
    brightness?: number;
    speed?: number;
    seed?: number;
    interactive?: boolean;
    autoRotate?: boolean;
    coreRadius?: number;
    maxDpr?: number;
    state?: OrbState;
}

export interface RingOptions {
    normal: [number, number, number] | number[];
    radius: number;
    step?: number;
    from?: number;
    to?: number;
    fragmented?: boolean;
    onMin?: number;
    onMax?: number;
    offMin?: number;
    offMax?: number;
    group: number;
    kind?: number;
    bright: number;
}

export interface TraceOptions {
    radius: number;
    group: number;
    minLen: number;
    maxLen: number;
    period: number;
    bright: number;
    step?: number;
    latMin?: number;
    latMax?: number;
}

/* =========================================================================
 * SECTION 2: CORE CONFIGURATION CONSTANTS
 * ========================================================================= */

export const CoreConfig = Object.freeze({
    VERSION: '0.2.0-remastered',
    ROTATION_GROUPS: 8,
    DEFAULT_FOV: (32 * Math.PI) / 180,
    BASE_CAMERA_OFFSET: 1.9,
    PALETTES: Object.freeze({
        ember: { color: '#ff9a3d', hot: '#ffe6c2', core: '#ff7a2a' },
        ocean: { color: '#3d7bff', hot: '#cfe0ff', core: '#2048d8' },
        aurora: { color: '#22e6a8', hot: '#d6fff0', core: '#1a9f8a' },
        ice: { color: '#7fd8ff', hot: '#f2fbff', core: '#3a8fd8' },
        indigo: { color: '#6366f1', hot: '#e0e7ff', core: '#4338ca' },
        mint_lagoon: { color: '#00f5d4', hot: '#dffff8', core: '#007f7a' },
        arctic_mist: { color: '#9cebe5', hot: '#effdfc', core: '#308287' },
        aztec_purple: { color: '#8f39ff', hot: '#f5d8ff', core: '#6719b0' },
        electric_pink: { color: '#ff2a8d', hot: '#ffe5f3', core: '#cc0066' }
    } as PalettesMap),
    ALL_LAYERS: Object.freeze({
        core: false,
        iris: true,
        inner: true,
        shell: true,
        caps: true,
        band: true,
        streak: true,
        arcs: true
    } as Required<OrbLayers>),
    PRESETS: Object.freeze({
        jarvis: {
            palette: 'ember',
            layers: {
                core: false,
                iris: true,
                inner: true,
                shell: true,
                caps: true,
                band: true,
                streak: true,
                arcs: true
            }
        },
        kamai: {
            palette: 'ocean',
            layers: {
                core: true,
                iris: false,
                inner: false,
                shell: false,
                caps: true,
                band: true,
                streak: true,
                arcs: true
            }
        },
        minimal: {
            palette: 'arctic_mist',
            layers: {
                core: true,
                iris: false,
                inner: false,
                shell: false,
                caps: false,
                band: true,
                streak: false,
                arcs: true
            }
        }
    } as PresetsMap),
    DEFAULTS: Object.freeze({
        container: null as HTMLElement | string | null,
        preset: 'jarvis' as PresetName,
        palette: null as PaletteName | null,
        color: null as string | NormalizedRGB | number[] | null,
        hot: null as string | NormalizedRGB | number[] | null,
        coreColor: null as string | NormalizedRGB | number[] | null,
        layers: null as OrbLayers | null,
        density: 1,
        glow: 1,
        brightness: 1,
        speed: 1,
        seed: 7,
        interactive: true,
        autoRotate: true,
        coreRadius: 0.95,
        maxDpr: 2,
        state: 'idle' as OrbState
    })
});

/* =========================================================================
 * SECTION 3: MATHEMATICAL TOOLKIT & COLOR UTILITIES
 * ========================================================================= */

export class MathToolkit {
    /**
     * Linear Congruential Generator (LCG)
     */
    static createRng(seed: number): () => number {
        let s = (seed >>> 0) || 1;
        return () => ((s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 4294967296);
    }

    /**
     * 3x3 Matrix Transformations (Column-Major)
     */
    static Mat3 = class {
        static identity(): number[] {
            return [1, 0, 0, 0, 1, 0, 0, 0, 1];
        }

        static rotateX(rad: number): number[] {
            const c = Math.cos(rad);
            const s = Math.sin(rad);
            return [1, 0, 0, 0, c, s, 0, -s, c];
        }

        static rotateY(rad: number): number[] {
            const c = Math.cos(rad);
            const s = Math.sin(rad);
            return [c, 0, -s, 0, 1, 0, s, 0, c];
        }

        static rotateZ(rad: number): number[] {
            const c = Math.cos(rad);
            const s = Math.sin(rad);
            return [c, s, 0, -s, c, 0, 0, 0, 1];
        }

        static multiply(a: ArrayLike<number>, b: ArrayLike<number>): number[] {
            const out = new Array<number>(9);
            for (let c = 0; c < 3; c++) {
                for (let r = 0; r < 3; r++) {
                    out[c * 3 + r] =
                        a[r] * b[c * 3] +
                        a[3 + r] * b[c * 3 + 1] +
                        a[6 + r] * b[c * 3 + 2];
                }
            }
            return out;
        }

        static chain(...matrices: ArrayLike<number>[]): number[] {
            return matrices.reduce<number[]>(
                (acc, m) => MathToolkit.Mat3.multiply(acc, m),
                MathToolkit.Mat3.identity()
            );
        }
    };

    /**
     * 4x4 Perspective Projection (Column-Major)
     */
    static computePerspective(fov: number, aspect: number, near: number, far: number): number[] {
        const f = 1 / Math.tan(fov / 2);
        const nf = 1 / (near - far);
        return [
            f / aspect, 0, 0, 0,
            0, f, 0, 0,
            0, 0, (far + near) * nf, -1,
            0, 0, 2 * far * near * nf, 0
        ];
    }

    /**
     * Spherical Coordinates & Basis Transforms
     */
    static Spherical = class {
        static toCartesian(lat: number, lon: number, r: number): [number, number, number] {
            const cl = Math.cos(lat);
            return [r * cl * Math.cos(lon), r * Math.sin(lat), r * cl * Math.sin(lon)];
        }

        static orthonormalBasis(normal: ArrayLike<number>): [[number, number, number], [number, number, number]] {
            const len = Math.hypot(normal[0], normal[1], normal[2]) || 1;
            const N: [number, number, number] = [normal[0] / len, normal[1] / len, normal[2] / len];
            const t: [number, number, number] = Math.abs(N[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0];

            let u: [number, number, number] = [
                N[1] * t[2] - N[2] * t[1],
                N[2] * t[0] - N[0] * t[2],
                N[0] * t[1] - N[1] * t[0]
            ];
            const ul = Math.hypot(u[0], u[1], u[2]) || 1;
            u = [u[0] / ul, u[1] / ul, u[2] / ul];

            const v: [number, number, number] = [
                N[1] * u[2] - N[2] * u[1],
                N[2] * u[0] - N[0] * u[2],
                N[0] * u[1] - N[1] * u[0]
            ];
            return [u, v];
        }
    };

    /**
     * Color String Parsing to Normalized RGB Floats [0..1]
     * Pure string & math parser (zero offscreen 2D canvas context, no GPU context collision)
     */
    static ColorParser = class {
        static parse(colorInput: string | ArrayLike<number> | null | undefined): NormalizedRGB {
            if (!colorInput) return [0, 0, 0];

            if (
                Array.isArray(colorInput) ||
                (typeof colorInput === 'object' && 'length' in colorInput && typeof (colorInput as any)[0] === 'number')
            ) {
                const arr = Array.from(colorInput as ArrayLike<number>);
                return [Number(arr[0]) || 0, Number(arr[1]) || 0, Number(arr[2]) || 0];
            }

            const raw = String(colorInput).trim();
            if (raw.startsWith('#')) {
                let hexStr = raw.slice(1);
                if (hexStr.length === 3) {
                    hexStr = hexStr.split('').map(c => c + c).join('');
                }
                const hex = parseInt(hexStr.slice(0, 6), 16);
                if (!Number.isNaN(hex)) {
                    return [((hex >> 16) & 255) / 255, ((hex >> 8) & 255) / 255, (hex & 255) / 255];
                }
            }
            if (raw.startsWith('rgb')) {
                const matches = (raw.match(/[\d.]+/g) || []).map(Number);
                if (matches.length >= 3) {
                    return [matches[0] / 255, matches[1] / 255, matches[2] / 255];
                }
            }

            return [1, 1, 1];
        }
    };
}

/* =========================================================================
 * SECTION 4: GLSL SHADER SOURCES
 * ========================================================================= */

export const ShaderSources = Object.freeze({
    NOISE: `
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
`,
    LINE_VS: `#version 300 es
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
  vec2 sp = mix(sa, sb, aCorner.x) + nrm * aCorner.y * w;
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
`,
    LINE_FS: `#version 300 es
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
`,
    buildPointVs: function (noiseGlsl: string): string {
        return `#version 300 es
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
${noiseGlsl}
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
    },
    POINT_FS: `#version 300 es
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
`
});

/* =========================================================================
 * SECTION 5: PROCEDURAL SYNTHESIS SUBSYSTEM
 * ========================================================================= */

export class MeshStream {
    public r: () => number;
    public data: number[];
    public count: number;

    constructor(rand: () => number) {
        this.r = rand;
        this.data = [];
        this.count = 0;
    }

    segment(
        a: ArrayLike<number>,
        b: ArrayLike<number>,
        s0: number,
        s1: number,
        group: number,
        kind: number,
        birth: number,
        period: number,
        bright: number
    ): void {
        this.data.push(
            a[0], a[1], a[2],
            b[0], b[1], b[2],
            s0, s1, group, kind,
            birth, period, bright, 0
        );
        this.count++;
    }

    path(
        points: ArrayLike<number>[],
        group: number,
        kind: number,
        birth: number,
        period: number,
        bright: number
    ): void {
        const n = points.length - 1;
        if (n < 1) return;
        for (let i = 0; i < n; i++) {
            this.segment(
                points[i],
                points[i + 1],
                i / n,
                (i + 1) / n,
                group,
                kind,
                birth,
                period,
                bright
            );
        }
    }
}

export class ProceduralSynthesizer {
    static ring(stream: MeshStream, opts: RingOptions): void {
        const r = stream.r;
        const [u, v] = MathToolkit.Spherical.orthonormalBasis(opts.normal);
        const rad = opts.radius;
        const step = (opts.step || 2) * Math.PI / 180;
        const start = opts.from != null ? opts.from : 0;
        const end = opts.to != null ? opts.to : Math.PI * 2;
        let th = start + (opts.fragmented ? r() * 0.3 : 0);

        while (th < end) {
            const on = opts.fragmented
                ? ((opts.onMin ?? 0) + r() * ((opts.onMax ?? 0) - (opts.onMin ?? 0))) * Math.PI / 180
                : end - start;
            const stop = Math.min(end, th + on);
            const pts: [number, number, number][] = [];
            for (let a = th; a <= stop + 1e-6; a += step) {
                const c = Math.cos(a);
                const s = Math.sin(a);
                pts.push([
                    rad * (u[0] * c + v[0] * s),
                    rad * (u[1] * c + v[1] * s),
                    rad * (u[2] * c + v[2] * s)
                ]);
            }
            if (pts.length > 1) {
                const n = pts.length - 1;
                for (let i = 0; i < n; i++) {
                    const s0 = (th + (stop - th) * i / n) / (Math.PI * 2);
                    const s1 = (th + (stop - th) * (i + 1) / n) / (Math.PI * 2);
                    stream.segment(pts[i], pts[i + 1], s0, s1, opts.group, opts.kind || 0, r(), 1, opts.bright);
                }
            }
            if (!opts.fragmented) break;
            th = stop + ((opts.offMin ?? 0) + r() * ((opts.offMax ?? 0) - (opts.offMin ?? 0))) * Math.PI / 180;
        }
    }

    static trace(stream: MeshStream, opts: TraceOptions): void {
        const r = stream.r;
        const D = Math.PI / 180;
        const step = (opts.step || 2.4) * D;
        const latMax = (opts.latMax != null ? opts.latMax : 72) * D;
        const latMin = (opts.latMin || 0) * D;
        let lat: number;
        do {
            lat = (r() * 2 - 1) * latMax;
        } while (Math.abs(lat) < latMin);

        let lon = r() * Math.PI * 2;
        const rad = opts.radius;
        const dirs: [number, number][] = [
            [1, 0], [1, 1], [0, 1], [-1, 1],
            [-1, 0], [-1, -1], [0, -1], [1, -1]
        ];
        let d = (r() * 4 | 0) * 2;
        const len = opts.minLen + (r() * (opts.maxLen - opts.minLen) | 0);
        const pts: [number, number, number][] = [MathToolkit.Spherical.toCartesian(lat, lon, rad)];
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
            const nlat = lat + dp * step * k;
            if (Math.abs(nlat) > latMax || Math.abs(nlat) < latMin) {
                d = (d + 4) % 8;
                continue;
            }
            lat = nlat;
            lon += dl * step * k / Math.max(0.2, Math.cos(lat));
            pts.push(MathToolkit.Spherical.toCartesian(lat, lon, rad));
        }

        const birth = r() * 40;
        const period = opts.period * (0.7 + r() * 0.6);
        stream.path(pts, opts.group, 1, birth, period, opts.bright * (0.6 + r() * 0.6));

        if (r() < 0.55) {
            const end = pts[pts.length - 1];
            const [u, v] = MathToolkit.Spherical.orthonormalBasis(end);
            const cr = rad * 0.011;
            const cpts: [number, number, number][] = [];
            for (let a = 0; a <= 8; a++) {
                const t = (a / 8) * Math.PI * 2;
                cpts.push([
                    end[0] + cr * (u[0] * Math.cos(t) + v[0] * Math.sin(t)),
                    end[1] + cr * (u[1] * Math.cos(t) + v[1] * Math.sin(t)),
                    end[2] + cr * (u[2] * Math.cos(t) + v[2] * Math.sin(t))
                ]);
            }
            for (let i = 0; i < 8; i++) {
                stream.segment(cpts[i], cpts[i + 1], 0.999, 0.999, opts.group, 1, birth, period, opts.bright);
            }
        }
    }

    static synthesizeRibbons(layers: OrbLayers, density: number, seed: number): MeshStream {
        const stream = new MeshStream(MathToolkit.createRng(seed));
        const r = stream.r;
        const D = Math.PI / 180;
        const k = Math.max(0.1, density);

        if (layers.inner) {
            for (let i = 0; i < 70 * k; i++) {
                ProceduralSynthesizer.trace(stream, {
                    radius: 0.5 + r() * 0.12,
                    group: 5,
                    minLen: 6,
                    maxLen: 26,
                    period: 9,
                    bright: 0.5,
                    step: 3.2
                });
            }
        }
        if (layers.iris) {
            for (let i = 0; i < 22; i++) {
                ProceduralSynthesizer.ring(stream, {
                    normal: [0, 0, 1],
                    radius: 0.14 + i * 0.024 + r() * 0.008,
                    group: 4,
                    bright: 0.4,
                    fragmented: true,
                    onMin: 20,
                    onMax: 140,
                    offMin: 6,
                    offMax: 40,
                    step: 3
                });
            }
        }
        if (layers.shell) {
            for (let i = 0; i < 240 * k; i++) {
                ProceduralSynthesizer.trace(stream, {
                    radius: 0.98 + r() * 0.05,
                    group: 0,
                    minLen: 5,
                    maxLen: 34,
                    period: 12,
                    bright: 0.5
                });
            }
            ProceduralSynthesizer.ring(stream, {
                normal: [0.15, 1, 0.1],
                radius: 1.0,
                group: 0,
                bright: 0.28,
                fragmented: true,
                onMin: 30,
                onMax: 120,
                offMin: 10,
                offMax: 50
            });
        }
        if (layers.caps) {
            for (let i = 0; i < 170 * k; i++) {
                ProceduralSynthesizer.trace(stream, {
                    radius: 1.24 + r() * 0.06,
                    group: 1,
                    minLen: 6,
                    maxLen: 30,
                    period: 14,
                    bright: 0.48,
                    latMin: 30,
                    latMax: 78
                });
            }
            for (let i = 0; i < 6; i++) {
                ProceduralSynthesizer.ring(stream, {
                    normal: [0, 1, 0],
                    radius: 1.3 + i * 0.012,
                    group: 1,
                    bright: 0.3,
                    fragmented: true,
                    onMin: 15,
                    onMax: 70,
                    offMin: 15,
                    offMax: 60,
                    from: 0,
                    to: Math.PI * 2
                });
            }
        }
        if (layers.band) {
            for (let i = 0; i < 16; i++) {
                const jitter = (r() - 0.5) * 0.06;
                ProceduralSynthesizer.ring(stream, {
                    normal: [jitter, 1, jitter * 0.5],
                    radius: 1.42 + r() * 0.16,
                    group: 2,
                    bright: 0.26,
                    fragmented: true,
                    onMin: 25,
                    onMax: 160,
                    offMin: 4,
                    offMax: 30,
                    step: 2
                });
            }
            for (let i = 0; i < 40 * k; i++) {
                const lon = r() * Math.PI * 2;
                const rad = 1.45 + r() * 0.12;
                const pts: [number, number, number][] = [];
                const len = 4 + (r() * 10 | 0);
                let lat = (r() - 0.5) * 0.08;
                let lo = lon;
                for (let j = 0; j < len; j++) {
                    pts.push(MathToolkit.Spherical.toCartesian(lat, lo, rad));
                    lo += 1.6 * D;
                    if (r() < 0.25) lat += (r() < 0.5 ? 1 : -1) * 1.2 * D;
                }
                stream.path(pts, 2, 1, r() * 30, 6 + r() * 6, 0.5);
            }
        }
        if (layers.streak) {
            for (let i = 0; i < 12; i++) {
                const span = 70 + r() * 40;
                const c = (r() - 0.5) * 14;
                ProceduralSynthesizer.ring(stream, {
                    normal: [1, (r() - 0.5) * 0.04, (r() - 0.5) * 0.04],
                    radius: 0.9 + i * 0.01,
                    group: 3,
                    bright: 0.75,
                    kind: 2,
                    from: (90 - span / 2 + c) * D,
                    to: (90 + span / 2 + c) * D,
                    step: 1.5
                });
            }
        }
        if (layers.arcs) {
            const arcs: [number, number, number][] = [
                [150, 250, 1.55],
                [300, 30, 1.6],
                [200, 290, 1.66],
                [20, 110, 1.5]
            ];
            arcs.forEach(([a0, a1, rad], j) => {
                const from = a0 * D;
                const to = (a1 < a0 ? a1 + 360 : a1) * D;
                for (let i = 0; i < 4; i++) {
                    ProceduralSynthesizer.ring(stream, {
                        normal: [0.08 * j, 0.1, 1],
                        radius: rad + i * 0.018,
                        group: 6,
                        bright: 0.34,
                        fragmented: true,
                        onMin: 14,
                        onMax: 60,
                        offMin: 2,
                        offMax: 9,
                        from,
                        to,
                        step: 2
                    });
                }
            });
        }
        return stream;
    }

    static synthesizeFibonacciLattice(n: number): Float32Array {
        const out = new Float32Array(n * 3);
        const g = Math.PI * (3 - Math.sqrt(5));
        for (let i = 0; i < n; i++) {
            const y = 1 - (i / (n - 1)) * 2;
            const rr = Math.sqrt(Math.max(0, 1 - y * y));
            const t = g * i;
            out[i * 3] = Math.cos(t) * rr;
            out[i * 3 + 1] = y;
            out[i * 3 + 2] = Math.sin(t) * rr;
        }
        return out;
    }
}

/* =========================================================================
 * SECTION 6: GPU RESOURCE ABSTRACTIONS (PROGRAM & VAO)
 * ========================================================================= */

export class GPUProgram {
    public readonly gl: WebGL2RenderingContext;
    public readonly handle: WebGLProgram;
    private readonly uniformCache: Map<string, WebGLUniformLocation | null>;

    constructor(gl: WebGL2RenderingContext, vsSource: string, fsSource: string) {
        this.gl = gl;
        this.handle = this._compileAndLink(vsSource, fsSource);
        this.uniformCache = new Map();
    }

    private _compileAndLink(vsSource: string, fsSource: string): WebGLProgram {
        const gl = this.gl;
        const compile = (type: number, src: string): WebGLShader => {
            const s = gl.createShader(type);
            if (!s) throw new Error('Failed to create WebGL shader');
            gl.shaderSource(s, src);
            gl.compileShader(s);
            if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
                const info = gl.getShaderInfoLog(s) || 'Shader compilation failed';
                gl.deleteShader(s);
                throw new Error(info);
            }
            return s;
        };

        const vs = compile(gl.VERTEX_SHADER, vsSource);
        const fs = compile(gl.FRAGMENT_SHADER, fsSource);
        const p = gl.createProgram();
        if (!p) throw new Error('Failed to create WebGL program');

        gl.attachShader(p, vs);
        gl.attachShader(p, fs);
        gl.linkProgram(p);

        // Flag shaders for deletion once program is detached/deleted
        gl.deleteShader(vs);
        gl.deleteShader(fs);

        if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
            const info = gl.getProgramInfoLog(p) || 'Program link failed';
            gl.deleteProgram(p);
            throw new Error(info);
        }
        return p;
    }

    use(): void {
        this.gl.useProgram(this.handle);
    }

    loc(name: string): WebGLUniformLocation | null {
        if (!this.uniformCache.has(name)) {
            let l = this.gl.getUniformLocation(this.handle, name);
            if (l === null && !name.endsWith('[0]')) {
                l = this.gl.getUniformLocation(this.handle, name + '[0]');
            }
            this.uniformCache.set(name, l);
        }
        return this.uniformCache.get(name) ?? null;
    }

    setMat4(name: string, mat: Float32List): void {
        const location = this.loc(name);
        if (location !== null) {
            this.gl.uniformMatrix4fv(location, false, mat);
        }
    }

    setMat3Array(name: string, data: Float32List): void {
        const location = this.loc(name);
        if (location !== null) {
            this.gl.uniformMatrix3fv(location, false, data);
        }
    }

    setVec2(name: string, x: number, y: number): void {
        const location = this.loc(name);
        if (location !== null) {
            this.gl.uniform2f(location, x, y);
        }
    }

    setVec3(name: string, v: Float32List): void {
        const location = this.loc(name);
        if (location !== null) {
            this.gl.uniform3fv(location, v);
        }
    }

    setFloat(name: string, v: number): void {
        const location = this.loc(name);
        if (location !== null) {
            this.gl.uniform1f(location, v);
        }
    }

    delete(): void {
        this.gl.deleteProgram(this.handle);
        this.uniformCache.clear();
    }
}

/* =========================================================================
 * SECTION 7: KINEMATICS & MOTION MODEL
 * ========================================================================= */

export class KinematicsModel {
    public time: number;
    public flow: number;
    public speedNow: number;
    public gainNow: number;
    public level: number;
    public levelSet: number;
    public levelStamp: number;
    public pointer: [number, number];
    public tilt: [number, number];
    public scale: number;
    public gain: number;
    public lastTimestamp: number;

    constructor() {
        this.time = 0;
        this.flow = 0;
        this.speedNow = 1;
        this.gainNow = 1;
        this.level = 0;
        this.levelSet = 0;
        this.levelStamp = 0;
        this.pointer = [0, 0];
        this.tilt = [0, 0];
        this.scale = 1;
        this.gain = 1;
        this.lastTimestamp = typeof performance !== 'undefined' ? performance.now() : 0;
    }

    setPointer(x: number, y: number): void {
        this.pointer[0] = x;
        this.pointer[1] = y;
    }

    setAudioLevel(val: number): void {
        this.levelSet = Math.max(0, Math.min(1, +val || 0));
        this.levelStamp = typeof performance !== 'undefined' ? performance.now() : Date.now();
    }

    update(config: Required<HoloOrbOptions>, now: number): Float32Array {
        const dt = Math.min(0.05, (now - this.lastTimestamp) / 1000);
        this.lastTimestamp = now;

        const st = config.state;
        const targetSpeed = (st === 'thinking' ? 2.6 : st === 'speaking' ? 1.5 : 1) * config.speed;
        this.speedNow += (targetSpeed - this.speedNow) * Math.min(1, dt * 3);
        this.time += dt * config.speed;
        this.flow += dt * this.speedNow;

        let lvl = 0;
        if (st === 'speaking') {
            const fresh = this.levelStamp && (now - this.levelStamp) < 400;
            lvl = fresh
                ? this.levelSet
                : Math.max(0, Math.sin(this.time * 9.1) * 0.5 + Math.sin(this.time * 13.7) * 0.35 + Math.sin(this.time * 3.3) * 0.3);
        }
        this.level += (lvl - this.level) * Math.min(1, dt * 14);

        const targetGain = (st === 'thinking' ? 1.25 : 1) + this.level * 0.7;
        this.gainNow += (targetGain - this.gainNow) * Math.min(1, dt * 6);

        this.tilt[0] += (this.pointer[0] - this.tilt[0]) * Math.min(1, dt * 2.5);
        this.tilt[1] += (this.pointer[1] - this.tilt[1]) * Math.min(1, dt * 2.5);

        this.scale = 1 + this.level * 0.045;
        this.gain = this.gainNow * config.brightness;

        return this.computeRotationMatrices(config.autoRotate);
    }

    computeRotationMatrices(autoRotateEnabled?: boolean): Float32Array {
        const t = this.time;
        const auto = autoRotateEnabled ? t * 0.06 : 0;
        const Mat3 = MathToolkit.Mat3;

        const G = Mat3.chain(
            Mat3.rotateX(this.tilt[1] * 0.35 + 0.12),
            Mat3.rotateY(this.tilt[0] * 0.45 + auto)
        );

        const R = [
            Mat3.multiply(G, Mat3.rotateY(t * 0.1)),
            Mat3.multiply(G, Mat3.chain(Mat3.rotateX(0.22), Mat3.rotateY(-t * 0.07))),
            Mat3.multiply(G, Mat3.chain(Mat3.rotateZ(-0.07), Mat3.rotateX(0.1), Mat3.rotateY(t * 0.32))),
            Mat3.chain(Mat3.rotateX(this.tilt[1] * 0.2), Mat3.rotateY(this.tilt[0] * 0.2), Mat3.rotateZ(0.55), Mat3.rotateY(0.1), Mat3.rotateX(t * 0.3)),
            Mat3.chain(Mat3.rotateX(this.tilt[1] * 0.15), Mat3.rotateY(this.tilt[0] * 0.15), Mat3.rotateZ(t * 0.12)),
            Mat3.multiply(G, Mat3.chain(Mat3.rotateY(-t * 0.18), Mat3.rotateX(t * 0.05))),
            Mat3.chain(Mat3.rotateX(this.tilt[1] * 0.25), Mat3.rotateY(this.tilt[0] * 0.25), Mat3.rotateZ(-t * 0.03)),
            Mat3.multiply(G, Mat3.rotateY(t * 0.2))
        ];

        const out = new Float32Array(9 * CoreConfig.ROTATION_GROUPS);
        R.forEach((m, i) => out.set(m, i * 9));
        return out;
    }
}

/* =========================================================================
 * SECTION 8: GPU RENDER PASSES
 * ========================================================================= */

export class RibbonRenderPass {
    public readonly gl: WebGL2RenderingContext;
    public readonly program: GPUProgram;
    public count: number;
    public readonly vao: WebGLVertexArrayObject | null;
    public readonly cornerBuf: WebGLBuffer | null;
    public readonly instBuf: WebGLBuffer | null;
    private capacity: number = 0;

    constructor(gl: WebGL2RenderingContext) {
        this.gl = gl;
        this.program = new GPUProgram(gl, ShaderSources.LINE_VS, ShaderSources.LINE_FS);
        this.count = 0;

        this.vao = gl.createVertexArray();
        gl.bindVertexArray(this.vao);

        // Quad Corner Attrib (Attrib 0)
        this.cornerBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.cornerBuf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, -1, 1, -1, 0, 1, 1, 1]), gl.STATIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

        // Instanced Attribs (Attribs 1, 2, 3, 4) - pre-allocated with DYNAMIC_DRAW to prevent D3D11 input layout churn
        this.instBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.instBuf);
        this.capacity = 1048576; // Pre-allocate 1MB fixed buffer with DYNAMIC_DRAW to prevent D3D11 input layout churn
        gl.bufferData(gl.ARRAY_BUFFER, this.capacity, gl.DYNAMIC_DRAW);

        const stride = 14 * 4;
        const attribs: [number, number, number][] = [
            [1, 3, 0],
            [2, 3, 12],
            [3, 4, 24],
            [4, 4, 40]
        ];
        attribs.forEach(([loc, size, off]) => {
            gl.enableVertexAttribArray(loc);
            gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, off);
            gl.vertexAttribDivisor(loc, 1);
        });

        gl.bindVertexArray(null);
    }

    upload(stream: MeshStream): void {
        const gl = this.gl;
        this.count = stream.count;
        if (!this.count || !stream.data || !stream.data.length) return;

        const data = stream.data instanceof Float32Array ? stream.data : new Float32Array(stream.data);
        gl.bindVertexArray(this.vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.instBuf);

        if (data.byteLength > this.capacity) {
            this.capacity = Math.max(data.byteLength * 1.5, 1048576);
            gl.bufferData(gl.ARRAY_BUFFER, this.capacity, gl.DYNAMIC_DRAW);

            const stride = 14 * 4;
            const attribs: [number, number, number][] = [
                [1, 3, 0],
                [2, 3, 12],
                [3, 4, 24],
                [4, 4, 40]
            ];
            attribs.forEach(([loc, size, off]) => {
                gl.enableVertexAttribArray(loc);
                gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, off);
                gl.vertexAttribDivisor(loc, 1);
            });
        }

        gl.bufferSubData(gl.ARRAY_BUFFER, 0, data);
        gl.bindVertexArray(null);
    }

    render(
        device: WebGLDevice,
        kinematics: KinematicsModel,
        rotations: Float32Array,
        colors: OrbColors,
        glow: number
    ): void {
        if (!this.count) return;
        const gl = this.gl;
        const p = this.program;

        p.use();
        gl.bindVertexArray(this.vao);

        p.setMat4('uProj', device.proj);
        p.setMat4('uView', device.view);
        p.setMat3Array('uRot', rotations);
        p.setVec2('uRes', device.width, device.height);
        p.setFloat('uDpr', device.dpr);
        p.setFloat('uTime', kinematics.time);
        p.setFloat('uFlow', kinematics.flow);
        p.setFloat('uScale', kinematics.scale);
        p.setFloat('uCamDist', device.camDist);
        p.setVec3('uColor', colors.color);
        p.setVec3('uHot', colors.hot);
        p.setFloat('uGlow', glow);
        p.setFloat('uGain', kinematics.gain);

        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.count);
        gl.bindVertexArray(null);
    }

    destroy(): void {
        const gl = this.gl;
        if (this.vao) gl.deleteVertexArray(this.vao);
        if (this.cornerBuf) gl.deleteBuffer(this.cornerBuf);
        if (this.instBuf) gl.deleteBuffer(this.instBuf);
        this.program.delete();
    }
}

export class PointCoreRenderPass {
    public readonly gl: WebGL2RenderingContext;
    public readonly program: GPUProgram;
    public count: number;
    public readonly vao: WebGLVertexArrayObject | null;
    public readonly buf: WebGLBuffer | null;
    private capacity: number = 0;

    constructor(gl: WebGL2RenderingContext) {
        this.gl = gl;
        this.program = new GPUProgram(
            gl,
            ShaderSources.buildPointVs(ShaderSources.NOISE),
            ShaderSources.POINT_FS
        );
        this.count = 0;

        this.vao = gl.createVertexArray();
        gl.bindVertexArray(this.vao);

        this.buf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);
        this.capacity = 1048576; // Pre-allocate 1MB with DYNAMIC_DRAW to prevent D3D11 input layout churn
        gl.bufferData(gl.ARRAY_BUFFER, this.capacity, gl.DYNAMIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);

        gl.bindVertexArray(null);
    }

    upload(pointData: Float32Array | null, count: number): void {
        const gl = this.gl;
        this.count = count;
        if (!count || !pointData || !pointData.length) return;

        gl.bindVertexArray(this.vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);

        if (pointData.byteLength > this.capacity) {
            this.capacity = Math.max(pointData.byteLength * 1.5, 1048576);
            gl.bufferData(gl.ARRAY_BUFFER, this.capacity, gl.DYNAMIC_DRAW);
            gl.enableVertexAttribArray(0);
            gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
        }

        gl.bufferSubData(gl.ARRAY_BUFFER, 0, pointData);
        gl.bindVertexArray(null);
    }

    render(
        device: WebGLDevice,
        kinematics: KinematicsModel,
        rotations: Float32Array,
        colors: OrbColors,
        coreRadius: number
    ): void {
        if (!this.count) return;
        const gl = this.gl;
        const p = this.program;

        p.use();
        gl.bindVertexArray(this.vao);

        p.setMat4('uProj', device.proj);
        p.setMat4('uView', device.view);
        p.setMat3Array('uRot', rotations);
        p.setFloat('uTime', kinematics.flow * 0.6);
        p.setFloat('uRadius', coreRadius);
        p.setFloat('uSizeMin', 0.004);
        p.setFloat('uSizeMax', 0.03);
        p.setFloat('uResY', device.height);
        p.setFloat('uScale', kinematics.scale);
        p.setFloat('uCamDist', device.camDist);
        p.setVec3('uCore', colors.core);
        p.setVec3('uHot', colors.hot);
        p.setFloat('uGain', 0.42 * kinematics.gain);

        gl.drawArrays(gl.POINTS, 0, this.count);
        gl.bindVertexArray(null);
    }

    destroy(): void {
        const gl = this.gl;
        if (this.vao) gl.deleteVertexArray(this.vao);
        if (this.buf) gl.deleteBuffer(this.buf);
        this.program.delete();
    }
}

/* =========================================================================
 * SECTION 9: WEBGL DEVICE & VIEWPORT MANAGER
 * ========================================================================= */

export class WebGLDevice {
    public readonly host: HTMLElement;
    public readonly canvas: HTMLCanvasElement;
    public readonly gl: WebGL2RenderingContext | null;

    public width: number;
    public height: number;
    public dpr: number;
    public aspect: number;
    public camDist: number;
    public proj: number[];
    public view: number[];

    constructor(hostElement: HTMLElement, maxDpr: number) {
        this.host = hostElement;
        this.canvas = document.createElement('canvas');
        this.canvas.className = 'ho-canvas';
        this.canvas.setAttribute('aria-hidden', 'true');
        this.host.appendChild(this.canvas);

        this.gl = this.canvas.getContext('webgl2', {
            alpha: true,
            premultipliedAlpha: true,
            antialias: false,
            powerPreference: 'high-performance',
            failIfMajorPerformanceCaveat: false,
        });

        this.canvas.addEventListener('webglcontextlost', (e: Event) => {
            e.preventDefault();
            console.warn('[HoloOrb] webglcontextlost caught. Preventing context destruction.');
        }, false);

        this.width = 1;
        this.height = 1;
        this.dpr = 1;
        this.aspect = 1;
        this.camDist = 1;
        this.proj = MathToolkit.computePerspective(CoreConfig.DEFAULT_FOV, 1, 0.1, 100);
        this.view = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, -1, 1];

        if (this.gl) {
            this.resize(maxDpr);
        }
    }

    resize(maxDpr: number): void {
        const w = Math.max(1, this.host.clientWidth);
        const h = Math.max(1, this.host.clientHeight);
        const rawDpr = typeof window !== 'undefined' ? (window.devicePixelRatio || 1) : 1;
        this.dpr = Math.min(rawDpr, maxDpr);
        this.width = Math.round(w * this.dpr);
        this.height = Math.round(h * this.dpr);
        this.canvas.width = this.width;
        this.canvas.height = this.height;
        this.aspect = w / h;

        const fov = CoreConfig.DEFAULT_FOV;
        this.camDist = CoreConfig.BASE_CAMERA_OFFSET / Math.tan(fov / 2) / Math.min(1, this.aspect);
        this.proj = MathToolkit.computePerspective(fov, this.aspect, 0.1, 100);
        this.view = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, -this.camDist, 1];
    }

    prepareFrame(): void {
        const gl = this.gl;
        if (!gl) return;
        gl.viewport(0, 0, this.width, this.height);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.disable(gl.DEPTH_TEST);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE);
    }

    teardown(): void {
        this.canvas.remove();
    }
}

/* =========================================================================
 * SECTION 10: STYLESHEET REGISTRY
 * ========================================================================= */

export const StyleRegistry = {
    injected: false,
    inject(): void {
        if (this.injected || typeof document === 'undefined') return;
        this.injected = true;
        const style = document.createElement('style');
        style.id = 'holo-orb-remastered-style';
        style.textContent = `
.ho-canvas{position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none}
.ho-fallback{background:radial-gradient(circle at 50% 50%,rgba(255,140,60,.35),rgba(255,140,60,0) 45%)}
`;
        document.head.appendChild(style);
    }
};

/* =========================================================================
 * SECTION 11: HOLO ORB REMASTERED (MAIN FACADE & ENGINE CONTROLLER)
 * ========================================================================= */

export class HoloOrbRemastered {
    static readonly VERSION = CoreConfig.VERSION;
    static readonly PRESETS = CoreConfig.PRESETS;
    static readonly PALETTES = CoreConfig.PALETTES;
    static init: () => void;

    public options: Required<HoloOrbOptions>;
    public host: HTMLElement;
    public device: WebGLDevice;
    public ribbonPass!: RibbonRenderPass;
    public pointPass!: PointCoreRenderPass;
    public kinematics: KinematicsModel;
    public visible: boolean;
    public ok: boolean;
    public layers!: Required<OrbLayers>;
    public colors!: OrbColors;

    private readonly _handlePointer: (e: PointerEvent) => void;
    private readonly resizeObserver?: ResizeObserver;
    private readonly intersectionObserver?: IntersectionObserver;
    private rafHandle: number;

    constructor(options?: HoloOrbOptions) {
        StyleRegistry.inject();
        this.options = Object.assign({}, CoreConfig.DEFAULTS, options || {}) as Required<HoloOrbOptions>;

        // Resolve mounting container
        const containerRef = this.options.container;
        let resolvedHost: HTMLElement | null = null;
        if (typeof containerRef === 'string') {
            resolvedHost = document.querySelector<HTMLElement>(containerRef);
        } else if (containerRef instanceof HTMLElement) {
            resolvedHost = containerRef;
        }

        if (!resolvedHost) {
            resolvedHost = document.createElement('div');
            resolvedHost.style.height = '520px';
            document.body.appendChild(resolvedHost);
        }
        this.host = resolvedHost;
        this.host.classList.add('ho-host');
        if (getComputedStyle(this.host).position === 'static') {
            this.host.style.position = 'relative';
        }

        // Initialize WebGL Device
        this.device = new WebGLDevice(this.host, this.options.maxDpr);
        if (!this.device.gl) {
            this.host.classList.add('ho-fallback');
            this.ok = false;
            this.kinematics = new KinematicsModel();
            this.visible = false;
            this._handlePointer = () => {};
            this.rafHandle = 0;
            return;
        }

        // Build Render Passes
        try {
            this.ribbonPass = new RibbonRenderPass(this.device.gl);
            this.pointPass = new PointCoreRenderPass(this.device.gl);
        } catch (err) {
            console.error('[HoloOrbRemastered] Shader compilation error:', err);
            this.host.classList.add('ho-fallback');
            this.ok = false;
            this.kinematics = new KinematicsModel();
            this.visible = false;
            this._handlePointer = () => {};
            this.rafHandle = 0;
            return;
        }

        // Motion & Kinematics Model
        this.kinematics = new KinematicsModel();
        this.visible = true;
        this.ok = true;

        this.applyLook();
        this.rebuild();

        // Setup pointer interaction
        this._handlePointer = (e: PointerEvent) => {
            const b = this.host.getBoundingClientRect();
            const px = ((e.clientX - b.left) / b.width - 0.5) * 2;
            const py = ((e.clientY - b.top) / b.height - 0.5) * 2;
            this.kinematics.setPointer(px, py);
        };

        if (this.options.interactive && typeof window !== 'undefined') {
            window.addEventListener('pointermove', this._handlePointer, { passive: true });
        }

        // Observers
        if (typeof ResizeObserver !== 'undefined') {
            this.resizeObserver = new ResizeObserver(() => this.resize());
            this.resizeObserver.observe(this.host);
        }

        if (typeof IntersectionObserver !== 'undefined') {
            this.intersectionObserver = new IntersectionObserver(([entry]) => {
                this.visible = !!(entry && entry.isIntersecting);
            });
            this.intersectionObserver.observe(this.host);
        }

        this.resize();

        // Main rendering loop
        this._animate = this._animate.bind(this);
        this.rafHandle = requestAnimationFrame(this._animate);
    }

    applyLook(): void {
        const preset = CoreConfig.PRESETS[this.options.preset] || CoreConfig.PRESETS.jarvis;
        const pal = CoreConfig.PALETTES[this.options.palette || preset.palette] || CoreConfig.PALETTES.ember;
        this.layers = Object.assign({}, preset.layers, this.options.layers || {}) as Required<OrbLayers>;

        const parseColor = MathToolkit.ColorParser.parse;
        this.colors = {
            color: parseColor(this.options.color || pal.color),
            hot: parseColor(this.options.hot || pal.hot),
            core: parseColor(this.options.coreColor || pal.core)
        };
    }

    rebuild(): void {
        if (!this.ok) return;

        const ribbonStream = ProceduralSynthesizer.synthesizeRibbons(
            this.layers,
            this.options.density,
            this.options.seed
        );
        this.ribbonPass.upload(ribbonStream);

        const n = Math.round(14000 * Math.max(0.2, this.options.density));
        if (this.layers.core) {
            const pointData = ProceduralSynthesizer.synthesizeFibonacciLattice(n);
            this.pointPass.upload(pointData, n);
        } else {
            this.pointPass.upload(null, 0);
        }
    }

    resize(): void {
        if (!this.ok) return;
        this.device.resize(this.options.maxDpr);
    }

    set(newOpts?: Partial<HoloOrbOptions>): this {
        if (!newOpts) return this;
        const requiresRebuild = (['preset', 'layers', 'density', 'seed'] as (keyof HoloOrbOptions)[]).some(
            k => k in newOpts
        );

        if (newOpts.layers) {
            this.options.layers = Object.assign({}, this.layers, newOpts.layers);
        }
        if ('palette' in newOpts && !('color' in newOpts)) {
            this.options.color = null;
            this.options.hot = null;
            this.options.coreColor = null;
        }

        Object.assign(this.options, newOpts);
        if (!this.ok) return this;

        const requiresLook = (['preset', 'palette', 'color', 'hot', 'coreColor', 'layers'] as (keyof HoloOrbOptions)[]).some(
            k => k in newOpts
        );
        if (requiresLook) {
            this.applyLook();
        }
        if (requiresRebuild) this.rebuild();
        if ('maxDpr' in newOpts) this.resize();

        if ('interactive' in newOpts && typeof window !== 'undefined') {
            window.removeEventListener('pointermove', this._handlePointer);
            if (this.options.interactive) {
                window.addEventListener('pointermove', this._handlePointer, { passive: true });
            }
        }
        return this;
    }

    setState(stateName: OrbState): this {
        this.options.state = stateName;
        return this;
    }

    setLevel(levelValue: number): this {
        this.kinematics.setAudioLevel(levelValue);
        return this;
    }

    private _animate(now: DOMHighResTimeStamp): void {
        this.rafHandle = requestAnimationFrame(this._animate);
        if (!this.visible || (typeof document !== 'undefined' && document.hidden)) return;

        const rotations = this.kinematics.update(this.options, now);

        this.device.prepareFrame();

        // Pass 1: Central Fibonacci Particle Cloud
        this.pointPass.render(
            this.device,
            this.kinematics,
            rotations,
            this.colors,
            this.options.coreRadius
        );

        // Pass 2: Procedural Ribbon Traces
        this.ribbonPass.render(
            this.device,
            this.kinematics,
            rotations,
            this.colors,
            this.options.glow
        );
    }

    destroy(): void {
        cancelAnimationFrame(this.rafHandle);
        if (this.resizeObserver) this.resizeObserver.disconnect();
        if (this.intersectionObserver) this.intersectionObserver.disconnect();
        if (typeof window !== 'undefined') {
            window.removeEventListener('pointermove', this._handlePointer);
        }
        if (this.ribbonPass) this.ribbonPass.destroy();
        if (this.pointPass) this.pointPass.destroy();
        this.device.teardown();
        this.host.classList.remove('ho-host', 'ho-fallback');
    }

    // Mirror legacy getters for full transparency
    get o(): Required<HoloOrbOptions> {
        return this.options;
    }

    get dpr(): number {
        return this.device.dpr;
    }

    get aspect(): number {
        return this.device.aspect;
    }

    get camDist(): number {
        return this.device.camDist;
    }

    get proj(): number[] {
        return this.device.proj;
    }

    get view(): number[] {
        return this.device.view;
    }
}

/* =========================================================================
 * SECTION 12: DATA ATTRIBUTE AUTO-INITIALIZATION & RUNTIME BINDING
 * ========================================================================= */

export function readDataAttributes(element: HTMLElement): Partial<HoloOrbOptions> {
    const dataset = element.dataset;
    const config: Record<string, string | number> = {};
    const mapping: Record<string, keyof HoloOrbOptions> = {
        holoOrbPreset: 'preset',
        holoOrbPalette: 'palette',
        holoOrbColor: 'color',
        holoOrbDensity: 'density',
        holoOrbGlow: 'glow',
        holoOrbSpeed: 'speed',
        holoOrbSeed: 'seed',
        holoOrbBrightness: 'brightness'
    };

    (Object.keys(mapping) as string[]).forEach(attr => {
        if (dataset[attr] == null) return;
        const val = dataset[attr] as string;
        const key = mapping[attr] as string;
        config[key] = val !== '' && !Number.isNaN(Number(val)) ? +val : val;
    });

    return config as Partial<HoloOrbOptions>;
}

export function autoInitialize(): void {
    if (typeof document === 'undefined') return;
    document.querySelectorAll<HTMLElement>('[data-holo-orb-remastered]').forEach(el => {
        if ((el as HTMLElement & { __holoOrbRemastered?: HoloOrbRemastered }).__holoOrbRemastered) return;
        (el as HTMLElement & { __holoOrbRemastered?: HoloOrbRemastered }).__holoOrbRemastered = new HoloOrbRemastered(
            Object.assign({ container: el }, readDataAttributes(el))
        );
    });
}

HoloOrbRemastered.init = autoInitialize;

/* =========================================================================
 * SECTION 13: GLOBAL AMBIENT DECLARATIONS & AUTO-BOOT
 * ========================================================================= */

declare global {
    interface Window {
        HoloOrbRemastered?: typeof HoloOrbRemastered;
    }
    interface HTMLElement {
        __holoOrbRemastered?: HoloOrbRemastered;
    }
}

if (typeof window !== 'undefined') {
    window.HoloOrbRemastered = HoloOrbRemastered;
}

if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', autoInitialize);
    } else {
        autoInitialize();
    }
}

export default HoloOrbRemastered;
