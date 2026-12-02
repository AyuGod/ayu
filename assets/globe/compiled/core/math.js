export const DEG2RAD = Math.PI / 180;
export const RAD2DEG = 180 / Math.PI;
export const MAX_MERCATOR_LAT = 85.05112877980659;
export function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
}
export function wrapLon(lon) {
    let l = ((lon + 180) % 360 + 360) % 360 - 180;
    return l === -180 && lon > 0 ? 180 : l;
}
/**
 * Convert (lat, lon) in degrees to 3D unit sphere coordinates (Y-up).
 * lon = 0 faces +X, lon = 90E faces -Z (right-handed).
 */
export function latLonToVec3(lat, lon, radius = 1.0) {
    const phi = lat * DEG2RAD;
    const theta = lon * DEG2RAD;
    const cosPhi = Math.cos(phi);
    return [
        radius * cosPhi * Math.cos(theta),
        radius * Math.sin(phi),
        -radius * cosPhi * Math.sin(theta),
    ];
}
export function vec3ToLatLon(v) {
    const len = Math.hypot(v[0], v[1], v[2]) || 1;
    const nx = v[0] / len;
    const ny = clamp(v[1] / len, -1, 1);
    const nz = v[2] / len;
    const lat = Math.asin(ny) * RAD2DEG;
    const lon = Math.atan2(-nz, nx) * RAD2DEG;
    return { lat, lon };
}
/** Web Mercator normalized coordinates [0..1] */
export function latLonToMercatorNorm(lat, lon) {
    const clampedLat = clamp(lat, -MAX_MERCATOR_LAT, MAX_MERCATOR_LAT);
    const x = (lon + 180) / 360;
    const sinLat = Math.sin(clampedLat * DEG2RAD);
    const y = 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI);
    return [x, clamp(y, 0, 1)];
}
export function mercatorNormToLatLon(nx, ny) {
    const lon = wrapLon(nx * 360 - 180);
    const n = Math.PI - 2 * Math.PI * clamp(ny, 0, 1);
    const lat = Math.atan(0.5 * (Math.exp(n) - Math.exp(-n))) * RAD2DEG;
    return { lat, lon };
}
/**
 * Map between continuous Slippy-Map zoom level (1.0 .. 20.0) and 3D orbital camera distance.
 * At zoom = 5.0 (transition threshold), distance = 1.24R.
 * At zoom = 1.5 (space view), distance = 3.2R.
 */
export function zoom3DToDistance(zoom) {
    const z = clamp(zoom, 0.8, 5.5);
    return 1.0 + 3.6 * Math.pow(2, -(z - 1.0) * 0.72);
}
export function distanceToZoom3D(dist) {
    const d = Math.max(1.04, dist);
    const ratio = (d - 1.0) / 3.6;
    return clamp(1.0 - Math.log2(ratio) / 0.72, 0.8, 5.5);
}
export function vec3Sub(a, b) {
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}
export function vec3Dot(a, b) {
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}
export function vec3Cross(a, b) {
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ];
}
export function vec3Normalize(v) {
    const l = Math.hypot(v[0], v[1], v[2]) || 1;
    return [v[0] / l, v[1] / l, v[2] / l];
}
export function mat4Perspective(fovyRad, aspect, near, far) {
    const f = 1.0 / Math.tan(fovyRad / 2);
    const nf = 1 / (near - far);
    const out = new Float32Array(16);
    out[0] = f / aspect;
    out[5] = f;
    out[10] = (far + near) * nf;
    out[11] = -1;
    out[14] = 2 * far * near * nf;
    return out;
}
export function mat4LookAt(eye, target, up) {
    const z = vec3Normalize(vec3Sub(eye, target));
    let x = vec3Cross(up, z);
    if (Math.hypot(x[0], x[1], x[2]) < 1e-6) {
        x = vec3Cross([0, 0, 1], z);
    }
    x = vec3Normalize(x);
    const y = vec3Cross(z, x);
    const out = new Float32Array(16);
    out[0] = x[0];
    out[1] = y[0];
    out[2] = z[0];
    out[3] = 0;
    out[4] = x[1];
    out[5] = y[1];
    out[6] = z[1];
    out[7] = 0;
    out[8] = x[2];
    out[9] = y[2];
    out[10] = z[2];
    out[11] = 0;
    out[12] = -vec3Dot(x, eye);
    out[13] = -vec3Dot(y, eye);
    out[14] = -vec3Dot(z, eye);
    out[15] = 1;
    return out;
}
export function mat4Multiply(a, b) {
    const out = new Float32Array(16);
    for (let c = 0; c < 4; c++) {
        for (let r = 0; r < 4; r++) {
            out[c * 4 + r] =
                a[0 * 4 + r] * b[c * 4 + 0] +
                    a[1 * 4 + r] * b[c * 4 + 1] +
                    a[2 * 4 + r] * b[c * 4 + 2] +
                    a[3 * 4 + r] * b[c * 4 + 3];
        }
    }
    return out;
}
export function mat4Invert(m) {
    const inv = new Float32Array(16);
    inv[0] = m[5] * m[10] * m[15] - m[5] * m[11] * m[14] - m[9] * m[6] * m[15] + m[9] * m[7] * m[14] + m[13] * m[6] * m[11] - m[13] * m[7] * m[10];
    inv[4] = -m[4] * m[10] * m[15] + m[4] * m[11] * m[14] + m[8] * m[6] * m[15] - m[8] * m[7] * m[14] - m[12] * m[6] * m[11] + m[12] * m[7] * m[10];
    inv[8] = m[4] * m[9] * m[15] - m[4] * m[11] * m[13] - m[8] * m[5] * m[15] + m[8] * m[7] * m[13] + m[12] * m[5] * m[11] - m[12] * m[7] * m[9];
    inv[12] = -m[4] * m[9] * m[14] + m[4] * m[10] * m[13] + m[8] * m[5] * m[14] - m[8] * m[6] * m[13] - m[12] * m[5] * m[10] + m[12] * m[6] * m[9];
    inv[1] = -m[1] * m[10] * m[15] + m[1] * m[11] * m[14] + m[9] * m[2] * m[15] - m[9] * m[3] * m[14] - m[13] * m[2] * m[11] + m[13] * m[3] * m[10];
    inv[5] = m[0] * m[10] * m[15] - m[0] * m[11] * m[14] - m[8] * m[2] * m[15] + m[8] * m[3] * m[14] + m[12] * m[2] * m[11] - m[12] * m[3] * m[10];
    inv[9] = -m[0] * m[9] * m[15] + m[0] * m[11] * m[13] + m[8] * m[1] * m[15] - m[8] * m[3] * m[13] - m[12] * m[1] * m[11] + m[12] * m[3] * m[9];
    inv[13] = m[0] * m[9] * m[14] - m[0] * m[10] * m[13] - m[8] * m[1] * m[14] + m[8] * m[2] * m[13] + m[12] * m[1] * m[10] - m[12] * m[2] * m[9];
    inv[2] = m[1] * m[6] * m[15] - m[1] * m[7] * m[14] - m[5] * m[2] * m[15] + m[5] * m[3] * m[14] + m[13] * m[2] * m[7] - m[13] * m[3] * m[6];
    inv[6] = -m[0] * m[6] * m[15] + m[0] * m[7] * m[14] + m[4] * m[2] * m[15] - m[4] * m[3] * m[14] - m[12] * m[2] * m[7] + m[12] * m[3] * m[6];
    inv[10] = m[0] * m[5] * m[15] - m[0] * m[7] * m[13] - m[4] * m[1] * m[15] + m[4] * m[3] * m[13] + m[12] * m[1] * m[7] - m[12] * m[3] * m[5];
    inv[14] = -m[0] * m[5] * m[14] + m[0] * m[6] * m[13] + m[4] * m[1] * m[14] - m[4] * m[2] * m[13] - m[12] * m[1] * m[6] + m[12] * m[2] * m[5];
    inv[3] = -m[1] * m[6] * m[11] + m[1] * m[7] * m[10] + m[5] * m[2] * m[11] - m[5] * m[3] * m[10] - m[9] * m[2] * m[7] + m[9] * m[3] * m[6];
    inv[7] = m[0] * m[6] * m[11] - m[0] * m[7] * m[10] - m[4] * m[2] * m[11] + m[4] * m[3] * m[10] + m[8] * m[2] * m[7] - m[8] * m[3] * m[6];
    inv[11] = -m[0] * m[5] * m[11] + m[0] * m[7] * m[9] + m[4] * m[1] * m[11] - m[4] * m[3] * m[9] - m[8] * m[1] * m[7] + m[8] * m[3] * m[5];
    inv[15] = m[0] * m[5] * m[10] - m[0] * m[6] * m[9] - m[4] * m[1] * m[10] + m[4] * m[2] * m[9] + m[8] * m[1] * m[6] - m[8] * m[2] * m[5];
    const det = m[0] * inv[0] + m[1] * inv[4] + m[2] * inv[8] + m[3] * inv[12];
    if (Math.abs(det) < 1e-10)
        return null;
    const invDet = 1.0 / det;
    for (let i = 0; i < 16; i++)
        inv[i] *= invDet;
    return inv;
}
export function unprojectNDC(ndcX, ndcY, ndcZ, invViewProj) {
    const x = invViewProj[0] * ndcX + invViewProj[4] * ndcY + invViewProj[8] * ndcZ + invViewProj[12];
    const y = invViewProj[1] * ndcX + invViewProj[5] * ndcY + invViewProj[9] * ndcZ + invViewProj[13];
    const z = invViewProj[2] * ndcX + invViewProj[6] * ndcY + invViewProj[10] * ndcZ + invViewProj[14];
    const w = invViewProj[3] * ndcX + invViewProj[7] * ndcY + invViewProj[11] * ndcZ + invViewProj[15];
    const iw = Math.abs(w) > 1e-8 ? 1 / w : 1;
    return [x * iw, y * iw, z * iw];
}
export function raySphereIntersect(origin, dir, radius = 1.0) {
    const b = vec3Dot(origin, dir);
    const c = vec3Dot(origin, origin) - radius * radius;
    const disc = b * b - c;
    if (disc < 0)
        return null;
    const t = -b - Math.sqrt(disc);
    if (t < 0)
        return null;
    return [origin[0] + dir[0] * t, origin[1] + dir[1] * t, origin[2] + dir[2] * t];
}
//# sourceMappingURL=math.js.map