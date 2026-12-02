export type GlobeMode = "3d" | "2d";
export type MapStyle = "dark" | "street" | "satellite" | "hybrid";
export type VisionMode = "normal" | "flir" | "nvg" | "crt";

export interface GeoPoint {
  lat: number;
  lon: number;
}

export interface CountryFeature {
  id: string;
  name: string;
  rings: number[][][]; // Array of rings, each ring is [[lon, lat], ...]
  bbox: [number, number, number, number]; // [minLon, minLat, maxLon, maxLat]
  fillOffset: number;
  fillCount: number;
  borderOffset: number;
  borderCount: number;
}

export interface TileCacheStyleStats {
  tiles: number;
  bytes: number;
}

export interface TileCacheStats {
  cache_dir: string;
  provider: string;
  total_tiles: number;
  total_bytes: number;
  session_hits: number;
  session_misses: number;
  styles: Record<MapStyle, TileCacheStyleStats>;
}

export interface GeocodeResult {
  name: string;
  lat: number;
  lon: number;
  zoom: number;
  type: string;
}

export interface GlobeHudState {
  mode: GlobeMode;
  style: MapStyle;
  lat: number;
  lon: number;
  zoom: number;
  cursorLat: number | null;
  cursorLon: number | null;
  hoveredCountry: CountryFeature | null;
  selectedCountry: CountryFeature | null;
  fps: number;
  amchartsOverlay: boolean;
  showGrid: boolean;
  showAtmosphere: boolean;
  autoRotate: boolean;
}

