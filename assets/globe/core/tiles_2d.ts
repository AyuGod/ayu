import { clamp, latLonToMercatorNorm, mercatorNormToLatLon } from "./math.js";
import { loadShaderProgram } from "./shader_loader.js";
import type { GeoPoint, MapStyle, VisionMode } from "./types.js";

interface TileEntry {
  key: string;
  texture: WebGLTexture | null;
  status: "loading" | "ready" | "error";
  loadedAt: number;
  lastUsed: number;
}

const MAX_GPU_TILES = 96;
const MAX_CONCURRENT_FETCHES = 8;
const TILE_SIZE = 256;

export class Tile2DRenderer {
  private gl: WebGL2RenderingContext;
  private program!: WebGLProgram;
  private quadVao!: WebGLVertexArrayObject;
  private cache = new Map<string, TileEntry>();
  private inflightCount = 0;
  private frameTick = 0;
  private ready = false;
  private onTileLoaded?: () => void;

  constructor(gl: WebGL2RenderingContext, onTileLoaded?: () => void) {
    this.gl = gl;
    this.onTileLoaded = onTileLoaded;
  }

  public async init(): Promise<void> {
    const gl = this.gl;
    this.program = await loadShaderProgram(
      gl,
      "/shaders/tile2d.vert.glsl",
      "/shaders/tile2d.frag.glsl"
    );

    // Unit quad (0..1) as triangle strip
    const quad = new Float32Array([
      0, 0,
      1, 0,
      0, 1,
      1, 1,
    ]);
    this.quadVao = gl.createVertexArray()!;
    gl.bindVertexArray(this.quadVao);
    const vbo = gl.createBuffer()!;
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, quad, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);
    this.ready = true;
  }

  public screenToLatLon(
    screenX: number,
    screenY: number,
    viewportW: number,
    viewportH: number,
    centerLat: number,
    centerLon: number,
    zoom: number
  ): GeoPoint {
    const worldSize = TILE_SIZE * Math.pow(2, zoom);
    const [cxNorm, cyNorm] = latLonToMercatorNorm(centerLat, centerLon);
    const dx = (screenX - viewportW * 0.5) / worldSize;
    const dy = (screenY - viewportH * 0.5) / worldSize;
    return mercatorNormToLatLon(cxNorm + dx, clamp(cyNorm + dy, 0, 1));
  }

  public panByPixels(
    dxPx: number,
    dyPx: number,
    centerLat: number,
    centerLon: number,
    zoom: number
  ): GeoPoint {
    const worldSize = TILE_SIZE * Math.pow(2, zoom);
    const [cxNorm, cyNorm] = latLonToMercatorNorm(centerLat, centerLon);
    return mercatorNormToLatLon(cxNorm - dxPx / worldSize, clamp(cyNorm - dyPx / worldSize, 0.001, 0.999));
  }

  private requestTile(style: MapStyle, z: number, x: number, y: number): TileEntry {
    const key = `${style}/${z}/${x}/${y}`;
    const existing = this.cache.get(key);
    if (existing) {
      existing.lastUsed = this.frameTick;
      return existing;
    }

    if (this.inflightCount >= MAX_CONCURRENT_FETCHES) {
      return {
        key,
        texture: null,
        status: "loading",
        loadedAt: 0,
        lastUsed: this.frameTick,
      };
    }

    this.evictIfNeeded();
    const entry: TileEntry = {
      key,
      texture: null,
      status: "loading",
      loadedAt: 0,
      lastUsed: this.frameTick,
    };
    this.cache.set(key, entry);
    this.inflightCount++;

    const url = `/api/tiles/${style}/${z}/${x}/${y}`;
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      this.inflightCount = Math.max(0, this.inflightCount - 1);
      if (!this.cache.has(key)) return;
      const gl = this.gl;
      const tex = gl.createTexture();
      if (!tex) {
        entry.status = "error";
        return;
      }
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.bindTexture(gl.TEXTURE_2D, null);

      entry.texture = tex;
      entry.status = "ready";
      entry.loadedAt = performance.now();
      this.onTileLoaded?.();
    };
    img.onerror = () => {
      this.inflightCount = Math.max(0, this.inflightCount - 1);
      entry.status = "error";
    };
    img.src = url;

    return entry;
  }

  private evictIfNeeded(): void {
    if (this.cache.size < MAX_GPU_TILES) return;
    let oldestKey: string | null = null;
    let oldestTick = Infinity;
    for (const [k, v] of this.cache) {
      if (v.status !== "loading" && v.lastUsed < oldestTick) {
        oldestTick = v.lastUsed;
        oldestKey = k;
      }
    }
    if (oldestKey) {
      const victim = this.cache.get(oldestKey);
      if (victim?.texture) {
        this.gl.deleteTexture(victim.texture);
      }
      this.cache.delete(oldestKey);
    }
  }

  public render(opts: {
    viewportW: number;
    viewportH: number;
    centerLat: number;
    centerLon: number;
    zoom: number;
    style: MapStyle;
    visionMode?: VisionMode;
    time?: number;
  }): void {
    if (!this.ready) return;
    const gl = this.gl;
    this.frameTick++;

    const z = clamp(Math.floor(opts.zoom), 2, 19);
    const numTiles = 1 << z;
    const worldSize = TILE_SIZE * Math.pow(2, opts.zoom);
    const tileDrawSize = worldSize / numTiles;

    const [cxNorm, cyNorm] = latLonToMercatorNorm(opts.centerLat, opts.centerLon);
    const originX = opts.viewportW * 0.5 - cxNorm * worldSize;
    const originY = opts.viewportH * 0.5 - cyNorm * worldSize;

    const minTx = Math.floor(-originX / tileDrawSize) - 1;
    const maxTx = Math.ceil((opts.viewportW - originX) / tileDrawSize) + 1;
    const minTy = Math.max(0, Math.floor(-originY / tileDrawSize) - 1);
    const maxTy = Math.min(numTiles - 1, Math.ceil((opts.viewportH - originY) / tileDrawSize) + 1);

    gl.disable(gl.DEPTH_TEST);
    gl.disable(gl.CULL_FACE);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

    gl.useProgram(this.program);
    const uRect = gl.getUniformLocation(this.program, "uRect");
    const uViewport = gl.getUniformLocation(this.program, "uViewport");
    const uTileTex = gl.getUniformLocation(this.program, "uTileTex");
    const uAlpha = gl.getUniformLocation(this.program, "uAlpha");
    const uVision = gl.getUniformLocation(this.program, "uVisionMode");
    const uTime = gl.getUniformLocation(this.program, "uTime");

    const visionIdx =
      opts.visionMode === "flir" ? 1.0 : opts.visionMode === "nvg" ? 2.0 : opts.visionMode === "crt" ? 3.0 : 0.0;
    gl.uniform2f(uViewport, opts.viewportW, opts.viewportH);
    gl.uniform1i(uTileTex, 0);
    gl.uniform1f(uVision, visionIdx);
    gl.uniform1f(uTime, opts.time ?? 0.0);
    gl.bindVertexArray(this.quadVao);
    gl.activeTexture(gl.TEXTURE0);

    const now = performance.now();

    for (let ty = minTy; ty <= maxTy; ty++) {
      for (let tx = minTx; tx <= maxTx; tx++) {
        const wrappedX = ((tx % numTiles) + numTiles) % numTiles;
        const screenX = originX + tx * tileDrawSize;
        const screenY = originY + ty * tileDrawSize;

        const entry = this.requestTile(opts.style, z, wrappedX, ty);
        if (entry.status === "ready" && entry.texture) {
          const fade = clamp((now - entry.loadedAt) / 140, 0.25, 1.0);
          if (fade < 1.0) {
            this.drawParentFallback(opts.style, z, wrappedX, ty, screenX, screenY, tileDrawSize, uRect, uAlpha);
          }
          gl.bindTexture(gl.TEXTURE_2D, entry.texture);
          gl.uniform4f(uRect, screenX, screenY, tileDrawSize + 0.5, tileDrawSize + 0.5);
          gl.uniform1f(uAlpha, fade);
          gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        } else {
          this.drawParentFallback(opts.style, z, wrappedX, ty, screenX, screenY, tileDrawSize, uRect, uAlpha);
        }
      }
    }

    gl.bindTexture(gl.TEXTURE_2D, null);
    gl.bindVertexArray(null);
    gl.disable(gl.BLEND);
  }

  private drawParentFallback(
    style: MapStyle,
    z: number,
    x: number,
    y: number,
    screenX: number,
    screenY: number,
    tileDrawSize: number,
    uRect: WebGLUniformLocation | null,
    uAlpha: WebGLUniformLocation | null
  ): void {
    const gl = this.gl;
    for (let dz = 1; dz <= 4 && z - dz >= 1; dz++) {
      const pz = z - dz;
      const scale = 1 << dz;
      const px = Math.floor(x / scale);
      const py = Math.floor(y / scale);
      const pEntry = this.cache.get(`${style}/${pz}/${px}/${py}`);
      if (pEntry?.status === "ready" && pEntry.texture) {
        pEntry.lastUsed = this.frameTick;
        // Draw parent tile scaled to cover this child region
        const subX = x - px * scale;
        const subY = y - py * scale;
        const fullSize = tileDrawSize * scale;
        gl.bindTexture(gl.TEXTURE_2D, pEntry.texture);
        gl.uniform4f(
          uRect,
          screenX - subX * tileDrawSize,
          screenY - subY * tileDrawSize,
          fullSize + 0.5,
          fullSize + 0.5
        );
        gl.uniform1f(uAlpha, 1.0);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        return;
      }
    }
  }
}

