import { buildWorldMeshFromAmCharts, findCountryAtLatLon } from "./geojson.js";
import { raySphereIntersect, unprojectNDC, vec3Normalize, vec3Sub, vec3ToLatLon, } from "./math.js";
import { loadShaderProgram } from "./shader_loader.js";
import { computeRealtimeSun } from "../.abilities/real_earth.js";
export class Globe3DRenderer {
    gl;
    globeProgram;
    atmoProgram;
    vecProgram;
    starProgram;
    cloudProgram;
    sphereVao;
    sphereIndexCount = 0;
    starVao;
    starCount = 0;
    fillVao;
    fillVertexCount = 0;
    borderVao;
    borderVertexCount = 0;
    earthTex = null;
    earthTexReady = false;
    earthTexLoading = false;
    nightTex = null;
    nightTexReady = false;
    nightTexLoading = false;
    cloudTex = null;
    cloudTexReady = false;
    cloudTexLoading = false;
    onChaseTexReady;
    countries = [];
    ready = false;
    constructor(gl, onChaseTexReady) {
        this.gl = gl;
        this.onChaseTexReady = onChaseTexReady;
    }
    loadMercatorAtlas(z, tilePx, urlBuilder, onDone) {
        const n = 1 << z;
        const canvas = document.createElement("canvas");
        canvas.width = n * tilePx;
        canvas.height = n * tilePx;
        const ctx = canvas.getContext("2d");
        if (!ctx)
            return;
        let remaining = n * n;
        const finalize = () => {
            remaining--;
            if (remaining > 0)
                return;
            const gl = this.gl;
            const tex = gl.createTexture();
            if (!tex)
                return;
            gl.bindTexture(gl.TEXTURE_2D, tex);
            gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, canvas);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
            gl.generateMipmap(gl.TEXTURE_2D);
            gl.bindTexture(gl.TEXTURE_2D, null);
            onDone(tex);
            this.onChaseTexReady?.();
        };
        for (let y = 0; y < n; y++) {
            for (let x = 0; x < n; x++) {
                const img = new Image();
                img.crossOrigin = "anonymous";
                img.onload = () => {
                    ctx.drawImage(img, x * tilePx, y * tilePx, tilePx, tilePx);
                    finalize();
                };
                img.onerror = finalize;
                img.src = urlBuilder(x, y);
            }
        }
    }
    ensureChaseEarthTexture() {
        const gl = this.gl;
        const maxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE);
        if (!this.earthTexReady && !this.earthTexLoading) {
            this.earthTexLoading = true;
            const z = maxTex >= 4096 ? 3 : 2;
            this.loadMercatorAtlas(z, 512, (x, y) => `/api/tiles/satellite/${z}/${x}/${y}`, (tex) => {
                this.earthTex = tex;
                this.earthTexReady = true;
                this.earthTexLoading = false;
            });
        }
        if (!this.nightTexReady && !this.nightTexLoading) {
            this.nightTexLoading = true;
            const nz = maxTex >= 4096 ? 4 : 3;
            this.loadMercatorAtlas(nz, 256, (x, y) => `/api/abilities/nightlights/${nz}/${x}/${y}.png`, (tex) => {
                this.nightTex = tex;
                this.nightTexReady = true;
                this.nightTexLoading = false;
            });
        }
        if (!this.cloudTexReady && !this.cloudTexLoading) {
            this.cloudTexLoading = true;
            const cz = maxTex >= 4096 ? 3 : 2;
            this.loadMercatorAtlas(cz, 512, (x, y) => `/api/abilities/clouds/${cz}/${x}/${y}.png`, (tex) => {
                this.cloudTex = tex;
                this.cloudTexReady = true;
                this.cloudTexLoading = false;
            });
        }
    }
    async init() {
        const gl = this.gl;
        const [globeProg, atmoProg, vecProg, starProg, cloudProg] = await Promise.all([
            loadShaderProgram(gl, "/shaders/globe.vert.glsl", "/shaders/globe.frag.glsl"),
            loadShaderProgram(gl, "/shaders/atmosphere.vert.glsl", "/shaders/atmosphere.frag.glsl"),
            loadShaderProgram(gl, "/shaders/vectors.vert.glsl", "/shaders/vectors.frag.glsl"),
            loadShaderProgram(gl, "/shaders/starfield.vert.glsl", "/shaders/starfield.frag.glsl"),
            loadShaderProgram(gl, "/shaders/clouds.vert.glsl", "/shaders/clouds.frag.glsl"),
        ]);
        this.globeProgram = globeProg;
        this.atmoProgram = atmoProg;
        this.vecProgram = vecProg;
        this.starProgram = starProg;
        this.cloudProgram = cloudProg;
        this.buildSphereMesh(128, 192);
        this.buildStarfield(2200);
        this.rebuildWorldVectors();
        this.ready = true;
    }
    rebuildWorldVectors(geoData) {
        const gl = this.gl;
        const mesh = buildWorldMeshFromAmCharts(geoData);
        this.countries = mesh.countries;
        if (!this.fillVao)
            this.fillVao = gl.createVertexArray();
        gl.bindVertexArray(this.fillVao);
        const fillBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, fillBuf);
        gl.bufferData(gl.ARRAY_BUFFER, mesh.fillPositions, gl.STATIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
        this.fillVertexCount = mesh.fillPositions.length / 3;
        if (!this.borderVao)
            this.borderVao = gl.createVertexArray();
        gl.bindVertexArray(this.borderVao);
        const borderBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, borderBuf);
        gl.bufferData(gl.ARRAY_BUFFER, mesh.borderPositions, gl.STATIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
        this.borderVertexCount = mesh.borderPositions.length / 3;
        gl.bindVertexArray(null);
    }
    buildSphereMesh(latBands, lonBands) {
        const gl = this.gl;
        const vertices = [];
        const indices = [];
        for (let lat = 0; lat <= latBands; lat++) {
            const v = lat / latBands;
            const phi = v * Math.PI - Math.PI / 2;
            const sinPhi = Math.sin(phi);
            const cosPhi = Math.cos(phi);
            for (let lon = 0; lon <= lonBands; lon++) {
                const u = lon / lonBands;
                const theta = u * Math.PI * 2 - Math.PI;
                const x = cosPhi * Math.cos(theta);
                const y = sinPhi;
                const z = -cosPhi * Math.sin(theta);
                vertices.push(x, y, z, x, y, z, u, v);
            }
        }
        for (let lat = 0; lat < latBands; lat++) {
            for (let lon = 0; lon < lonBands; lon++) {
                const first = lat * (lonBands + 1) + lon;
                const second = first + lonBands + 1;
                indices.push(first, first + 1, second);
                indices.push(second, first + 1, second + 1);
            }
        }
        this.sphereVao = gl.createVertexArray();
        gl.bindVertexArray(this.sphereVao);
        const vbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(vertices), gl.STATIC_DRAW);
        const stride = 8 * 4;
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride, 0);
        gl.enableVertexAttribArray(1);
        gl.vertexAttribPointer(1, 3, gl.FLOAT, false, stride, 3 * 4);
        gl.enableVertexAttribArray(2);
        gl.vertexAttribPointer(2, 2, gl.FLOAT, false, stride, 6 * 4);
        const ebo = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ebo);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint32Array(indices), gl.STATIC_DRAW);
        this.sphereIndexCount = indices.length;
        gl.bindVertexArray(null);
    }
    buildStarfield(count) {
        const gl = this.gl;
        const data = new Float32Array(count * 5);
        for (let i = 0; i < count; i++) {
            const u = Math.random();
            const v = Math.random();
            const theta = 2 * Math.PI * u;
            const phi = Math.acos(2 * v - 1);
            const r = 28 + Math.random() * 18;
            data[i * 5 + 0] = r * Math.sin(phi) * Math.cos(theta);
            data[i * 5 + 1] = r * Math.cos(phi);
            data[i * 5 + 2] = r * Math.sin(phi) * Math.sin(theta);
            data[i * 5 + 3] = 1.0 + Math.random() * 2.2;
            data[i * 5 + 4] = 0.25 + Math.random() * 0.75;
        }
        this.starVao = gl.createVertexArray();
        gl.bindVertexArray(this.starVao);
        const vbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
        gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
        const stride = 5 * 4;
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride, 0);
        gl.enableVertexAttribArray(1);
        gl.vertexAttribPointer(1, 1, gl.FLOAT, false, stride, 3 * 4);
        gl.enableVertexAttribArray(2);
        gl.vertexAttribPointer(2, 1, gl.FLOAT, false, stride, 4 * 4);
        this.starCount = count;
        gl.bindVertexArray(null);
    }
    pickLatLon(ndcX, ndcY, invViewProj, cameraPos) {
        const farWorld = unprojectNDC(ndcX, ndcY, 1.0, invViewProj);
        const dir = vec3Normalize(vec3Sub(farWorld, cameraPos));
        const hit = raySphereIntersect(cameraPos, dir, 1.0);
        if (!hit)
            return null;
        return vec3ToLatLon(hit);
    }
    pickCountry(lat, lon) {
        return findCountryAtLatLon(this.countries, lat, lon);
    }
    render(opts) {
        if (!this.ready)
            return;
        const gl = this.gl;
        // Real-time Solar Subpoint from current UTC time (.abilities/real_earth.ts)
        const sunDir = opts.chaseEarth ? computeRealtimeSun().sunDir : [0.65, 0.45, 0.6];
        const styleIdx = opts.style === "dark" ? 0.0 : opts.style === "street" ? 1.0 : opts.style === "satellite" ? 2.0 : 3.0;
        const visionIdx = opts.visionMode === "flir" ? 1.0 : opts.visionMode === "nvg" ? 2.0 : opts.visionMode === "crt" ? 3.0 : 0.0;
        // 1. Starfield
        gl.disable(gl.DEPTH_TEST);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
        gl.useProgram(this.starProgram);
        gl.uniformMatrix4fv(gl.getUniformLocation(this.starProgram, "uViewProj"), false, opts.viewProj);
        gl.uniform1f(gl.getUniformLocation(this.starProgram, "uPixelRatio"), opts.pixelRatio);
        gl.uniform1f(gl.getUniformLocation(this.starProgram, "uTime"), opts.time);
        gl.bindVertexArray(this.starVao);
        gl.drawArrays(gl.POINTS, 0, this.starCount);
        // 2. Base Ocean Sphere
        gl.enable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LESS);
        gl.disable(gl.BLEND);
        gl.enable(gl.CULL_FACE);
        gl.cullFace(gl.BACK);
        gl.useProgram(this.globeProgram);
        gl.uniformMatrix4fv(gl.getUniformLocation(this.globeProgram, "uViewProj"), false, opts.viewProj);
        gl.uniform3fv(gl.getUniformLocation(this.globeProgram, "uCameraPos"), opts.cameraPos);
        gl.uniform3fv(gl.getUniformLocation(this.globeProgram, "uSunDir"), sunDir);
        gl.uniform1f(gl.getUniformLocation(this.globeProgram, "uTime"), opts.time);
        const useChaseEarth = Boolean(opts.chaseEarth);
        if (useChaseEarth && !this.earthTexReady) {
            this.ensureChaseEarthTexture();
        }
        const chaseActive = useChaseEarth && this.earthTexReady && this.earthTex !== null;
        if (chaseActive) {
            gl.activeTexture(gl.TEXTURE0);
            gl.bindTexture(gl.TEXTURE_2D, this.earthTex);
            if (this.nightTexReady && this.nightTex) {
                gl.activeTexture(gl.TEXTURE1);
                gl.bindTexture(gl.TEXTURE_2D, this.nightTex);
            }
        }
        gl.uniform1i(gl.getUniformLocation(this.globeProgram, "uEarthTex"), 0);
        gl.uniform1i(gl.getUniformLocation(this.globeProgram, "uNightTex"), 1);
        gl.uniform1f(gl.getUniformLocation(this.globeProgram, "uHasNightTex"), chaseActive && this.nightTexReady ? 1.0 : 0.0);
        gl.uniform1f(gl.getUniformLocation(this.globeProgram, "uChaseEarth"), chaseActive ? 1.0 : 0.0);
        gl.uniform1f(gl.getUniformLocation(this.globeProgram, "uShowGrid"), opts.showGrid && !chaseActive ? 1.0 : 0.0);
        gl.uniform1f(gl.getUniformLocation(this.globeProgram, "uStyleMode"), styleIdx);
        gl.uniform1f(gl.getUniformLocation(this.globeProgram, "uVisionMode"), visionIdx);
        gl.bindVertexArray(this.sphereVao);
        gl.drawElements(gl.TRIANGLES, this.sphereIndexCount, gl.UNSIGNED_INT, 0);
        if (chaseActive) {
            gl.activeTexture(gl.TEXTURE1);
            gl.bindTexture(gl.TEXTURE_2D, null);
            gl.activeTexture(gl.TEXTURE0);
            gl.bindTexture(gl.TEXTURE_2D, null);
        }
        // 3. Country Landmass Fills & Borders (from am4geodata_worldLow)
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.depthMask(false);
        gl.disable(gl.CULL_FACE);
        gl.useProgram(this.vecProgram);
        const uVP = gl.getUniformLocation(this.vecProgram, "uViewProj");
        const uCam = gl.getUniformLocation(this.vecProgram, "uCameraPos");
        const uOff = gl.getUniformLocation(this.vecProgram, "uRadiusOffset");
        const uCol = gl.getUniformLocation(this.vecProgram, "uColor");
        gl.uniformMatrix4fv(uVP, false, opts.viewProj);
        gl.uniform3fv(uCam, opts.cameraPos);
        gl.uniform1f(gl.getUniformLocation(this.vecProgram, "uVisionMode"), visionIdx);
        if (this.fillVertexCount > 0 && !chaseActive) {
            gl.bindVertexArray(this.fillVao);
            gl.uniform1f(uOff, 0.0018);
            if (opts.style === "dark") {
                gl.uniform4f(uCol, 0.055, 0.115, 0.195, 0.92);
            }
            else if (opts.style === "street") {
                gl.uniform4f(uCol, 0.14, 0.22, 0.30, 0.92);
            }
            else {
                gl.uniform4f(uCol, 0.08, 0.20, 0.16, 0.88);
            }
            gl.drawArrays(gl.TRIANGLES, 0, this.fillVertexCount);
            if (opts.hoveredCountry && opts.hoveredCountry.fillCount > 0) {
                gl.uniform1f(uOff, 0.0025);
                gl.uniform4f(uCol, 0.12, 0.68, 0.98, 0.45);
                gl.drawArrays(gl.TRIANGLES, opts.hoveredCountry.fillOffset, opts.hoveredCountry.fillCount);
            }
            if (opts.selectedCountry && opts.selectedCountry.fillCount > 0) {
                gl.uniform1f(uOff, 0.0028);
                gl.uniform4f(uCol, 0.22, 0.92, 0.78, 0.58);
                gl.drawArrays(gl.TRIANGLES, opts.selectedCountry.fillOffset, opts.selectedCountry.fillCount);
            }
        }
        if (this.borderVertexCount > 0 && !chaseActive) {
            gl.bindVertexArray(this.borderVao);
            gl.uniform1f(uOff, 0.0032);
            gl.uniform4f(uCol, 0.22, 0.72, 0.98, 0.52);
            gl.drawArrays(gl.LINES, 0, this.borderVertexCount);
            if (opts.hoveredCountry && opts.hoveredCountry.borderCount > 0) {
                gl.uniform1f(uOff, 0.0040);
                gl.uniform4f(uCol, 0.48, 0.95, 1.0, 0.95);
                gl.drawArrays(gl.LINES, opts.hoveredCountry.borderOffset, opts.hoveredCountry.borderCount);
            }
        }
        // 4. Elevated 3D Cloud Shell (True Parallax in Chase Mode only)
        if (chaseActive) {
            gl.enable(gl.CULL_FACE);
            gl.cullFace(gl.BACK);
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
            gl.useProgram(this.cloudProgram);
            gl.activeTexture(gl.TEXTURE0);
            if (this.cloudTexReady && this.cloudTex) {
                gl.bindTexture(gl.TEXTURE_2D, this.cloudTex);
            }
            gl.uniform1i(gl.getUniformLocation(this.cloudProgram, "uCloudTex"), 0);
            gl.uniformMatrix4fv(gl.getUniformLocation(this.cloudProgram, "uViewProj"), false, opts.viewProj);
            gl.uniform1f(gl.getUniformLocation(this.cloudProgram, "uCloudRadius"), 1.0075);
            gl.uniform3fv(gl.getUniformLocation(this.cloudProgram, "uSunDir"), sunDir);
            gl.uniform3fv(gl.getUniformLocation(this.cloudProgram, "uCameraPos"), opts.cameraPos);
            gl.uniform1f(gl.getUniformLocation(this.cloudProgram, "uTime"), opts.time);
            gl.uniform1f(gl.getUniformLocation(this.cloudProgram, "uVisionMode"), visionIdx);
            gl.uniform1f(gl.getUniformLocation(this.cloudProgram, "uHasCloudTex"), this.cloudTexReady ? 1.0 : 0.0);
            gl.bindVertexArray(this.sphereVao);
            gl.drawElements(gl.TRIANGLES, this.sphereIndexCount, gl.UNSIGNED_INT, 0);
            gl.bindTexture(gl.TEXTURE_2D, null);
            gl.disable(gl.CULL_FACE);
        }
        // 5. Outer Atmospheric Scattering Halo (scale smoothly with camera distance in Real Earth mode)
        if (opts.showAtmosphere) {
            const camDist = Math.hypot(opts.cameraPos[0], opts.cameraPos[1], opts.cameraPos[2]);
            const tDist = Math.max(0, Math.min(1, (camDist - 1.25) / 2.4));
            const realAtmoScale = 1.032 + tDist * 0.030;
            gl.enable(gl.CULL_FACE);
            gl.cullFace(gl.FRONT);
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
            gl.useProgram(this.atmoProgram);
            gl.uniformMatrix4fv(gl.getUniformLocation(this.atmoProgram, "uViewProj"), false, opts.viewProj);
            gl.uniform1f(gl.getUniformLocation(this.atmoProgram, "uRadiusScale"), chaseActive ? realAtmoScale : 1.085);
            gl.uniform3fv(gl.getUniformLocation(this.atmoProgram, "uCameraPos"), opts.cameraPos);
            gl.uniform3fv(gl.getUniformLocation(this.atmoProgram, "uSunDir"), sunDir);
            gl.uniform1f(gl.getUniformLocation(this.atmoProgram, "uChaseEarth"), chaseActive ? 1.0 : 0.0);
            gl.bindVertexArray(this.sphereVao);
            gl.drawElements(gl.TRIANGLES, this.sphereIndexCount, gl.UNSIGNED_INT, 0);
            gl.cullFace(gl.BACK);
        }
        gl.depthMask(true);
        gl.disable(gl.BLEND);
        gl.bindVertexArray(null);
    }
}
//# sourceMappingURL=globe_3d.js.map