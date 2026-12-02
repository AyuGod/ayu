import { latLonToVec3 } from "../core/math.js";
/**
 * Compute the real-time Solar Subpoint (lat, lon) and unit sun vector from current UTC time.
 */
export function computeRealtimeSun() {
    const now = new Date();
    const startOfYear = Date.UTC(now.getUTCFullYear(), 0, 1);
    const dayOfYear = (now.getTime() - startOfYear) / 86400000;
    const sunLat = -23.44 * Math.cos(((2 * Math.PI) / 365) * (dayOfYear + 10));
    const utcHours = now.getUTCHours() + now.getUTCMinutes() / 60 + now.getUTCSeconds() / 3600;
    const sunLon = (((12 - utcHours) * 15 + 540) % 360) - 180;
    return {
        sunLat,
        sunLon,
        sunDir: latLonToVec3(sunLat, sunLon, 1.0),
    };
}
//# sourceMappingURL=real_earth.js.map