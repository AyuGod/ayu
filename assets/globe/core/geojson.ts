import { latLonToVec3 } from "./math.js";
import type { CountryFeature } from "./types.js";

export interface WorldMeshData {
  countries: CountryFeature[];
  fillPositions: Float32Array;
  borderPositions: Float32Array;
}

interface Am4GeoJsonFeature {
  id?: string;
  properties?: { name?: string; id?: string };
  geometry?: {
    type: "Polygon" | "MultiPolygon";
    coordinates: number[][][] | number[][][][];
  };
}

interface Am4GeoJson {
  features?: Am4GeoJsonFeature[];
}

/**
 * Simple ear-clipping triangulator for 2D [lon, lat] polygon rings.
 * Handles concave country shapes reliably without external libraries.
 */
function triangulateRing(ring: number[][]): number[] {
  const pts: [number, number][] = [];
  for (let i = 0; i < ring.length; i++) {
    const p = ring[i];
    if (
      pts.length === 0 ||
      Math.abs(pts[pts.length - 1][0] - p[0]) > 1e-6 ||
      Math.abs(pts[pts.length - 1][1] - p[1]) > 1e-6
    ) {
      pts.push([p[0], p[1]]);
    }
  }
  if (
    pts.length > 2 &&
    Math.abs(pts[0][0] - pts[pts.length - 1][0]) < 1e-6 &&
    Math.abs(pts[0][1] - pts[pts.length - 1][1]) < 1e-6
  ) {
    pts.pop();
  }
  if (pts.length < 3) return [];

  // Ensure CCW winding
  let area = 0;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i];
    const b = pts[(i + 1) % pts.length];
    area += a[0] * b[1] - b[0] * a[1];
  }
  const indices: number[] = [];
  for (let i = 0; i < pts.length; i++) indices.push(i);
  if (area < 0) indices.reverse();

  const out: number[] = [];
  let guard = 0;
  const maxGuard = pts.length * pts.length + 16;

  while (indices.length > 2 && guard < maxGuard) {
    guard++;
    let earFound = false;
    for (let i = 0; i < indices.length; i++) {
      const i0 = indices[(i - 1 + indices.length) % indices.length];
      const i1 = indices[i];
      const i2 = indices[(i + 1) % indices.length];
      const a = pts[i0];
      const b = pts[i1];
      const c = pts[i2];

      const cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
      if (cross <= 1e-10) continue;

      let contains = false;
      for (let j = 0; j < indices.length; j++) {
        const idx = indices[j];
        if (idx === i0 || idx === i1 || idx === i2) continue;
        if (pointInTriangle(pts[idx], a, b, c)) {
          contains = true;
          break;
        }
      }
      if (contains) continue;

      out.push(a[0], a[1], b[0], b[1], c[0], c[1]);
      indices.splice(i, 1);
      earFound = true;
      break;
    }
    if (!earFound) break;
  }
  return out;
}

function pointInTriangle(
  p: [number, number],
  a: [number, number],
  b: [number, number],
  c: [number, number]
): boolean {
  const v0x = c[0] - a[0], v0y = c[1] - a[1];
  const v1x = b[0] - a[0], v1y = b[1] - a[1];
  const v2x = p[0] - a[0], v2y = p[1] - a[1];

  const dot00 = v0x * v0x + v0y * v0y;
  const dot01 = v0x * v1x + v0y * v1y;
  const dot02 = v0x * v2x + v0y * v2y;
  const dot11 = v1x * v1x + v1y * v1y;
  const dot12 = v1x * v2x + v1y * v2y;

  const denom = dot00 * dot11 - dot01 * dot01;
  if (Math.abs(denom) < 1e-12) return false;
  const invDenom = 1 / denom;
  const u = (dot11 * dot02 - dot01 * dot12) * invDenom;
  const v = (dot00 * dot12 - dot01 * dot02) * invDenom;
  return u >= -1e-7 && v >= -1e-7 && u + v <= 1 + 1e-7;
}

/** Subdivide a 2D [lon, lat] triangle recursively if any edge exceeds maxDeg so it hugs the 3D sphere. */
function pushSubdividedTriangle(
  out: number[],
  lon0: number, lat0: number,
  lon1: number, lat1: number,
  lon2: number, lat2: number,
  depth = 0
): void {
  const d01 = Math.hypot(lon1 - lon0, lat1 - lat0);
  const d12 = Math.hypot(lon2 - lon1, lat2 - lat1);
  const d20 = Math.hypot(lon0 - lon2, lat0 - lat2);
  const maxD = Math.max(d01, d12, d20);

  if (maxD > 6.5 && depth < 4) {
    const m01Lon = (lon0 + lon1) * 0.5, m01Lat = (lat0 + lat1) * 0.5;
    const m12Lon = (lon1 + lon2) * 0.5, m12Lat = (lat1 + lat2) * 0.5;
    const m20Lon = (lon2 + lon0) * 0.5, m20Lat = (lat2 + lat0) * 0.5;
    pushSubdividedTriangle(out, lon0, lat0, m01Lon, m01Lat, m20Lon, m20Lat, depth + 1);
    pushSubdividedTriangle(out, m01Lon, m01Lat, lon1, lat1, m12Lon, m12Lat, depth + 1);
    pushSubdividedTriangle(out, m20Lon, m20Lat, m12Lon, m12Lat, lon2, lat2, depth + 1);
    pushSubdividedTriangle(out, m01Lon, m01Lat, m12Lon, m12Lat, m20Lon, m20Lat, depth + 1);
    return;
  }

  const v0 = latLonToVec3(lat0, lon0, 1.0);
  const v1 = latLonToVec3(lat1, lon1, 1.0);
  const v2 = latLonToVec3(lat2, lon2, 1.0);
  out.push(v0[0], v0[1], v0[2], v1[0], v1[1], v1[2], v2[0], v2[1], v2[2]);
}

function pushSubdividedSegment(
  out: number[],
  lon0: number, lat0: number,
  lon1: number, lat1: number
): void {
  // Skip antimeridian wrap artifacts
  if (Math.abs(lon1 - lon0) > 180) return;
  const dist = Math.hypot(lon1 - lon0, lat1 - lat0);
  const steps = Math.max(1, Math.ceil(dist / 3.0));
  let prev = latLonToVec3(lat0, lon0, 1.0);
  for (let s = 1; s <= steps; s++) {
    const t = s / steps;
    const cur = latLonToVec3(lat0 + (lat1 - lat0) * t, lon0 + (lon1 - lon0) * t, 1.0);
    out.push(prev[0], prev[1], prev[2], cur[0], cur[1], cur[2]);
    prev = cur;
  }
}

export function buildWorldMeshFromAmCharts(geoData?: unknown): WorldMeshData {
  const data = (geoData || (window as unknown as { am4geodata_worldLow?: Am4GeoJson }).am4geodata_worldLow) as Am4GeoJson | undefined;
  if (!data || !Array.isArray(data.features)) {
    return {
      countries: [],
      fillPositions: new Float32Array(0),
      borderPositions: new Float32Array(0),
    };
  }

  const fillVerts: number[] = [];
  const borderVerts: number[] = [];
  const countries: CountryFeature[] = [];

  for (const feat of data.features) {
    if (!feat.geometry) continue;
    const id = String(feat.id || feat.properties?.id || "");
    const name = String(feat.properties?.name || id || "Unknown");
    const polygons: number[][][][] =
      feat.geometry.type === "Polygon"
        ? [feat.geometry.coordinates as number[][][]]
        : (feat.geometry.coordinates as number[][][][]);

    const rings: number[][][] = [];
    let minLon = 180, minLat = 90, maxLon = -180, maxLat = -90;
    const fillOffset = fillVerts.length / 3;
    const borderOffset = borderVerts.length / 3;

    for (const poly of polygons) {
      if (!poly.length) continue;
      const outer = poly[0];
      rings.push(outer);

      for (let i = 0; i < outer.length; i++) {
        const [lon, lat] = outer[i];
        if (lon < minLon) minLon = lon;
        if (lon > maxLon) maxLon = lon;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
        if (i + 1 < outer.length) {
          pushSubdividedSegment(borderVerts, lon, lat, outer[i + 1][0], outer[i + 1][1]);
        }
      }

      const tris = triangulateRing(outer);
      for (let i = 0; i + 5 < tris.length; i += 6) {
        pushSubdividedTriangle(
          fillVerts,
          tris[i], tris[i + 1],
          tris[i + 2], tris[i + 3],
          tris[i + 4], tris[i + 5]
        );
      }
    }

    const fillCount = fillVerts.length / 3 - fillOffset;
    const borderCount = borderVerts.length / 3 - borderOffset;
    countries.push({
      id,
      name,
      rings,
      bbox: [minLon, minLat, maxLon, maxLat],
      fillOffset,
      fillCount,
      borderOffset,
      borderCount,
    });
  }

  return {
    countries,
    fillPositions: new Float32Array(fillVerts),
    borderPositions: new Float32Array(borderVerts),
  };
}

export function findCountryAtLatLon(
  countries: CountryFeature[],
  lat: number,
  lon: number
): CountryFeature | null {
  for (let i = 0; i < countries.length; i++) {
    const c = countries[i];
    const [minLon, minLat, maxLon, maxLat] = c.bbox;
    if (lon < minLon || lon > maxLon || lat < minLat || lat > maxLat) continue;
    for (let r = 0; r < c.rings.length; r++) {
      if (pointInRing(lon, lat, c.rings[r])) {
        return c;
      }
    }
  }
  return null;
}

function pointInRing(x: number, y: number, ring: number[][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0], yi = ring[i][1];
    const xj = ring[j][0], yj = ring[j][1];
    const intersect = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi + 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

