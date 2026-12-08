import {
  clamp,
  latLonToMercatorNorm,
  latLonToVec3,
  vec3Cross,
  vec3Normalize,
  vec3Sub,
  type Vec3,
} from "../core/math.js";
import { loadShaderProgram } from "../core/shader_loader.js";
import type { GlobeMode } from "../core/types.js";

export interface FlightEntity {
  hex: string;
  callsign: string;
  lat: number;
  lon: number;
  alt_ft: number;
  alt_km: number;
  speed_kts: number;
  track_deg: number;
  type: string;
}

export interface FlightAirport {
  iata: string;
  name: string;
  city: string;
  country: string;
  lat: number;
  lon: number;
}

export interface FlightRouteInfo {
  callsign: string;
  airline: string;
  origin: FlightAirport;
  destination: FlightAirport;
}

export interface HazardEntity {
  id: string;
  category: "earthquake" | "wildfire" | "cyclone" | "volcano";
  title: string;
  place: string;
  mag: number;
  depth_km?: number;
  lon: number;
  lat: number;
  time_utc: string;
}

export interface SavedPlaceEntity {
  id: string;
  name: string;
  lat: number;
  lon: number;
  zoom: number;
}

export interface PlottedPointEntity {
  id: string;
  label: string;
  lat: number;
  lon: number;
  createdAt: number;
}

export type OverlayPickResult =
  | { kind: "flight"; item: FlightEntity }
  | { kind: "hazard"; item: HazardEntity }
  | { kind: "place"; item: SavedPlaceEntity }
  | { kind: "point"; item: PlottedPointEntity };

const TILE_SIZE = 256;

function projectToScreen(
  p: Vec3,
  viewProj: Float32Array<ArrayBufferLike>,
  viewportW: number,
  viewportH: number
): { x: number; y: number } | null {
  const x = viewProj[0] * p[0] + viewProj[4] * p[1] + viewProj[8] * p[2] + viewProj[12];
  const y = viewProj[1] * p[0] + viewProj[5] * p[1] + viewProj[9] * p[2] + viewProj[13];
  const z = viewProj[2] * p[0] + viewProj[6] * p[1] + viewProj[10] * p[2] + viewProj[14];
  const w = viewProj[3] * p[0] + viewProj[7] * p[1] + viewProj[11] * p[2] + viewProj[15];
  if (w <= 1e-5) return null;
  const ndcZ = z / w;
  if (ndcZ < -1 || ndcZ > 1) return null;
  return {
    x: ((x / w) * 0.5 + 0.5) * viewportW,
    y: (0.5 - (y / w) * 0.5) * viewportH,
  };
}

function isOccludedByGlobe(p: Vec3, camPos: Vec3): boolean {
  const dir = vec3Sub(p, camPos);
  const segLen = Math.hypot(dir[0], dir[1], dir[2]);
  if (segLen < 1e-5) return false;
  const invLen = 1 / segLen;
  const dx = dir[0] * invLen;
  const dy = dir[1] * invLen;
  const dz = dir[2] * invLen;
  const t = -(camPos[0] * dx + camPos[1] * dy + camPos[2] * dz);
  if (t <= 0 || t >= segLen) return false;
  const cx = camPos[0] + dx * t;
  const cy = camPos[1] + dy * t;
  const cz = camPos[2] + dz * t;
  return cx * cx + cy * cy + cz * cz < 0.985;
}

function pushTri(out: number[], a: Vec3, b: Vec3, c: Vec3): void {
  out.push(a[0], a[1], a[2], 0, b[0], b[1], b[2], 0, c[0], c[1], c[2], 0);
}

function pushRing3D(
  out: number[],
  center: Vec3,
  right: Vec3,
  forward: Vec3,
  rInner: number,
  rOuter: number,
  segments = 20
): void {
  for (let i = 0; i < segments; i++) {
    const a0 = (i / segments) * Math.PI * 2;
    const a1 = ((i + 1) / segments) * Math.PI * 2;
    const c0 = Math.cos(a0), s0 = Math.sin(a0);
    const c1 = Math.cos(a1), s1 = Math.sin(a1);
    const pt = (c: number, s: number, rad: number): Vec3 => [
      center[0] + (right[0] * c + forward[0] * s) * rad,
      center[1] + (right[1] * c + forward[1] * s) * rad,
      center[2] + (right[2] * c + forward[2] * s) * rad,
    ];
    const i0 = pt(c0, s0, rInner);
    const o0 = pt(c0, s0, rOuter);
    const o1 = pt(c1, s1, rOuter);
    const i1 = pt(c1, s1, rInner);
    pushTri(out, i0, o0, o1);
    pushTri(out, i0, o1, i1);
  }
}

export class OverlayRenderer {
  private gl: WebGL2RenderingContext;
  private program!: WebGLProgram;
  private vao!: WebGLVertexArrayObject;
  private vbo!: WebGLBuffer;
  private uVP: WebGLUniformLocation | null = null;
  private uUse2D: WebGLUniformLocation | null = null;
  private uColor: WebGLUniformLocation | null = null;
  private uIsRibbon: WebGLUniformLocation | null = null;
  private uGlowBoost: WebGLUniformLocation | null = null;
  private ready = false;
  private readonly maxFloats = 65536 * 4;

  constructor(gl: WebGL2RenderingContext) {
    this.gl = gl;
  }

  public async init(): Promise<void> {
    const gl = this.gl;
    this.program = await loadShaderProgram(
      gl,
      "/shaders/satellite.vert.glsl",
      "/shaders/satellite.frag.glsl"
    );
    this.vao = gl.createVertexArray()!;
    this.vbo = gl.createBuffer()!;
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
    gl.bufferData(gl.ARRAY_BUFFER, this.maxFloats * 4, gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 16, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 16, 12);
    gl.bindVertexArray(null);

    this.uVP = gl.getUniformLocation(this.program, "uViewProj");
    this.uUse2D = gl.getUniformLocation(this.program, "uUse2D");
    this.uColor = gl.getUniformLocation(this.program, "uColor");
    this.uIsRibbon = gl.getUniformLocation(this.program, "uIsRibbon");
    this.uGlowBoost = gl.getUniformLocation(this.program, "uGlowBoost");
    this.ready = true;
  }

  private drawTris(data: number[], r: number, g: number, b: number, a: number): void {
    if (data.length === 0) return;
    const gl = this.gl;
    const arr = new Float32Array(data.length > this.maxFloats ? data.slice(0, this.maxFloats) : data);
    gl.uniform4f(this.uColor, r, g, b, a);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, arr);
    gl.drawArrays(gl.TRIANGLES, 0, Math.floor(arr.length / 4));
  }

  private surfaceBasis(pos: Vec3): { up: Vec3; east: Vec3; north: Vec3 } {
    const up = vec3Normalize(pos);
    let east = vec3Cross([0, 1, 0], up);
    if (Math.hypot(east[0], east[1], east[2]) < 1e-4) {
      east = [1, 0, 0];
    } else {
      east = vec3Normalize(east);
    }
    const north = vec3Normalize(vec3Cross(up, east));
    return { up, east, north };
  }

  public render3D(opts: {
    viewProj: Float32Array<ArrayBufferLike>;
    camPos: Vec3;
    time: number;
    flights: FlightEntity[];
    hazards: HazardEntity[];
    places: SavedPlaceEntity[];
    plottedPoints?: PlottedPointEntity[];
    focusedFlightHex: string | null;
    selectedFlightRoute?: FlightRouteInfo | null;
  }): void {
    if (!this.ready) return;
    const plottedPoints = opts.plottedPoints ?? [];
    if (!opts.flights.length && !opts.hazards.length && !opts.places.length && !plottedPoints.length && !opts.selectedFlightRoute) return;
    const gl = this.gl;
    const camDist = Math.hypot(opts.camPos[0], opts.camPos[1], opts.camPos[2]);
    const scale = clamp(camDist * 0.011, 0.004, 0.028);

    gl.enable(gl.DEPTH_TEST);
    gl.depthMask(false);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(this.program);
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
    gl.uniformMatrix4fv(this.uVP, false, opts.viewProj);
    gl.uniform1f(this.uUse2D, 0.0);
    gl.uniform1f(this.uIsRibbon, 0.0);
    gl.uniform1f(this.uGlowBoost, 1.0);

    // 1. Saved Place Markers (crisp pinpoint diamond + subtle ring)
    if (opts.places.length) {
      const pins: number[] = [];
      const pulse = 0.75 + 0.25 * Math.sin(opts.time * 2.5);
      const pinScale = clamp(camDist * 0.0042, 0.0022, 0.010);
      for (const pl of opts.places) {
        const pos = latLonToVec3(pl.lat, pl.lon, 1.006);
        const { east, north } = this.surfaceBasis(pos);
        const s = pinScale;
        const pN: Vec3 = [pos[0] + north[0] * s, pos[1] + north[1] * s, pos[2] + north[2] * s];
        const pS: Vec3 = [pos[0] - north[0] * s, pos[1] - north[1] * s, pos[2] - north[2] * s];
        const pE: Vec3 = [pos[0] + east[0] * s, pos[1] + east[1] * s, pos[2] + east[2] * s];
        const pW: Vec3 = [pos[0] - east[0] * s, pos[1] - east[1] * s, pos[2] - east[2] * s];
        pushTri(pins, pN, pE, pS);
        pushTri(pins, pN, pS, pW);
        pushRing3D(pins, pos, east, north, s * 1.15, s * (1.35 + 0.15 * pulse), 16);
      }
      this.drawTris(pins, 0.16, 0.96, 0.72, 0.95);
    }

    // 1b. Plotted Client / Target Points (crisp pinpoint + expanding concentric wave ripples)
    if (plottedPoints.length) {
      const cores: number[] = [];
      const waves: number[] = [];
      const ptScale = clamp(camDist * 0.0055, 0.0028, 0.014);
      for (let i = 0; i < plottedPoints.length; i++) {
        const pt = plottedPoints[i];
        const pos = latLonToVec3(pt.lat, pt.lon, 1.007);
        const { east, north } = this.surfaceBasis(pos);
        const s = ptScale;
        const pN: Vec3 = [pos[0] + north[0] * s, pos[1] + north[1] * s, pos[2] + north[2] * s];
        const pS: Vec3 = [pos[0] - north[0] * s, pos[1] - north[1] * s, pos[2] - north[2] * s];
        const pE: Vec3 = [pos[0] + east[0] * s, pos[1] + east[1] * s, pos[2] + east[2] * s];
        const pW: Vec3 = [pos[0] - east[0] * s, pos[1] - east[1] * s, pos[2] - east[2] * s];
        pushTri(cores, pN, pE, pS);
        pushTri(cores, pN, pS, pW);

        const phase1 = (opts.time * 0.85 + i * 0.25) % 1.0;
        const phase2 = (opts.time * 0.85 + i * 0.25 + 0.5) % 1.0;
        const r1 = s * (1.2 + phase1 * 3.4);
        const r2 = s * (1.2 + phase2 * 3.4);
        pushRing3D(waves, pos, east, north, r1, r1 + s * 0.34, 24);
        pushRing3D(waves, pos, east, north, r2, r2 + s * 0.26, 24);
      }
      this.drawTris(cores, 0.13, 0.90, 1.0, 0.98);
      this.drawTris(waves, 0.13, 0.90, 1.0, 0.52);
    }

    // 2. Earthquakes (waving ripple), Wildfires, Cyclones (spinning vortex), Volcanoes
    if (opts.hazards.length) {
      const eqCores: number[] = [];
      const eqWaves: number[] = [];
      const wfVerts: number[] = [];
      const cyVerts: number[] = [];
      const voVerts: number[] = [];
      for (let i = 0; i < opts.hazards.length; i++) {
        const hz = opts.hazards[i];
        const pos = latLonToVec3(hz.lat, hz.lon, 1.005);
        const { east, north } = this.surfaceBasis(pos);
        if (hz.category === "earthquake") {
          const magBoost = clamp((hz.mag - 4.0) * 0.45 + 0.85, 0.8, 2.3);
          const s = scale * magBoost;
          pushRing3D(eqCores, pos, east, north, 0.0, s * 0.55, 12);
          const phase1 = (opts.time * 0.75 + i * 0.21) % 1.0;
          const phase2 = (opts.time * 0.75 + i * 0.21 + 0.5) % 1.0;
          const r1 = s * (0.7 + phase1 * 2.2);
          const r2 = s * (0.7 + phase2 * 2.2);
          pushRing3D(eqWaves, pos, east, north, r1, r1 + s * 0.28, 18);
          pushRing3D(eqWaves, pos, east, north, r2, r2 + s * 0.22, 18);
        } else if (hz.category === "cyclone") {
          const s = scale * 1.9;
          pushRing3D(cyVerts, pos, east, north, s * 0.22, s * 0.48, 14);
          for (let arm = 0; arm < 3; arm++) {
            const ang = opts.time * 2.6 + (arm * Math.PI * 2) / 3;
            const c = Math.cos(ang), si = Math.sin(ang);
            const c2 = Math.cos(ang + 0.72), si2 = Math.sin(ang + 0.72);
            const p0: Vec3 = [pos[0] + (east[0] * c + north[0] * si) * s * 0.42, pos[1] + (east[1] * c + north[1] * si) * s * 0.42, pos[2] + (east[2] * c + north[2] * si) * s * 0.42];
            const p1: Vec3 = [pos[0] + (east[0] * c2 + north[0] * si2) * s * 2.35, pos[1] + (east[1] * c2 + north[1] * si2) * s * 2.35, pos[2] + (east[2] * c2 + north[2] * si2) * s * 2.35];
            const p2: Vec3 = [pos[0] + (east[0] * c + north[0] * si) * s * 1.1, pos[1] + (east[1] * c + north[1] * si) * s * 1.1, pos[2] + (east[2] * c + north[2] * si) * s * 1.1];
            pushTri(cyVerts, p0, p1, p2);
          }
        } else if (hz.category === "volcano") {
          const s = scale * (1.2 + 0.25 * Math.sin(opts.time * 4.2 + i));
          const pTop: Vec3 = [pos[0] + north[0] * s * 1.25, pos[1] + north[1] * s * 1.25, pos[2] + north[2] * s * 1.25];
          const pL: Vec3 = [pos[0] - east[0] * s - north[0] * s * 0.65, pos[1] - east[1] * s - north[1] * s * 0.65, pos[2] - east[2] * s - north[2] * s * 0.65];
          const pR: Vec3 = [pos[0] + east[0] * s - north[0] * s * 0.65, pos[1] + east[1] * s - north[1] * s * 0.65, pos[2] + east[2] * s - north[2] * s * 0.65];
          pushTri(voVerts, pTop, pR, pL);
          pushRing3D(voVerts, pos, east, north, s * 1.15, s * 1.4, 14);
        } else {
          const s = scale * (1.0 + 0.22 * Math.sin(opts.time * 5.0 + i));
          const pN: Vec3 = [pos[0] + north[0] * s, pos[1] + north[1] * s, pos[2] + north[2] * s];
          const pS: Vec3 = [pos[0] - north[0] * s * 0.7, pos[1] - north[1] * s * 0.7, pos[2] - north[2] * s * 0.7];
          const pE: Vec3 = [pos[0] + east[0] * s * 0.85, pos[1] + east[1] * s * 0.85, pos[2] + east[2] * s * 0.85];
          const pW: Vec3 = [pos[0] - east[0] * s * 0.85, pos[1] - east[1] * s * 0.85, pos[2] - east[2] * s * 0.85];
          pushTri(wfVerts, pN, pE, pS);
          pushTri(wfVerts, pN, pS, pW);
        }
      }
      this.drawTris(eqCores, 1.0, 0.22, 0.14, 0.96);
      this.drawTris(eqWaves, 1.0, 0.42, 0.16, 0.55);
      this.drawTris(wfVerts, 1.0, 0.62, 0.08, 0.94);
      this.drawTris(cyVerts, 0.38, 0.90, 1.0, 0.90);
      this.drawTris(voVerts, 0.96, 0.18, 0.56, 0.95);
    }

    // 2b. Selected Flight Boarding -> Destination Glowing Curved Arc & Pins (3D)
    if (opts.selectedFlightRoute) {
      const rt = opts.selectedFlightRoute;
      const a0 = latLonToVec3(rt.origin.lat, rt.origin.lon, 1.007);
      const a1 = latLonToVec3(rt.destination.lat, rt.destination.lon, 1.007);
      const steps = 48;
      const pts: Vec3[] = [];
      for (let sIdx = 0; sIdx <= steps; sIdx++) {
        const t = sIdx / steps;
        const x = a0[0] + (a1[0] - a0[0]) * t;
        const y = a0[1] + (a1[1] - a0[1]) * t;
        const z = a0[2] + (a1[2] - a0[2]) * t;
        const len = Math.hypot(x, y, z) || 1;
        const arch = 1.007 + Math.sin(t * Math.PI) * 0.05;
        pts.push([(x / len) * arch, (y / len) * arch, (z / len) * arch]);
      }
      const ribbon: number[] = [];
      const hw = scale * 0.45;
      for (let i = 0; i < pts.length - 1; i++) {
        const p0 = pts[i], p1 = pts[i + 1];
        const seg = vec3Sub(p1, p0);
        const side = vec3Normalize(vec3Cross(seg, vec3Sub(opts.camPos, p0)));
        const sx = side[0] * hw, sy = side[1] * hw, sz = side[2] * hw;
        const q0: Vec3 = [p0[0] - sx, p0[1] - sy, p0[2] - sz];
        const q1: Vec3 = [p0[0] + sx, p0[1] + sy, p0[2] + sz];
        const q2: Vec3 = [p1[0] + sx, p1[1] + sy, p1[2] + sz];
        const q3: Vec3 = [p1[0] - sx, p1[1] - sy, p1[2] - sz];
        ribbon.push(q0[0], q0[1], q0[2], -1, q1[0], q1[1], q1[2], 1, q2[0], q2[1], q2[2], 1);
        ribbon.push(q0[0], q0[1], q0[2], -1, q2[0], q2[1], q2[2], 1, q3[0], q3[1], q3[2], -1);
      }
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
      gl.uniform1f(this.uIsRibbon, 1.0);
      gl.uniform1f(this.uGlowBoost, 1.35);
      this.drawTris(ribbon, 0.22, 0.90, 1.0, 0.88);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      gl.uniform1f(this.uIsRibbon, 0.0);

      const origPins: number[] = [];
      const pOrig = latLonToVec3(rt.origin.lat, rt.origin.lon, 1.007);
      const bOrig = this.surfaceBasis(pOrig);
      pushRing3D(origPins, pOrig, bOrig.east, bOrig.north, 0.0, scale * 0.75, 16);
      this.drawTris(origPins, 0.16, 0.96, 0.62, 0.95);

      const destPins: number[] = [];
      const pDest = latLonToVec3(rt.destination.lat, rt.destination.lon, 1.007);
      const bDest = this.surfaceBasis(pDest);
      pushRing3D(destPins, pDest, bDest.east, bDest.north, scale * 0.45, scale * 0.95, 16);
      this.drawTris(destPins, 0.98, 0.84, 0.22, 0.95);
    }

    // 3. Live ADS-B Aircraft Silhouettes
    if (opts.flights.length) {
      const acVerts: number[] = [];
      for (const fl of opts.flights) {
        const altScale = 1.008 + clamp(fl.alt_km / 6371.0, 0.002, 0.025);
        const pos = latLonToVec3(fl.lat, fl.lon, altScale);
        const { east, north } = this.surfaceBasis(pos);
        const rad = (fl.track_deg * Math.PI) / 180;
        const sinH = Math.sin(rad), cosH = Math.cos(rad);
        const fwd: Vec3 = [
          north[0] * cosH + east[0] * sinH,
          north[1] * cosH + east[1] * sinH,
          north[2] * cosH + east[2] * sinH,
        ];
        const rgt: Vec3 = [
          east[0] * cosH - north[0] * sinH,
          east[1] * cosH - north[1] * sinH,
          east[2] * cosH - north[2] * sinH,
        ];
        const s = scale * (fl.hex === opts.focusedFlightHex ? 1.55 : 0.95);
        const pt = (rx: number, fy: number): Vec3 => [
          pos[0] + (rgt[0] * rx + fwd[0] * fy) * s,
          pos[1] + (rgt[1] * rx + fwd[1] * fy) * s,
          pos[2] + (rgt[2] * rx + fwd[2] * fy) * s,
        ];
        // Nose -> tail fuselage triangle + swept main wing triangle
        pushTri(acVerts, pt(0, 1.25), pt(0.24, -1.0), pt(-0.24, -1.0));
        pushTri(acVerts, pt(0, 0.35), pt(1.25, -0.45), pt(-1.25, -0.45));
      }
      this.drawTris(acVerts, 0.98, 0.86, 0.24, 0.95);
    }

    gl.depthMask(true);
    gl.bindVertexArray(null);
    gl.disable(gl.BLEND);
  }

  public render2D(opts: {
    viewportW: number;
    viewportH: number;
    centerLat: number;
    centerLon: number;
    zoom: number;
    time: number;
    flights: FlightEntity[];
    hazards: HazardEntity[];
    places: SavedPlaceEntity[];
    plottedPoints?: PlottedPointEntity[];
    focusedFlightHex: string | null;
    selectedFlightRoute?: FlightRouteInfo | null;
  }): void {
    if (!this.ready) return;
    const plottedPoints = opts.plottedPoints ?? [];
    if (!opts.flights.length && !opts.hazards.length && !opts.places.length && !plottedPoints.length && !opts.selectedFlightRoute) return;
    const gl = this.gl;

    const worldSize = TILE_SIZE * Math.pow(2, opts.zoom);
    const [cxNorm, cyNorm] = latLonToMercatorNorm(opts.centerLat, opts.centerLon);
    const originX = opts.viewportW * 0.5 - cxNorm * worldSize;
    const originY = opts.viewportH * 0.5 - cyNorm * worldSize;
    const toPixel = (lat: number, lon: number): [number, number] => {
      const [nx, ny] = latLonToMercatorNorm(lat, lon);
      return [originX + nx * worldSize, originY + ny * worldSize];
    };
    const pxToNDC = (px: number, py: number): Vec3 => [
      (px / opts.viewportW) * 2.0 - 1.0,
      -((py / opts.viewportH) * 2.0 - 1.0),
      0,
    ];

    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(this.program);
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
    gl.uniform1f(this.uUse2D, 1.0);
    gl.uniform1f(this.uIsRibbon, 0.0);
    gl.uniform1f(this.uGlowBoost, 1.0);

    const pushRing2D = (out: number[], sx: number, sy: number, rIn: number, rOut: number, segs = 18): void => {
      for (let i = 0; i < segs; i++) {
        const a0 = (i / segs) * Math.PI * 2;
        const a1 = ((i + 1) / segs) * Math.PI * 2;
        const i0 = pxToNDC(sx + Math.cos(a0) * rIn, sy + Math.sin(a0) * rIn);
        const o0 = pxToNDC(sx + Math.cos(a0) * rOut, sy + Math.sin(a0) * rOut);
        const o1 = pxToNDC(sx + Math.cos(a1) * rOut, sy + Math.sin(a1) * rOut);
        const i1 = pxToNDC(sx + Math.cos(a1) * rIn, sy + Math.sin(a1) * rIn);
        pushTri(out, i0, o0, o1);
        pushTri(out, i0, o1, i1);
      }
    };

    // 1. Saved Places
    if (opts.places.length) {
      const pins: number[] = [];
      const pulse = 0.7 + 0.3 * Math.sin(opts.time * 3.0);
      for (const pl of opts.places) {
        const [sx, sy] = toPixel(pl.lat, pl.lon);
        pushTri(pins, pxToNDC(sx, sy - 9), pxToNDC(sx + 8, sy), pxToNDC(sx, sy + 9));
        pushTri(pins, pxToNDC(sx, sy - 9), pxToNDC(sx, sy + 9), pxToNDC(sx - 8, sy));
        pushRing2D(pins, sx, sy, 11, 13.5 + 3 * pulse);
      }
      this.drawTris(pins, 0.16, 0.96, 0.72, 0.94);
    }

    // 1b. Plotted Client / Target Points (2D pinpoint + expanding concentric wave ripples)
    if (plottedPoints.length) {
      const cores: number[] = [];
      const waves: number[] = [];
      for (let i = 0; i < plottedPoints.length; i++) {
        const pt = plottedPoints[i];
        const [sx, sy] = toPixel(pt.lat, pt.lon);
        if (sx < -60 || sx > opts.viewportW + 60 || sy < -60 || sy > opts.viewportH + 60) continue;
        pushTri(cores, pxToNDC(sx, sy - 9), pxToNDC(sx + 8, sy), pxToNDC(sx, sy + 9));
        pushTri(cores, pxToNDC(sx, sy - 9), pxToNDC(sx, sy + 9), pxToNDC(sx - 8, sy));
        const p1 = (opts.time * 0.85 + i * 0.25) % 1.0;
        const p2 = (opts.time * 0.85 + i * 0.25 + 0.5) % 1.0;
        const r1 = 10 + p1 * 34;
        const r2 = 10 + p2 * 34;
        pushRing2D(waves, sx, sy, r1, r1 + 3.0, 24);
        pushRing2D(waves, sx, sy, r2, r2 + 2.2, 24);
      }
      this.drawTris(cores, 0.13, 0.90, 1.0, 0.98);
      this.drawTris(waves, 0.13, 0.90, 1.0, 0.55);
    }

    // 2. Earthquakes, Wildfires, Cyclones, Volcanoes
    if (opts.hazards.length) {
      const eqCores: number[] = [];
      const eqWaves: number[] = [];
      const wfVerts: number[] = [];
      const cyVerts: number[] = [];
      const voVerts: number[] = [];
      for (let i = 0; i < opts.hazards.length; i++) {
        const hz = opts.hazards[i];
        const [sx, sy] = toPixel(hz.lat, hz.lon);
        if (sx < -40 || sx > opts.viewportW + 40 || sy < -40 || sy > opts.viewportH + 40) continue;
        if (hz.category === "earthquake") {
          const magBoost = clamp((hz.mag - 4.0) * 0.45 + 0.9, 0.8, 2.2);
          pushRing2D(eqCores, sx, sy, 0, 5.5 * magBoost, 12);
          const p1 = (opts.time * 0.75 + i * 0.21) % 1.0;
          const p2 = (opts.time * 0.75 + i * 0.21 + 0.5) % 1.0;
          const r1 = (7 + p1 * 24) * magBoost;
          const r2 = (7 + p2 * 24) * magBoost;
          pushRing2D(eqWaves, sx, sy, r1, r1 + 2.5, 18);
          pushRing2D(eqWaves, sx, sy, r2, r2 + 2.0, 18);
        } else if (hz.category === "cyclone") {
          pushRing2D(cyVerts, sx, sy, 3, 7, 14);
          for (let arm = 0; arm < 3; arm++) {
            const ang = opts.time * 2.4 + (arm * Math.PI * 2) / 3;
            const c = Math.cos(ang), si = Math.sin(ang);
            const c2 = Math.cos(ang + 0.55), si2 = Math.sin(ang + 0.55);
            pushTri(cyVerts, pxToNDC(sx + c * 6, sy + si * 6), pxToNDC(sx + c2 * 22, sy + si2 * 22), pxToNDC(sx + c * 12, sy + si * 12));
          }
        } else if (hz.category === "volcano") {
          const s = 9 * (1.0 + 0.2 * Math.sin(opts.time * 4.2 + i));
          pushTri(voVerts, pxToNDC(sx, sy - s * 1.2), pxToNDC(sx + s, sy + s * 0.7), pxToNDC(sx - s, sy + s * 0.7));
          pushRing2D(voVerts, sx, sy, s * 1.1, s * 1.35, 14);
        } else {
          const s = 8 * (1.0 + 0.2 * Math.sin(opts.time * 5.0 + i));
          pushTri(wfVerts, pxToNDC(sx, sy - s), pxToNDC(sx + s * 0.8, sy), pxToNDC(sx, sy + s * 0.7));
          pushTri(wfVerts, pxToNDC(sx, sy - s), pxToNDC(sx, sy + s * 0.7), pxToNDC(sx - s * 0.8, sy));
        }
      }
      this.drawTris(eqCores, 1.0, 0.22, 0.14, 0.96);
      this.drawTris(eqWaves, 1.0, 0.42, 0.16, 0.58);
      this.drawTris(wfVerts, 1.0, 0.62, 0.08, 0.95);
      this.drawTris(cyVerts, 0.38, 0.90, 1.0, 0.92);
      this.drawTris(voVerts, 0.96, 0.18, 0.56, 0.95);
    }

    // 2b. Selected Flight Boarding -> Destination Glowing Curved Ribbon & Pins (2D)
    if (opts.selectedFlightRoute) {
      const rt = opts.selectedFlightRoute;
      const [ox, oy] = toPixel(rt.origin.lat, rt.origin.lon);
      const [dx, dy] = toPixel(rt.destination.lat, rt.destination.lon);
      const activeFl = opts.flights.find((f) => f.hex === opts.focusedFlightHex);
      const [mx, my] = activeFl ? toPixel(activeFl.lat, activeFl.lon) : [(ox + dx) * 0.5, (oy + dy) * 0.5];

      const sampleCurve = (p0: [number, number], p1: [number, number]): Array<[number, number]> => {
        const vx = p1[0] - p0[0], vy = p1[1] - p0[1];
        const dist = Math.hypot(vx, vy);
        const arch = Math.min(80, dist * 0.14);
        const cx = (p0[0] + p1[0]) * 0.5 - (vy / Math.max(1, dist)) * arch;
        const cy = (p0[1] + p1[1]) * 0.5 + (vx / Math.max(1, dist)) * arch;
        const out: Array<[number, number]> = [];
        for (let i = 0; i <= 20; i++) {
          const t = i / 20, u = 1 - t;
          out.push([u * u * p0[0] + 2 * u * t * cx + t * t * p1[0], u * u * p0[1] + 2 * u * t * cy + t * t * p1[1]]);
        }
        return out;
      };

      const curvePts = activeFl
        ? [...sampleCurve([ox, oy], [mx, my]), ...sampleCurve([mx, my], [dx, dy]).slice(1)]
        : sampleCurve([ox, oy], [dx, dy]);

      const ribbon: number[] = [];
      const halfPx = 4.0;
      for (let i = 0; i < curvePts.length - 1; i++) {
        const [ax, ay] = curvePts[i];
        const [bx, by] = curvePts[i + 1];
        const vx = bx - ax, vy = by - ay;
        const len = Math.hypot(vx, vy);
        if (len < 0.5) continue;
        const nx = (-vy / len) * halfPx, ny = (vx / len) * halfPx;
        const q0 = pxToNDC(ax - nx, ay - ny);
        const q1 = pxToNDC(ax + nx, ay + ny);
        const q2 = pxToNDC(bx + nx, by + ny);
        const q3 = pxToNDC(bx - nx, by - ny);
        ribbon.push(q0[0], q0[1], 0, -1, q1[0], q1[1], 0, 1, q2[0], q2[1], 0, 1);
        ribbon.push(q0[0], q0[1], 0, -1, q2[0], q2[1], 0, 1, q3[0], q3[1], 0, -1);
      }
      if (ribbon.length > 0) {
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
        gl.uniform1f(this.uIsRibbon, 1.0);
        gl.uniform1f(this.uGlowBoost, 1.3);
        this.drawTris(ribbon, 0.22, 0.90, 1.0, 0.88);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.uniform1f(this.uIsRibbon, 0.0);
      }

      const origPins: number[] = [];
      pushRing2D(origPins, ox, oy, 0, 6.5, 16);
      this.drawTris(origPins, 0.16, 0.96, 0.62, 0.96);

      const destPins: number[] = [];
      pushRing2D(destPins, dx, dy, 4, 8.5, 16);
      this.drawTris(destPins, 0.98, 0.84, 0.22, 0.96);
    }

    // 3. Live ADS-B Flights
    if (opts.flights.length) {
      const acVerts: number[] = [];
      for (const fl of opts.flights) {
        const [sx, sy] = toPixel(fl.lat, fl.lon);
        if (sx < -30 || sx > opts.viewportW + 30 || sy < -30 || sy > opts.viewportH + 30) continue;
        const rad = (fl.track_deg * Math.PI) / 180;
        const fx = Math.sin(rad), fy = -Math.cos(rad);
        const rx = Math.cos(rad), ry = Math.sin(rad);
        const sc = fl.hex === opts.focusedFlightHex ? 1.55 : 1.0;
        const pt = (lx: number, ly: number): Vec3 =>
          pxToNDC(sx + (rx * lx + fx * ly) * 9 * sc, sy + (ry * lx + fy * ly) * 9 * sc);
        pushTri(acVerts, pt(0, 1.25), pt(0.24, -1.0), pt(-0.24, -1.0));
        pushTri(acVerts, pt(0, 0.35), pt(1.25, -0.45), pt(-1.25, -0.45));
      }
      this.drawTris(acVerts, 0.98, 0.86, 0.24, 0.96);
    }

    gl.bindVertexArray(null);
    gl.disable(gl.BLEND);
  }

  public pickOverlay(opts: {
    clientX: number;
    clientY: number;
    viewportW: number;
    viewportH: number;
    mode: GlobeMode;
    viewProj: Float32Array<ArrayBufferLike>;
    camPos: Vec3;
    centerLat: number;
    centerLon: number;
    zoom: number;
    flights: FlightEntity[];
    hazards: HazardEntity[];
    places: SavedPlaceEntity[];
    plottedPoints?: PlottedPointEntity[];
  }): OverlayPickResult | null {
    let best: OverlayPickResult | null = null;
    let bestDistSq = 16 * 16;

    const toScreen = (lat: number, lon: number, r = 1.006): { x: number; y: number } | null => {
      if (opts.mode === "3d") {
        const p = latLonToVec3(lat, lon, r);
        if (isOccludedByGlobe(p, opts.camPos)) return null;
        return projectToScreen(p, opts.viewProj, opts.viewportW, opts.viewportH);
      }
      const worldSize = TILE_SIZE * Math.pow(2, opts.zoom);
      const [cxNorm, cyNorm] = latLonToMercatorNorm(opts.centerLat, opts.centerLon);
      const originX = opts.viewportW * 0.5 - cxNorm * worldSize;
      const originY = opts.viewportH * 0.5 - cyNorm * worldSize;
      const [nx, ny] = latLonToMercatorNorm(lat, lon);
      return { x: originX + nx * worldSize, y: originY + ny * worldSize };
    };

    for (const pt of opts.plottedPoints ?? []) {
      const sp = toScreen(pt.lat, pt.lon, 1.007);
      if (!sp) continue;
      const d = (opts.clientX - sp.x) ** 2 + (opts.clientY - sp.y) ** 2;
      if (d < bestDistSq) {
        bestDistSq = d;
        best = { kind: "point", item: pt };
      }
    }
    for (const pl of opts.places) {
      const sp = toScreen(pl.lat, pl.lon, 1.006);
      if (!sp) continue;
      const d = (opts.clientX - sp.x) ** 2 + (opts.clientY - sp.y) ** 2;
      if (d < bestDistSq) {
        bestDistSq = d;
        best = { kind: "place", item: pl };
      }
    }
    for (const fl of opts.flights) {
      const sp = toScreen(fl.lat, fl.lon, 1.012);
      if (!sp) continue;
      const d = (opts.clientX - sp.x) ** 2 + (opts.clientY - sp.y) ** 2;
      if (d < bestDistSq) {
        bestDistSq = d;
        best = { kind: "flight", item: fl };
      }
    }
    for (const hz of opts.hazards) {
      const sp = toScreen(hz.lat, hz.lon, 1.005);
      if (!sp) continue;
      const d = (opts.clientX - sp.x) ** 2 + (opts.clientY - sp.y) ** 2;
      if (d < bestDistSq) {
        bestDistSq = d;
        best = { kind: "hazard", item: hz };
      }
    }
    return best;
  }
}

