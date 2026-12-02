import { clamp, latLonToMercatorNorm, latLonToVec3, vec3Cross, vec3Dot, vec3Normalize, vec3Sub, } from "./math.js";
import { loadShaderProgram } from "./shader_loader.js";
const EARTH_RADIUS_KM = 6371.0;
const TILE_SIZE = 256;
function hexToRgba(hex, alpha) {
    const clean = hex.replace("#", "");
    const r = parseInt(clean.slice(0, 2), 16) / 255;
    const g = parseInt(clean.slice(2, 4), 16) / 255;
    const b = parseInt(clean.slice(4, 6), 16) / 255;
    return [isNaN(r) ? 0.2 : r, isNaN(g) ? 0.85 : g, isNaN(b) ? 1.0 : b, alpha];
}
function scaledGlobeRadius(radialKm) {
    const ratio = (radialKm - EARTH_RADIUS_KM) / EARTH_RADIUS_KM;
    // Compress deep-space orbits (e.g. L1/GEO) gently so they stay visible around the 3D globe
    return 1.0 + clamp(Math.log1p(Math.max(0, ratio) * 4.0) * 0.28, 0.045, 0.95);
}
function projectToScreen(p, viewProj, viewportW, viewportH) {
    const x = viewProj[0] * p[0] + viewProj[4] * p[1] + viewProj[8] * p[2] + viewProj[12];
    const y = viewProj[1] * p[0] + viewProj[5] * p[1] + viewProj[9] * p[2] + viewProj[13];
    const z = viewProj[2] * p[0] + viewProj[6] * p[1] + viewProj[10] * p[2] + viewProj[14];
    const w = viewProj[3] * p[0] + viewProj[7] * p[1] + viewProj[11] * p[2] + viewProj[15];
    if (w <= 1e-5)
        return null;
    const ndcX = x / w;
    const ndcY = y / w;
    const ndcZ = z / w;
    if (ndcZ < -1 || ndcZ > 1)
        return null;
    return {
        x: (ndcX * 0.5 + 0.5) * viewportW,
        y: (0.5 - ndcY * 0.5) * viewportH,
        z: ndcZ,
        w,
    };
}
/** Check if point `p` in 3D is occluded by the unit sphere (radius ~ 0.995) from `camPos`. */
function isOccludedByGlobe(p, camPos) {
    const dir = vec3Sub(p, camPos);
    const segLen = Math.hypot(dir[0], dir[1], dir[2]);
    if (segLen < 1e-5)
        return false;
    const invLen = 1 / segLen;
    const dx = dir[0] * invLen;
    const dy = dir[1] * invLen;
    const dz = dir[2] * invLen;
    // Closest point on ray from camPos to origin (0,0,0)
    const t = -(camPos[0] * dx + camPos[1] * dy + camPos[2] * dz);
    if (t <= 0 || t >= segLen)
        return false;
    const cx = camPos[0] + dx * t;
    const cy = camPos[1] + dy * t;
    const cz = camPos[2] + dz * t;
    return cx * cx + cy * cy + cz * cz < 0.985;
}
function distToSegmentSq(px, py, ax, ay, bx, by) {
    const vx = bx - ax;
    const vy = by - ay;
    const wx = px - ax;
    const wy = py - ay;
    const c1 = vx * wx + vy * wy;
    if (c1 <= 0)
        return wx * wx + wy * wy;
    const c2 = vx * vx + vy * vy;
    if (c2 <= c1) {
        const dx = px - bx;
        const dy = py - by;
        return dx * dx + dy * dy;
    }
    const b = c1 / c2;
    const projX = ax + b * vx;
    const projY = ay + b * vy;
    const dx = px - projX;
    const dy = py - projY;
    return dx * dx + dy * dy;
}
function pushTri(out, a, b, c, ea = 0, eb = 0, ec = 0) {
    out.push(a[0], a[1], a[2], ea, b[0], b[1], b[2], eb, c[0], c[1], c[2], ec);
}
function pushQuad3D(out, a, b, c, d, ea = 0, eb = 0, ec = 0, ed = 0) {
    pushTri(out, a, b, c, ea, eb, ec);
    pushTri(out, a, c, d, ea, ec, ed);
}
function pushBox3D(out, origin, rx, uy, fz, hx, hy, hz, cx = 0, cy = 0, cz = 0) {
    const pt = (sx, sy, sz) => {
        const lx = cx + sx * hx;
        const ly = cy + sy * hy;
        const lz = cz + sz * hz;
        return [
            origin[0] + rx[0] * lx + uy[0] * ly + fz[0] * lz,
            origin[1] + rx[1] * lx + uy[1] * ly + fz[1] * lz,
            origin[2] + rx[2] * lx + uy[2] * ly + fz[2] * lz,
        ];
    };
    const p000 = pt(-1, -1, -1);
    const p100 = pt(1, -1, -1);
    const p110 = pt(1, 1, -1);
    const p010 = pt(-1, 1, -1);
    const p001 = pt(-1, -1, 1);
    const p101 = pt(1, -1, 1);
    const p111 = pt(1, 1, 1);
    const p011 = pt(-1, 1, 1);
    pushQuad3D(out, p001, p101, p111, p011); // +Z
    pushQuad3D(out, p100, p000, p010, p110); // -Z
    pushQuad3D(out, p010, p011, p111, p110); // +Y
    pushQuad3D(out, p000, p100, p101, p001); // -Y
    pushQuad3D(out, p100, p110, p111, p101); // +X
    pushQuad3D(out, p000, p001, p011, p010); // -X
}
export class SatelliteRenderer {
    gl;
    program;
    vao;
    vbo;
    uVP = null;
    uUse2D = null;
    uColor = null;
    uIsRibbon = null;
    uGlowBoost = null;
    ready = false;
    // Pre-allocated 1MB dynamic buffer (65536 vertices * 4 floats) — never reallocated in render
    maxFloats = 65536 * 4;
    constructor(gl) {
        this.gl = gl;
    }
    async init() {
        const gl = this.gl;
        this.program = await loadShaderProgram(gl, "/shaders/satellite.vert.glsl", "/shaders/satellite.frag.glsl");
        this.vao = gl.createVertexArray();
        this.vbo = gl.createBuffer();
        gl.bindVertexArray(this.vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
        // Pre-allocate dynamic buffer to keep ANGLE D3D11 input layout stable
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
    updatePositionsFromTime(satellites, nowSec) {
        let changed = false;
        for (const sat of satellites) {
            const pts = sat.track;
            if (!pts || pts.length < 2 || pts[0].ts === undefined)
                continue;
            if (nowSec <= pts[0].ts || nowSec >= (pts[pts.length - 1].ts ?? 0))
                continue;
            for (let i = 0; i < pts.length - 1; i++) {
                const a = pts[i];
                const b = pts[i + 1];
                if (a.ts === undefined || b.ts === undefined)
                    continue;
                if (a.ts <= nowSec && nowSec <= b.ts) {
                    const dt = Math.max(1e-6, b.ts - a.ts);
                    const t = (nowSec - a.ts) / dt;
                    let dlon = b.lon - a.lon;
                    if (dlon > 180)
                        dlon -= 360;
                    else if (dlon < -180)
                        dlon += 360;
                    let lon = a.lon + dlon * t;
                    if (lon > 180)
                        lon -= 360;
                    else if (lon < -180)
                        lon += 360;
                    const rKm = a.radial_km + (b.radial_km - a.radial_km) * t;
                    sat.current.lat = a.lat + (b.lat - a.lat) * t;
                    sat.current.lon = lon;
                    sat.current.radial_km = rKm;
                    sat.current.alt_km = Math.max(0, rKm - EARTH_RADIUS_KM);
                    changed = true;
                    break;
                }
            }
        }
        return changed;
    }
    uploadAndDraw(data, mode, vertexCount) {
        if (vertexCount <= 0)
            return;
        const gl = this.gl;
        // Never call gl.bufferData during render to avoid ANGLE D3D11 InputLayoutCache thrashing
        const maxVerts = Math.floor(this.maxFloats / 4);
        const count = Math.min(vertexCount, maxVerts);
        const slice = data.length > this.maxFloats ? data.subarray(0, this.maxFloats) : data;
        gl.bufferSubData(gl.ARRAY_BUFFER, 0, slice);
        gl.drawArrays(mode, 0, count);
    }
    computeOrbitFrame(sat, pos) {
        const up = vec3Normalize(pos);
        let forward = [0, 0, 1];
        if (sat.track.length >= 2) {
            // Find nearest track point to estimate velocity direction
            let bestIdx = 0;
            let bestDist = Infinity;
            for (let i = 0; i < sat.track.length; i++) {
                const tp = sat.track[i];
                const d = Math.abs(tp.lat - sat.current.lat) + Math.abs(tp.lon - sat.current.lon);
                if (d < bestDist) {
                    bestDist = d;
                    bestIdx = i;
                }
            }
            const prevPt = sat.track[Math.max(0, bestIdx - 1)];
            const nextPt = sat.track[Math.min(sat.track.length - 1, bestIdx + 1)];
            const a = latLonToVec3(prevPt.lat, prevPt.lon, scaledGlobeRadius(prevPt.radial_km));
            const b = latLonToVec3(nextPt.lat, nextPt.lon, scaledGlobeRadius(nextPt.radial_km));
            const tangent = vec3Sub(b, a);
            const proj = vec3Dot(tangent, up);
            const ortho = [
                tangent[0] - up[0] * proj,
                tangent[1] - up[1] * proj,
                tangent[2] - up[2] * proj,
            ];
            if (Math.hypot(ortho[0], ortho[1], ortho[2]) > 1e-5) {
                forward = vec3Normalize(ortho);
            }
        }
        let right = vec3Cross(forward, up);
        if (Math.hypot(right[0], right[1], right[2]) < 1e-5) {
            right = vec3Cross([0, 1, 0], up);
        }
        right = vec3Normalize(right);
        forward = vec3Normalize(vec3Cross(up, right));
        return { right, up, forward };
    }
    getChasePose(sat) {
        const satR = scaledGlobeRadius(sat.current.radial_km);
        const pos = latLonToVec3(sat.current.lat, sat.current.lon, satR);
        const { up, forward } = this.computeOrbitFrame(sat, pos);
        // Fly behind and slightly above the satellite looking down toward Earth ahead of it
        const eye = [
            pos[0] - forward[0] * 0.24 + up[0] * 0.12,
            pos[1] - forward[1] * 0.24 + up[1] * 0.12,
            pos[2] - forward[2] * 0.24 + up[2] * 0.12,
        ];
        const target = [
            pos[0] * 0.65 + forward[0] * 0.35,
            pos[1] * 0.65 + forward[1] * 0.35,
            pos[2] * 0.65 + forward[2] * 0.35,
        ];
        return { eye, target, up };
    }
    render3D(satellites, viewProj, camPos, hoveredSatId) {
        if (!this.ready || !satellites.length)
            return;
        const gl = this.gl;
        gl.enable(gl.DEPTH_TEST);
        gl.enable(gl.BLEND);
        gl.useProgram(this.program);
        gl.bindVertexArray(this.vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
        const uVP = this.uVP;
        const uUse2D = this.uUse2D;
        const uColor = this.uColor;
        const uIsRibbon = this.uIsRibbon;
        const uGlowBoost = this.uGlowBoost;
        gl.uniformMatrix4fv(uVP, false, viewProj);
        gl.uniform1f(uUse2D, 0.0);
        const camDist = Math.hypot(camPos[0], camPos[1], camPos[2]);
        for (const sat of satellites) {
            const [r, g, b] = hexToRgba(sat.color, 1.0);
            const isHovered = sat.id === hoveredSatId;
            // 1. Glowing 3D Orbital Trajectory Ribbon (additive glow)
            if (sat.track.length > 1) {
                const pts = sat.track.map((pt) => latLonToVec3(pt.lat, pt.lon, scaledGlobeRadius(pt.radial_km)));
                const halfW = (isHovered ? 0.0135 : 0.0085) * clamp(camDist * 0.42, 0.55, 2.0);
                const ribbonVerts = [];
                for (let i = 0; i < pts.length - 1; i++) {
                    const p0 = pts[i];
                    const p1 = pts[i + 1];
                    const seg = vec3Sub(p1, p0);
                    if (Math.hypot(seg[0], seg[1], seg[2]) < 1e-6)
                        continue;
                    const viewDir = vec3Sub(camPos, p0);
                    const side = vec3Normalize(vec3Cross(seg, viewDir));
                    const sx = side[0] * halfW;
                    const sy = side[1] * halfW;
                    const sz = side[2] * halfW;
                    const a = [p0[0] - sx, p0[1] - sy, p0[2] - sz];
                    const bPt = [p0[0] + sx, p0[1] + sy, p0[2] + sz];
                    const c = [p1[0] + sx, p1[1] + sy, p1[2] + sz];
                    const d = [p1[0] - sx, p1[1] - sy, p1[2] - sz];
                    pushQuad3D(ribbonVerts, a, bPt, c, d, -1, 1, 1, -1);
                }
                if (ribbonVerts.length > 0) {
                    gl.depthMask(false);
                    gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
                    gl.uniform1f(uIsRibbon, 1.0);
                    gl.uniform1f(uGlowBoost, isHovered ? 1.55 : 0.95);
                    gl.uniform4f(uColor, r, g, b, isHovered ? 0.85 : 0.58);
                    this.uploadAndDraw(new Float32Array(ribbonVerts), gl.TRIANGLES, ribbonVerts.length / 4);
                    gl.depthMask(true);
                }
            }
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
            gl.uniform1f(uIsRibbon, 0.0);
            gl.uniform1f(uGlowBoost, 1.0);
            // 2. Nadir drop line (surface -> satellite)
            const satR = scaledGlobeRadius(sat.current.radial_km);
            const surf = latLonToVec3(sat.current.lat, sat.current.lon, 1.003);
            const pos = latLonToVec3(sat.current.lat, sat.current.lon, satR);
            const nadir = new Float32Array([surf[0], surf[1], surf[2], 0, pos[0], pos[1], pos[2], 0]);
            gl.uniform4f(uColor, r, g, b, isHovered ? 0.65 : 0.35);
            this.uploadAndDraw(nadir, gl.LINES, 2);
            // 3. Miniature 3D Satellite Model (Bus + Solar Array Wings + Beacon Core)
            const { right, up, forward } = this.computeOrbitFrame(sat, pos);
            const s = clamp(camDist * 0.0115, 0.0085, 0.032) * (isHovered ? 1.32 : 1.0);
            // 3a. Solar array wings (left & right deep photovoltaic blue)
            const wings = [];
            pushBox3D(wings, pos, right, up, forward, 0.72 * s, 0.045 * s, 0.36 * s, -1.35 * s, 0, 0);
            pushBox3D(wings, pos, right, up, forward, 0.72 * s, 0.045 * s, 0.36 * s, 1.35 * s, 0, 0);
            // Connecting solar boom
            pushBox3D(wings, pos, right, up, forward, 1.85 * s, 0.03 * s, 0.04 * s, 0, 0, 0);
            gl.uniform4f(uColor, 0.16, 0.56, 0.98, 0.98);
            this.uploadAndDraw(new Float32Array(wings), gl.TRIANGLES, wings.length / 4);
            // 3b. Central metallic spacecraft bus
            const bus = [];
            pushBox3D(bus, pos, right, up, forward, 0.38 * s, 0.34 * s, 0.42 * s, 0, 0, 0);
            gl.uniform4f(uColor, 0.88, 0.94, 1.0, 1.0);
            this.uploadAndDraw(new Float32Array(bus), gl.TRIANGLES, bus.length / 4);
            // 3c. Colored telemetry beacon / nadir dish
            const beacon = [];
            pushBox3D(beacon, pos, right, up, forward, 0.22 * s, 0.24 * s, 0.22 * s, 0, -0.32 * s, 0);
            pushBox3D(beacon, pos, right, up, forward, 0.16 * s, 0.18 * s, 0.16 * s, 0, 0.34 * s, 0);
            gl.uniform4f(uColor, r, g, b, 1.0);
            this.uploadAndDraw(new Float32Array(beacon), gl.TRIANGLES, beacon.length / 4);
        }
        gl.bindVertexArray(null);
        gl.disable(gl.BLEND);
    }
    render2D(satellites, viewportW, viewportH, centerLat, centerLon, zoom, hoveredSatId) {
        if (!this.ready || !satellites.length)
            return;
        const gl = this.gl;
        const worldSize = TILE_SIZE * Math.pow(2, zoom);
        const [cxNorm, cyNorm] = latLonToMercatorNorm(centerLat, centerLon);
        const originX = viewportW * 0.5 - cxNorm * worldSize;
        const originY = viewportH * 0.5 - cyNorm * worldSize;
        const toPixel = (lat, lon) => {
            const [nx, ny] = latLonToMercatorNorm(lat, lon);
            return [originX + nx * worldSize, originY + ny * worldSize];
        };
        const pxToNDC = (px, py) => [
            (px / viewportW) * 2.0 - 1.0,
            -((py / viewportH) * 2.0 - 1.0),
        ];
        gl.disable(gl.DEPTH_TEST);
        gl.enable(gl.BLEND);
        gl.useProgram(this.program);
        gl.bindVertexArray(this.vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
        const uUse2D = this.uUse2D;
        const uColor = this.uColor;
        const uIsRibbon = this.uIsRibbon;
        const uGlowBoost = this.uGlowBoost;
        gl.uniform1f(uUse2D, 1.0);
        for (const sat of satellites) {
            const [r, g, b] = hexToRgba(sat.color, 1.0);
            const isHovered = sat.id === hoveredSatId;
            // 1. Glowing 2D Ground Track Ribbon (skip antimeridian jumps)
            if (sat.track.length > 1) {
                const halfPx = isHovered ? 6.5 : 4.2;
                const ribbonVerts = [];
                for (let i = 0; i < sat.track.length - 1; i++) {
                    const a = sat.track[i];
                    const c = sat.track[i + 1];
                    if (Math.abs(c.lon - a.lon) > 180)
                        continue;
                    const [ax, ay] = toPixel(a.lat, a.lon);
                    const [cx, cy] = toPixel(c.lat, c.lon);
                    const dx = cx - ax;
                    const dy = cy - ay;
                    const len = Math.hypot(dx, dy);
                    if (len < 0.25)
                        continue;
                    const nx = (-dy / len) * halfPx;
                    const ny = (dx / len) * halfPx;
                    const [p0x, p0y] = pxToNDC(ax - nx, ay - ny);
                    const [p1x, p1y] = pxToNDC(ax + nx, ay + ny);
                    const [p2x, p2y] = pxToNDC(cx + nx, cy + ny);
                    const [p3x, p3y] = pxToNDC(cx - nx, cy - ny);
                    pushQuad3D(ribbonVerts, [p0x, p0y, 0], [p1x, p1y, 0], [p2x, p2y, 0], [p3x, p3y, 0], -1, 1, 1, -1);
                }
                if (ribbonVerts.length > 0) {
                    gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
                    gl.uniform1f(uIsRibbon, 1.0);
                    gl.uniform1f(uGlowBoost, isHovered ? 1.6 : 1.0);
                    gl.uniform4f(uColor, r, g, b, isHovered ? 0.88 : 0.62);
                    this.uploadAndDraw(new Float32Array(ribbonVerts), gl.TRIANGLES, ribbonVerts.length / 4);
                }
            }
            // 2. Miniature 2D Satellite Model (oriented along ground heading)
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
            gl.uniform1f(uIsRibbon, 0.0);
            gl.uniform1f(uGlowBoost, 1.0);
            const [sx, sy] = toPixel(sat.current.lat, sat.current.lon);
            let ux = 1.0;
            let uy = 0.0;
            if (sat.track.length >= 2) {
                const pFirst = toPixel(sat.track[0].lat, sat.track[0].lon);
                const pLast = toPixel(sat.track[Math.min(3, sat.track.length - 1)].lat, sat.track[Math.min(3, sat.track.length - 1)].lon);
                const vx = pLast[0] - pFirst[0];
                const vy = pLast[1] - pFirst[1];
                const vl = Math.hypot(vx, vy);
                if (vl > 1.0) {
                    ux = vx / vl;
                    uy = vy / vl;
                }
            }
            const rx = -uy;
            const ry = ux;
            const sc = isHovered ? 1.3 : 1.0;
            const emitRect2D = (out, ox, oy, hw, hh) => {
                const pt = (dx, dy) => {
                    const px = sx + rx * (ox + dx) * sc + ux * (oy + dy) * sc;
                    const py = sy + ry * (ox + dx) * sc + uy * (oy + dy) * sc;
                    const [nx, ny] = pxToNDC(px, py);
                    return [nx, ny, 0];
                };
                pushQuad3D(out, pt(-hw, -hh), pt(hw, -hh), pt(hw, hh), pt(-hw, hh));
            };
            const wings2D = [];
            emitRect2D(wings2D, -10, 0, 5.2, 3.2);
            emitRect2D(wings2D, 10, 0, 5.2, 3.2);
            emitRect2D(wings2D, 0, 0, 13.0, 0.9);
            gl.uniform4f(uColor, 0.16, 0.58, 1.0, 0.98);
            this.uploadAndDraw(new Float32Array(wings2D), gl.TRIANGLES, wings2D.length / 4);
            const bus2D = [];
            emitRect2D(bus2D, 0, 0, 3.6, 4.5);
            gl.uniform4f(uColor, 0.9, 0.95, 1.0, 1.0);
            this.uploadAndDraw(new Float32Array(bus2D), gl.TRIANGLES, bus2D.length / 4);
            const core2D = [];
            emitRect2D(core2D, 0, 0, 2.0, 2.0);
            gl.uniform4f(uColor, r, g, b, 1.0);
            this.uploadAndDraw(new Float32Array(core2D), gl.TRIANGLES, core2D.length / 4);
        }
        gl.bindVertexArray(null);
        gl.disable(gl.BLEND);
    }
    pickSatellite(satellites, clientX, clientY, viewportW, viewportH, mode, viewProj, camPos, centerLat, centerLon, zoom) {
        if (!satellites.length)
            return null;
        let bestSat = null;
        let bestDistSq = Infinity;
        let bestOnTrack = false;
        if (mode === "3d") {
            for (const sat of satellites) {
                const satPos = latLonToVec3(sat.current.lat, sat.current.lon, scaledGlobeRadius(sat.current.radial_km));
                if (!isOccludedByGlobe(satPos, camPos)) {
                    const sp = projectToScreen(satPos, viewProj, viewportW, viewportH);
                    if (sp) {
                        const dSq = (clientX - sp.x) ** 2 + (clientY - sp.y) ** 2;
                        if (dSq <= 18 * 18 && dSq < bestDistSq) {
                            bestDistSq = dSq;
                            bestSat = sat;
                            bestOnTrack = false;
                        }
                    }
                }
                if (sat.track.length > 1) {
                    for (let i = 0; i < sat.track.length - 1; i++) {
                        const p0 = latLonToVec3(sat.track[i].lat, sat.track[i].lon, scaledGlobeRadius(sat.track[i].radial_km));
                        const p1 = latLonToVec3(sat.track[i + 1].lat, sat.track[i + 1].lon, scaledGlobeRadius(sat.track[i + 1].radial_km));
                        if (isOccludedByGlobe(p0, camPos) && isOccludedByGlobe(p1, camPos))
                            continue;
                        const s0 = projectToScreen(p0, viewProj, viewportW, viewportH);
                        const s1 = projectToScreen(p1, viewProj, viewportW, viewportH);
                        if (!s0 || !s1)
                            continue;
                        const dSq = distToSegmentSq(clientX, clientY, s0.x, s0.y, s1.x, s1.y);
                        if (dSq <= 12 * 12 && dSq < bestDistSq) {
                            bestDistSq = dSq;
                            bestSat = sat;
                            bestOnTrack = true;
                        }
                    }
                }
            }
        }
        else {
            const worldSize = TILE_SIZE * Math.pow(2, zoom);
            const [cxNorm, cyNorm] = latLonToMercatorNorm(centerLat, centerLon);
            const originX = viewportW * 0.5 - cxNorm * worldSize;
            const originY = viewportH * 0.5 - cyNorm * worldSize;
            const toPixel = (lat, lon) => {
                const [nx, ny] = latLonToMercatorNorm(lat, lon);
                return [originX + nx * worldSize, originY + ny * worldSize];
            };
            for (const sat of satellites) {
                const [sx, sy] = toPixel(sat.current.lat, sat.current.lon);
                const dSqSat = (clientX - sx) ** 2 + (clientY - sy) ** 2;
                if (dSqSat <= 18 * 18 && dSqSat < bestDistSq) {
                    bestDistSq = dSqSat;
                    bestSat = sat;
                    bestOnTrack = false;
                }
                if (sat.track.length > 1) {
                    for (let i = 0; i < sat.track.length - 1; i++) {
                        const a = sat.track[i];
                        const c = sat.track[i + 1];
                        if (Math.abs(c.lon - a.lon) > 180)
                            continue;
                        const [ax, ay] = toPixel(a.lat, a.lon);
                        const [cx, cy] = toPixel(c.lat, c.lon);
                        const dSq = distToSegmentSq(clientX, clientY, ax, ay, cx, cy);
                        if (dSq <= 12 * 12 && dSq < bestDistSq) {
                            bestDistSq = dSq;
                            bestSat = sat;
                            bestOnTrack = true;
                        }
                    }
                }
            }
        }
        return bestSat ? { sat: bestSat, onTrack: bestOnTrack } : null;
    }
}
//# sourceMappingURL=satellites.js.map