import { Globe3DRenderer } from "../core/globe_3d.js";
import { SatelliteRenderer } from "../core/satellites.js";
import { clamp, latLonToVec3, mat4Invert, mat4LookAt, mat4Multiply, mat4Perspective, wrapLon, zoom3DToDistance, } from "../core/math.js";
import { Tile2DRenderer } from "../core/tiles_2d.js";
import { OverlayRenderer, } from "../.abilities/overlay_renderer.js";
const TRANSITION_3D_TO_2D_ZOOM = 5.0;
const TRANSITION_2D_TO_3D_ZOOM = 4.45;
const MIN_ZOOM_3D = 1.1;
const MAX_ZOOM_2D = 19.6;
const FOCUS_2D_ZOOM = 6.8;
const JUMP_OUT_ZOOM = 2.35;
function easeInOutCubic(t) {
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}
class GlobeApp {
    canvas;
    gl;
    globe3D;
    tiles2D;
    satRenderer;
    overlayRenderer;
    // Satellite state (max 5)
    satCatalog = [];
    activeSatIds = [];
    liveSatellites = [];
    focusedSatId = null;
    chaseSatId = null;
    chaseTransition = null;
    lastLookTarget = [0, 0, 0];
    lastCameraUp = [0, 1, 0];
    jumpAnim = null;
    // Abilities state: Vision, Real Earth, Flights, Hazards, Saved Places
    visionMode = "normal";
    realEarth = false;
    showFlights = false;
    showHazards = false;
    hazardFilter = "all";
    showPlaces = false;
    flights = [];
    focusedFlightHex = null;
    flightRoutes = new Map();
    selectedFlightRoute = null;
    hazards = [];
    savedPlaces = [];
    plottedPoints = [];
    pendingMarkCoord = null;
    lastUserActivityMs = performance.now();
    hazardsLastActiveMs = 0;
    flightsLastActiveMs = 0;
    // Camera state
    mode = "3d";
    style = "dark";
    lat = 20.0;
    lon = 15.0;
    zoom = 2.1;
    targetLat = 20.0;
    targetLon = 15.0;
    targetZoom = 2.1;
    // Options
    showGrid = true;
    showAtmosphere = true;
    autoRotate = false;
    // Interaction
    isDragging = false;
    lastPointerX = 0;
    lastPointerY = 0;
    hoveredCountry = null;
    selectedCountry = null;
    hoveredSatId = null;
    cursorLat = null;
    cursorLon = null;
    // Cached matrices for 3D picking
    lastViewProj = new Float32Array(16);
    lastInvViewProj = null;
    lastCameraPos = [0, 0, 3];
    // FPS & dirty-render tracking
    fpsFrames = 0;
    fpsLastTime = performance.now();
    currentFps = 60;
    needsRender = true;
    rafScheduled = false;
    activeFadeUntil = 0;
    // DOM Elements
    elModeBadge = document.getElementById("badge-mode");
    elModeDot = document.getElementById("mode-dot");
    elZoomBadge = document.getElementById("badge-zoom");
    elFpsBadge = document.getElementById("badge-fps");
    elCoords = document.getElementById("readout-coords");
    elCountry = document.getElementById("readout-country");
    elHint = document.getElementById("readout-hint");
    elCacheText = document.getElementById("cache-text");
    elSatTooltip = document.getElementById("sat-tooltip");
    lastSyncedStateJson = "";
    lastSatTickMs = 0;
    constructor() {
        this.canvas = document.getElementById("globe-canvas");
        const gl = this.canvas.getContext("webgl2", {
            antialias: true,
            alpha: false,
            powerPreference: "high-performance",
        });
        if (!gl) {
            throw new Error("WebGL 2 is not supported in this browser/QtWebEngine context.");
        }
        this.gl = gl;
        this.globe3D = new Globe3DRenderer(gl, () => this.requestRender());
        this.tiles2D = new Tile2DRenderer(gl, () => {
            this.activeFadeUntil = performance.now() + 200;
            this.requestRender();
        });
        this.satRenderer = new SatelliteRenderer(gl);
        this.overlayRenderer = new OverlayRenderer(gl);
    }
    requestRender() {
        this.needsRender = true;
        if (!this.rafScheduled) {
            this.rafScheduled = true;
            requestAnimationFrame((t) => this.loop(t));
        }
    }
    async start() {
        this.resize();
        window.addEventListener("resize", () => this.resize());
        await Promise.all([
            this.globe3D.init(),
            this.tiles2D.init(),
            this.satRenderer.init(),
            this.overlayRenderer.init(),
        ]);
        this.bindEvents();
        this.refreshCacheStats();
        this.initSatellites();
        this.refreshSavedPlaces();
        window.setInterval(() => this.refreshCacheStats(), 4000);
        window.setInterval(() => this.refreshActiveSatellites(), 1000);
        window.setInterval(() => this.pollControlCommands(), 250);
        window.setInterval(() => this.syncControlState(), 800);
        window.setInterval(() => {
            if (this.showFlights)
                this.refreshFlights();
        }, 4000);
        window.setInterval(() => {
            if (this.showHazards)
                this.refreshHazards();
        }, 60000);
        window.setInterval(() => {
            if (this.focusedSatId ||
                this.jumpAnim ||
                this.chaseSatId ||
                (this.realEarth && this.mode === "3d") ||
                this.liveSatellites.length > 0 ||
                this.showFlights ||
                this.showHazards ||
                (this.showPlaces && this.savedPlaces.length > 0) ||
                this.plottedPoints.length > 0) {
                this.requestRender();
            }
        }, 33);
        window.setInterval(() => this.checkIdleTimers(), 500);
        this.requestRender();
    }
    resize() {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const w = Math.floor(window.innerWidth * dpr);
        const h = Math.floor(window.innerHeight * dpr);
        if (this.canvas.width !== w || this.canvas.height !== h) {
            this.canvas.width = w;
            this.canvas.height = h;
            this.requestRender();
        }
    }
    bindEvents() {
        const wakeHud = () => {
            const now = performance.now();
            this.lastUserActivityMs = now;
            if (this.showHazards)
                this.hazardsLastActiveMs = now;
            if (this.showFlights)
                this.flightsLastActiveMs = now;
            document.body.classList.remove("hud-idle");
        };
        window.addEventListener("mousemove", wakeHud, { passive: true });
        window.addEventListener("mousedown", wakeHud, { passive: true });
        window.addEventListener("wheel", wakeHud, { passive: true });
        window.addEventListener("keydown", wakeHud, { passive: true });
        // Pointer drag & hover
        this.canvas.addEventListener("mousedown", (e) => {
            if (e.button !== 0)
                return;
            this.isDragging = true;
            this.autoRotate = false;
            this.exitSatelliteFocus();
            this.updateToggleUI();
            this.lastPointerX = e.clientX;
            this.lastPointerY = e.clientY;
        });
        window.addEventListener("mouseup", () => {
            this.isDragging = false;
        });
        window.addEventListener("mousemove", (e) => {
            const dx = e.clientX - this.lastPointerX;
            const dy = e.clientY - this.lastPointerY;
            this.lastPointerX = e.clientX;
            this.lastPointerY = e.clientY;
            if (this.isDragging) {
                this.requestRender();
                if (this.mode === "3d") {
                    const sens = 0.28 / Math.pow(2, this.zoom - 1.5);
                    this.targetLon = wrapLon(this.targetLon - dx * sens);
                    this.targetLat = clamp(this.targetLat + dy * sens, -85, 85);
                }
                else {
                    const panned = this.tiles2D.panByPixels(dx, dy, this.targetLat, this.targetLon, this.targetZoom);
                    this.targetLat = clamp(panned.lat, -85, 85);
                    this.targetLon = wrapLon(panned.lon);
                }
            }
            else {
                this.updateCursorPick(e.clientX, e.clientY);
            }
        });
        // Click to select flight (show boarding/destination path) or country in 3D
        this.canvas.addEventListener("click", async (e) => {
            if (this.showFlights && this.flights.length) {
                const pick = this.overlayRenderer.pickOverlay({
                    clientX: e.clientX,
                    clientY: e.clientY,
                    viewportW: window.innerWidth,
                    viewportH: window.innerHeight,
                    mode: this.mode,
                    viewProj: this.lastViewProj,
                    camPos: this.lastCameraPos,
                    centerLat: this.lat,
                    centerLon: this.lon,
                    zoom: this.zoom,
                    flights: this.flights,
                    hazards: [],
                    places: [],
                });
                if (pick?.kind === "flight") {
                    const fl = pick.item;
                    this.focusedFlightHex = fl.hex;
                    this.flightsLastActiveMs = performance.now();
                    const rt = await this.fetchFlightRoute(fl.callsign);
                    this.selectedFlightRoute = rt;
                    if (rt) {
                        this.elHint.textContent = `✈ ${fl.callsign}: ${rt.origin.city || rt.origin.iata} (${rt.origin.iata}) → ${rt.destination.city || rt.destination.iata} (${rt.destination.iata})`;
                    }
                    else {
                        this.elHint.textContent = `✈ ${fl.callsign} — Route unavailable`;
                    }
                    this.requestRender();
                    return;
                }
            }
            if (this.mode === "3d" && this.hoveredCountry) {
                this.selectedCountry =
                    this.selectedCountry?.id === this.hoveredCountry.id ? null : this.hoveredCountry;
                this.requestRender();
            }
        });
        // Wheel zoom with automatic 3D <-> 2D transition
        this.canvas.addEventListener("wheel", (e) => {
            e.preventDefault();
            this.autoRotate = false;
            this.requestRender();
            this.updateToggleUI();
            const delta = -Math.sign(e.deltaY) * Math.min(Math.abs(e.deltaY) * 0.0025, 0.55);
            const prevZoom = this.targetZoom;
            const nextZoom = clamp(prevZoom + delta, MIN_ZOOM_3D, MAX_ZOOM_2D);
            // Zoom toward cursor in 2D mode
            if (this.mode === "2d") {
                const before = this.tiles2D.screenToLatLon(e.clientX, e.clientY, window.innerWidth, window.innerHeight, this.targetLat, this.targetLon, prevZoom);
                this.targetZoom = nextZoom;
                const after = this.tiles2D.screenToLatLon(e.clientX, e.clientY, window.innerWidth, window.innerHeight, this.targetLat, this.targetLon, nextZoom);
                this.targetLat = clamp(this.targetLat + (before.lat - after.lat), -85, 85);
                this.targetLon = wrapLon(this.targetLon + (before.lon - after.lon));
            }
            else {
                // Gently steer toward cursor when zooming in 3D
                if (delta > 0 && this.cursorLat !== null && this.cursorLon !== null) {
                    this.targetLat = clamp(this.targetLat + (this.cursorLat - this.targetLat) * 0.14, -85, 85);
                    this.targetLon = wrapLon(this.targetLon + wrapLon(this.cursorLon - this.targetLon) * 0.14);
                }
                this.targetZoom = nextZoom;
            }
            // Seamless threshold transitions
            if (this.mode === "3d" && this.targetZoom >= TRANSITION_3D_TO_2D_ZOOM) {
                this.switchMode("2d");
            }
            else if (this.mode === "2d" && this.targetZoom < TRANSITION_2D_TO_3D_ZOOM) {
                this.switchMode("3d");
            }
        }, { passive: false });
        // Style switcher
        document.querySelectorAll("#style-switcher .pill").forEach((btn) => {
            btn.addEventListener("click", () => {
                const s = btn.dataset.style;
                if (!s)
                    return;
                this.style = s;
                this.requestRender();
                document.querySelectorAll("#style-switcher .pill").forEach((b) => b.classList.remove("active"));
                btn.classList.add("active");
            });
        });
        // Mode & feature toggles
        document.getElementById("btn-mode-toggle")?.addEventListener("click", () => {
            if (this.mode === "3d") {
                this.targetZoom = Math.max(this.targetZoom, 6.0);
                this.zoom = this.targetZoom;
                this.switchMode("2d");
            }
            else {
                this.targetZoom = Math.min(this.targetZoom, 3.2);
                this.zoom = this.targetZoom;
                this.switchMode("3d");
            }
        });
        document.getElementById("btn-grid")?.addEventListener("click", () => {
            this.showGrid = !this.showGrid;
            this.requestRender();
            this.updateToggleUI();
        });
        document.getElementById("btn-atmo")?.addEventListener("click", () => {
            this.showAtmosphere = !this.showAtmosphere;
            this.requestRender();
            this.updateToggleUI();
        });
        document.getElementById("btn-spin")?.addEventListener("click", () => {
            this.autoRotate = !this.autoRotate;
            this.requestRender();
            this.updateToggleUI();
        });
        document.getElementById("btn-sats")?.addEventListener("click", () => {
            const panel = document.getElementById("sat-panel");
            panel?.classList.toggle("hidden");
            document.getElementById("btn-sats")?.classList.toggle("active", !panel?.classList.contains("hidden"));
        });
        document.getElementById("sat-filter")?.addEventListener("input", () => {
            this.renderSatelliteCatalog();
        });
        // Zoom buttons
        document.getElementById("btn-zoom-in")?.addEventListener("click", () => {
            this.targetZoom = clamp(this.targetZoom + 0.9, MIN_ZOOM_3D, MAX_ZOOM_2D);
            this.requestRender();
            if (this.mode === "3d" && this.targetZoom >= TRANSITION_3D_TO_2D_ZOOM)
                this.switchMode("2d");
        });
        document.getElementById("btn-zoom-out")?.addEventListener("click", () => {
            this.targetZoom = clamp(this.targetZoom - 0.9, MIN_ZOOM_3D, MAX_ZOOM_2D);
            this.requestRender();
            if (this.mode === "2d" && this.targetZoom < TRANSITION_2D_TO_3D_ZOOM)
                this.switchMode("3d");
        });
        document.getElementById("btn-reset")?.addEventListener("click", () => {
            this.exitSatelliteFocus();
            this.chaseSatId = null;
            this.focusedFlightHex = null;
            this.updateAbilitiesUI();
            this.flyTo(20.0, 15.0, 2.1);
        });
        // Vision Mode Switcher (Normal / FLIR / NVG / CRT)
        document.querySelectorAll("#vision-switcher .pill").forEach((btn) => {
            btn.addEventListener("click", () => {
                const v = btn.dataset.vision;
                if (!v)
                    return;
                this.setVisionMode(v);
            });
        });
        // Abilities: Real Earth, Flights, Hazards, Markers, 3D Chase Cam
        document.getElementById("btn-real-earth")?.addEventListener("click", () => {
            this.realEarth = !this.realEarth;
            if (this.realEarth) {
                this.globe3D.ensureChaseEarthTexture();
                if (this.mode !== "3d") {
                    this.targetZoom = Math.min(this.targetZoom, 3.2);
                    this.zoom = this.targetZoom;
                    this.switchMode("3d");
                }
            }
            this.updateAbilitiesUI();
            this.requestRender();
        });
        document.getElementById("btn-flights")?.addEventListener("click", () => {
            this.showFlights = !this.showFlights;
            this.updateAbilitiesUI();
            if (this.showFlights) {
                this.flightsLastActiveMs = performance.now();
                this.refreshFlights();
            }
            else {
                this.flights = [];
                this.focusedFlightHex = null;
            }
            this.requestRender();
        });
        document.getElementById("btn-hazards")?.addEventListener("click", () => {
            this.showHazards = !this.showHazards;
            this.hazardFilter = "all";
            this.updateAbilitiesUI();
            if (this.showHazards) {
                this.hazardsLastActiveMs = performance.now();
                this.refreshHazards();
            }
            else {
                this.hazards = [];
            }
            this.requestRender();
        });
        document.getElementById("btn-places")?.addEventListener("click", () => {
            this.showPlaces = !this.showPlaces;
            this.updateAbilitiesUI();
            if (this.showPlaces)
                this.refreshSavedPlaces();
            this.requestRender();
        });
        document.getElementById("btn-chase")?.addEventListener("click", () => {
            if (this.chaseSatId) {
                this.chaseSatId = null;
                this.updateAbilitiesUI();
                this.requestRender();
                return;
            }
            const targetId = this.focusedSatId || this.activeSatIds[0];
            if (targetId) {
                this.startSatelliteChase(targetId);
            }
            else {
                this.elHint.textContent = "Track a satellite first to enable 3D Chase Cam";
            }
        });
        // Double-Tap to mark & name a coordinate (Home, Office, etc.)
        const placeModal = document.getElementById("place-modal");
        const placeCoordsEl = document.getElementById("place-modal-coords");
        const placeInput = document.getElementById("place-name-input");
        this.canvas.addEventListener("dblclick", (e) => {
            this.updateCursorPick(e.clientX, e.clientY);
            if (this.cursorLat === null || this.cursorLon === null)
                return;
            this.pendingMarkCoord = { lat: this.cursorLat, lon: this.cursorLon };
            placeCoordsEl.textContent = `${this.cursorLat.toFixed(4)}°, ${this.cursorLon.toFixed(4)}°`;
            placeInput.value = "";
            placeModal.style.left = `${Math.min(e.clientX + 12, window.innerWidth - 260)}px`;
            placeModal.style.top = `${Math.min(e.clientY + 12, window.innerHeight - 140)}px`;
            placeModal.classList.remove("hidden");
            placeInput.focus();
        });
        const saveMarkedPlace = async () => {
            const name = placeInput.value.trim();
            if (!name || !this.pendingMarkCoord)
                return;
            placeModal.classList.add("hidden");
            const res = await fetch("/api/abilities/places", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    op: "save",
                    name,
                    lat: this.pendingMarkCoord.lat,
                    lon: this.pendingMarkCoord.lon,
                    zoom: Math.max(this.zoom, 16.0),
                }),
            });
            if (res.ok) {
                this.showPlaces = true;
                this.updateAbilitiesUI();
                await this.refreshSavedPlaces();
                this.elHint.textContent = `Saved marker "${name}" (${this.pendingMarkCoord.lat.toFixed(3)}°, ${this.pendingMarkCoord.lon.toFixed(3)}°)`;
            }
            this.pendingMarkCoord = null;
        };
        document.getElementById("btn-place-save")?.addEventListener("click", saveMarkedPlace);
        document.getElementById("btn-place-cancel")?.addEventListener("click", () => {
            placeModal.classList.add("hidden");
            this.pendingMarkCoord = null;
        });
        placeInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter")
                saveMarkedPlace();
            if (e.key === "Escape") {
                placeModal.classList.add("hidden");
                this.pendingMarkCoord = null;
            }
        });
        // Cache controls
        document.getElementById("cache-pill")?.addEventListener("click", (e) => {
            if (e.target.id === "btn-cache-clear")
                return;
            this.refreshCacheStats();
        });
        document.getElementById("btn-cache-clear")?.addEventListener("click", async (e) => {
            e.stopPropagation();
            const res = await fetch("/api/cache/clear", { method: "POST" });
            if (res.ok) {
                const stats = (await res.json());
                this.renderCacheStats(stats);
            }
        });
        // Geocode search
        const searchInput = document.getElementById("search-input");
        const searchBtn = document.getElementById("search-btn");
        const runSearch = async () => {
            const q = searchInput.value.trim();
            if (!q)
                return;
            const res = await fetch(`/api/geocode?q=${encodeURIComponent(q)}&lat=${this.lat.toFixed(5)}&lon=${this.lon.toFixed(5)}`);
            if (!res.ok)
                return;
            const data = (await res.json());
            this.renderSearchResults(data.results || []);
        };
        searchBtn.addEventListener("click", runSearch);
        searchInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter")
                runSearch();
            if (e.key === "Escape")
                document.getElementById("search-results")?.classList.add("hidden");
        });
        // Keyboard shortcuts
        window.addEventListener("keydown", (e) => {
            if (e.key === "F11") {
                e.preventDefault();
                fetch("/api/control", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ action: "fullscreen", value: "toggle" }),
                }).catch(() => { });
                return;
            }
            const activeEl = document.activeElement;
            if (activeEl === searchInput || activeEl?.id === "place-name-input" || activeEl?.id === "sat-filter")
                return;
            if (e.key.toLowerCase() === "m")
                document.getElementById("btn-mode-toggle")?.click();
            if (e.key.toLowerCase() === "g")
                document.getElementById("btn-grid")?.click();
            if (e.key.toLowerCase() === "a")
                document.getElementById("btn-atmo")?.click();
            if (e.key.toLowerCase() === "r")
                document.getElementById("btn-spin")?.click();
        });
    }
    renderSearchResults(results) {
        const box = document.getElementById("search-results");
        if (!results.length) {
            box.classList.add("hidden");
            return;
        }
        box.innerHTML = "";
        for (const item of results) {
            const row = document.createElement("div");
            row.className = "search-item";
            const nameSpan = document.createElement("span");
            nameSpan.textContent = item.name;
            const typeSpan = document.createElement("span");
            typeSpan.className = "search-item-type";
            typeSpan.textContent = item.type;
            row.appendChild(nameSpan);
            row.appendChild(typeSpan);
            row.addEventListener("click", () => {
                box.classList.add("hidden");
                this.flyTo(item.lat, item.lon, item.zoom);
            });
            box.appendChild(row);
        }
        box.classList.remove("hidden");
    }
    flyTo(lat, lon, zoom) {
        this.autoRotate = false;
        this.targetLat = clamp(lat, -85, 85);
        this.targetLon = wrapLon(lon);
        this.targetZoom = clamp(zoom, MIN_ZOOM_3D, MAX_ZOOM_2D);
        if (this.targetZoom >= TRANSITION_3D_TO_2D_ZOOM && this.mode === "3d") {
            this.lat = this.targetLat;
            this.lon = this.targetLon;
            this.zoom = this.targetZoom;
            this.switchMode("2d");
        }
        else if (this.targetZoom < TRANSITION_2D_TO_3D_ZOOM && this.mode === "2d") {
            this.switchMode("3d");
        }
        this.updateToggleUI();
        this.requestRender();
    }
    switchMode(next) {
        if (this.mode === next)
            return;
        this.mode = next;
        this.requestRender();
        this.elModeBadge.textContent = next === "3d" ? "3D WEBGL2" : "2D STREET TILES";
        this.elModeBadge.classList.toggle("is-2d", next === "2d");
        this.elModeDot.classList.toggle("mode-2d", next === "2d");
        this.elHint.textContent =
            next === "3d"
                ? "Scroll past Z 5.0 to enter 2D street-level tiles"
                : "2D WebGL2 Tiles (cached in .caches) — zoom out < Z 4.45 for 3D";
    }
    updateToggleUI() {
        document.getElementById("btn-grid")?.classList.toggle("active", this.showGrid);
        document.getElementById("btn-atmo")?.classList.toggle("active", this.showAtmosphere);
        document.getElementById("btn-spin")?.classList.toggle("active", this.autoRotate);
    }
    updateCursorPick(clientX, clientY) {
        const prevHoverId = this.hoveredCountry?.id ?? null;
        if (this.mode === "3d") {
            if (!this.lastInvViewProj)
                return;
            const ndcX = (clientX / window.innerWidth) * 2 - 1;
            const ndcY = 1 - (clientY / window.innerHeight) * 2;
            const hit = this.globe3D.pickLatLon(ndcX, ndcY, this.lastInvViewProj, this.lastCameraPos);
            if (hit) {
                this.cursorLat = hit.lat;
                this.cursorLon = hit.lon;
                this.hoveredCountry = this.globe3D.pickCountry(hit.lat, hit.lon);
            }
            else {
                this.cursorLat = null;
                this.cursorLon = null;
                this.hoveredCountry = null;
            }
        }
        else {
            const pt = this.tiles2D.screenToLatLon(clientX, clientY, window.innerWidth, window.innerHeight, this.lat, this.lon, this.zoom);
            this.cursorLat = pt.lat;
            this.cursorLon = pt.lon;
            this.hoveredCountry = this.globe3D.pickCountry(pt.lat, pt.lon);
        }
        if ((this.hoveredCountry?.id ?? null) !== prevHoverId) {
            this.requestRender();
        }
        if (this.cursorLat !== null && this.cursorLon !== null) {
            this.elCoords.textContent = `${this.cursorLat.toFixed(4)}°, ${this.cursorLon.toFixed(4)}°`;
        }
        else {
            this.elCoords.textContent = "SPACE";
        }
        this.elCountry.textContent = this.hoveredCountry
            ? `${this.hoveredCountry.name} (${this.hoveredCountry.id})`
            : "—";
        // Satellite & orbital track hover detection
        const satPick = this.satRenderer.pickSatellite(this.liveSatellites, clientX, clientY, window.innerWidth, window.innerHeight, this.mode, this.lastViewProj, this.lastCameraPos, this.lat, this.lon, this.zoom);
        const nextSatId = satPick?.sat.id ?? null;
        if (nextSatId !== this.hoveredSatId) {
            this.hoveredSatId = nextSatId;
            this.requestRender();
        }
        if (satPick) {
            const s = satPick.sat;
            this.elSatTooltip.innerHTML =
                `<div class="sat-tooltip-header">` +
                    `<span class="sat-tooltip-dot" style="background:${s.color};box-shadow:0 0 8px ${s.color}"></span>` +
                    `<span>${s.name}</span>` +
                    `</div>` +
                    `<div class="sat-tooltip-row"><span class="lbl">LAT</span><span class="val">${s.current.lat.toFixed(4)}°</span></div>` +
                    `<div class="sat-tooltip-row"><span class="lbl">LON</span><span class="val">${s.current.lon.toFixed(4)}°</span></div>` +
                    `<div class="sat-tooltip-row"><span class="lbl">ALT</span><span class="val">${s.current.alt_km.toFixed(1)} km</span></div>`;
            this.elSatTooltip.classList.remove("hidden");
            const pad = 14;
            const tipW = this.elSatTooltip.offsetWidth || 200;
            const tipH = this.elSatTooltip.offsetHeight || 96;
            const left = Math.min(clientX + pad, window.innerWidth - tipW - 10);
            const top = Math.min(clientY + pad, window.innerHeight - tipH - 10);
            this.elSatTooltip.style.left = `${Math.max(10, left)}px`;
            this.elSatTooltip.style.top = `${Math.max(10, top)}px`;
        }
        else {
            const ovPick = this.overlayRenderer.pickOverlay({
                clientX,
                clientY,
                viewportW: window.innerWidth,
                viewportH: window.innerHeight,
                mode: this.mode,
                viewProj: this.lastViewProj,
                camPos: this.lastCameraPos,
                centerLat: this.lat,
                centerLon: this.lon,
                zoom: this.zoom,
                flights: this.flights,
                hazards: this.hazards,
                places: this.showPlaces ? this.savedPlaces : [],
                plottedPoints: this.plottedPoints,
            });
            if (ovPick) {
                if (ovPick.kind === "flight") {
                    this.flightsLastActiveMs = performance.now();
                    const f = ovPick.item;
                    const cachedRt = this.flightRoutes.get(f.callsign);
                    if (cachedRt === undefined) {
                        this.fetchFlightRoute(f.callsign).then((rt) => {
                            if (rt && !this.elSatTooltip.classList.contains("hidden")) {
                                const row = this.elSatTooltip.querySelector(".flight-route-val");
                                if (row)
                                    row.textContent = `${rt.origin.iata} → ${rt.destination.city || rt.destination.iata} (${rt.destination.iata})`;
                            }
                        });
                    }
                    const routeStr = cachedRt
                        ? `${cachedRt.origin.iata} → ${cachedRt.destination.city || cachedRt.destination.iata} (${cachedRt.destination.iata})`
                        : "Looking up...";
                    this.elSatTooltip.innerHTML =
                        `<div class="sat-tooltip-header"><span class="sat-tooltip-dot" style="background:#facc15;box-shadow:0 0 8px #facc15"></span><span>✈ ${f.callsign}</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">ROUTE</span><span class="val flight-route-val">${routeStr}</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">ALT</span><span class="val">${Math.round(f.alt_ft)} ft (${f.alt_km} km)</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">SPD</span><span class="val">${f.speed_kts} kts</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">HDG</span><span class="val">${Math.round(f.track_deg)}°</span></div>`;
                }
                else if (ovPick.kind === "hazard") {
                    this.hazardsLastActiveMs = performance.now();
                    const h = ovPick.item;
                    const col = h.category === "earthquake" ? "#ef4444" : h.category === "cyclone" ? "#38bdf8" : h.category === "volcano" ? "#ec4899" : "#f97316";
                    const icon = h.category === "earthquake" ? "🌊" : h.category === "cyclone" ? "🌀" : h.category === "volcano" ? "🌋" : "🔥";
                    this.elSatTooltip.innerHTML =
                        `<div class="sat-tooltip-header"><span class="sat-tooltip-dot" style="background:${col};box-shadow:0 0 8px ${col}"></span><span>${icon} ${h.title}</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">LOC</span><span class="val">${h.lat.toFixed(2)}°, ${h.lon.toFixed(2)}°</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">TIME</span><span class="val">${h.time_utc || "Live"}</span></div>`;
                }
                else if (ovPick.kind === "point") {
                    const pt = ovPick.item;
                    this.elSatTooltip.innerHTML =
                        `<div class="sat-tooltip-header"><span class="sat-tooltip-dot" style="background:#22e6ff;box-shadow:0 0 8px #22e6ff"></span><span>📡 ${pt.label}</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">LAT</span><span class="val">${pt.lat.toFixed(5)}°</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">LON</span><span class="val">${pt.lon.toFixed(5)}°</span></div>`;
                }
                else {
                    const p = ovPick.item;
                    this.elSatTooltip.innerHTML =
                        `<div class="sat-tooltip-header"><span class="sat-tooltip-dot" style="background:#2dd4bf;box-shadow:0 0 8px #2dd4bf"></span><span>📍 ${p.name}</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">LAT</span><span class="val">${p.lat.toFixed(4)}°</span></div>` +
                            `<div class="sat-tooltip-row"><span class="lbl">LON</span><span class="val">${p.lon.toFixed(4)}°</span></div>`;
                }
                this.elSatTooltip.classList.remove("hidden");
                const pad = 14;
                const tipW = this.elSatTooltip.offsetWidth || 210;
                const tipH = this.elSatTooltip.offsetHeight || 96;
                this.elSatTooltip.style.left = `${Math.max(10, Math.min(clientX + pad, window.innerWidth - tipW - 10))}px`;
                this.elSatTooltip.style.top = `${Math.max(10, Math.min(clientY + pad, window.innerHeight - tipH - 10))}px`;
            }
            else {
                this.elSatTooltip.classList.add("hidden");
            }
        }
    }
    async refreshCacheStats() {
        try {
            const res = await fetch("/api/cache/stats");
            if (!res.ok)
                return;
            const stats = (await res.json());
            this.renderCacheStats(stats);
        }
        catch {
            // Ignore transient network errors
        }
    }
    renderCacheStats(stats) {
        const mb = (stats.total_bytes / (1024 * 1024)).toFixed(1);
        this.elCacheText.textContent = `CACHE: ${stats.total_tiles} tiles (${mb} MB) · ${stats.session_hits}H/${stats.session_misses}M`;
    }
    async initSatellites() {
        try {
            const res = await fetch("/api/satellites");
            if (res.ok) {
                const data = (await res.json());
                this.satCatalog = data.satellites || [];
                this.renderSatelliteCatalog();
            }
        }
        catch {
            // Ignore startup errors
        }
        await this.refreshActiveSatellites();
    }
    async refreshActiveSatellites() {
        try {
            const prevIds = this.activeSatIds.join(",");
            const res = await fetch("/api/satellites/active");
            if (!res.ok)
                return;
            const data = (await res.json());
            this.activeSatIds = data.active_ids || [];
            this.liveSatellites = data.satellites || [];
            if (this.focusedSatId && !this.activeSatIds.includes(this.focusedSatId)) {
                this.exitSatelliteFocus();
            }
            this.renderActiveSatellites();
            this.renderSatelliteCatalog();
            if (this.liveSatellites.length > 0 || prevIds !== this.activeSatIds.join(",")) {
                this.requestRender();
            }
        }
        catch {
            // Ignore transient errors
        }
    }
    async setActiveSatellites(ids) {
        const capped = ids.slice(0, 5);
        const res = await fetch("/api/satellites/active", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids: capped }),
        });
        if (res.ok) {
            const data = (await res.json());
            this.activeSatIds = data.active_ids || [];
            this.liveSatellites = data.satellites || [];
            this.renderActiveSatellites();
            this.renderSatelliteCatalog();
            this.requestRender();
        }
    }
    renderActiveSatellites() {
        const btn = document.getElementById("btn-sats");
        const badge = document.getElementById("sat-count-badge");
        const list = document.getElementById("sat-active-list");
        if (btn)
            btn.textContent = `Satellites (${this.activeSatIds.length}/5)`;
        if (badge)
            badge.textContent = `${this.activeSatIds.length} / 5`;
        if (!list)
            return;
        list.innerHTML = "";
        for (const sat of this.liveSatellites) {
            const row = document.createElement("div");
            row.className = "sat-active-item";
            const left = document.createElement("div");
            left.style.display = "flex";
            left.style.alignItems = "center";
            left.style.gap = "6px";
            const dot = document.createElement("span");
            dot.className = "sat-dot";
            dot.style.background = sat.color;
            dot.style.boxShadow = `0 0 8px ${sat.color}`;
            const name = document.createElement("span");
            name.textContent = sat.name;
            left.appendChild(dot);
            left.appendChild(name);
            const right = document.createElement("div");
            right.style.display = "flex";
            right.style.alignItems = "center";
            right.style.gap = "6px";
            const alt = document.createElement("span");
            alt.className = "sat-meta";
            alt.textContent = `${Math.round(sat.current.alt_km)} km`;
            const rm = document.createElement("button");
            rm.className = "sat-remove-btn";
            rm.textContent = "✕";
            rm.title = "Stop tracking";
            rm.addEventListener("click", (e) => {
                e.stopPropagation();
                this.setActiveSatellites(this.activeSatIds.filter((id) => id !== sat.id));
            });
            right.appendChild(alt);
            right.appendChild(rm);
            row.appendChild(left);
            row.appendChild(right);
            row.addEventListener("click", () => {
                this.flyTo(sat.current.lat, sat.current.lon, this.mode === "3d" ? 2.6 : 6.0);
            });
            list.appendChild(row);
        }
    }
    renderSatelliteCatalog() {
        const list = document.getElementById("sat-catalog-list");
        const filterEl = document.getElementById("sat-filter");
        if (!list)
            return;
        const q = (filterEl?.value || "").trim().toLowerCase();
        list.innerHTML = "";
        const filtered = q
            ? this.satCatalog.filter((s) => s.name.toLowerCase().includes(q) || s.id.toLowerCase().includes(q))
            : this.satCatalog;
        for (const sat of filtered) {
            const isActive = this.activeSatIds.includes(sat.id);
            const row = document.createElement("div");
            row.className = `sat-catalog-item${isActive ? " is-active" : ""}`;
            const nameSpan = document.createElement("span");
            nameSpan.textContent = sat.name;
            const idSpan = document.createElement("span");
            idSpan.className = "sat-meta";
            idSpan.textContent = isActive ? "TRACKING" : sat.id;
            row.appendChild(nameSpan);
            row.appendChild(idSpan);
            row.addEventListener("click", () => {
                if (isActive) {
                    this.setActiveSatellites(this.activeSatIds.filter((id) => id !== sat.id));
                }
                else if (this.activeSatIds.length < 5) {
                    this.setActiveSatellites([...this.activeSatIds, sat.id]);
                }
            });
            list.appendChild(row);
        }
    }
    loop(nowMs) {
        this.rafScheduled = false;
        const gl = this.gl;
        const t = nowMs * 0.001;
        // Smoothly interpolate live satellite positions along their orbital tracks (~30 Hz in focus mode)
        if (this.liveSatellites.length > 0 && nowMs - this.lastSatTickMs >= 33) {
            this.lastSatTickMs = nowMs;
            const moved = this.satRenderer.updatePositionsFromTime(this.liveSatellites, Date.now() / 1000);
            if (moved && (this.focusedSatId || this.jumpAnim)) {
                this.needsRender = true;
            }
        }
        if (this.jumpAnim) {
            const anim = this.jumpAnim;
            const targetSat = anim.targetSatId
                ? this.liveSatellites.find((s) => s.id === anim.targetSatId)
                : undefined;
            if (anim.targetSatId && !targetSat) {
                this.jumpAnim = null;
            }
            else {
                const destLat = targetSat ? targetSat.current.lat : (anim.targetLat ?? this.lat);
                const destLon = targetSat ? targetSat.current.lon : (anim.targetLon ?? this.lon);
                const destZoom = targetSat ? FOCUS_2D_ZOOM : (anim.targetZoom ?? FOCUS_2D_ZOOM);
                const elapsed = nowMs - anim.phaseStartMs;
                if (anim.phase === "zoom_out") {
                    const p = clamp(elapsed / 550, 0, 1);
                    const e = easeInOutCubic(p);
                    this.zoom = anim.startZoom + (JUMP_OUT_ZOOM - anim.startZoom) * e;
                    this.targetZoom = this.zoom;
                    if (this.mode === "2d" && this.zoom < TRANSITION_2D_TO_3D_ZOOM) {
                        this.switchMode("3d");
                    }
                    if (p >= 1) {
                        anim.phase = "travel";
                        anim.phaseStartMs = nowMs;
                        anim.startLat = this.lat;
                        anim.startLon = this.lon;
                    }
                }
                else if (anim.phase === "travel") {
                    const p = clamp(elapsed / 900, 0, 1);
                    const e = easeInOutCubic(p);
                    const dLat = destLat - anim.startLat;
                    const dLon = wrapLon(destLon - anim.startLon);
                    this.lat = clamp(anim.startLat + dLat * e, -85, 85);
                    this.lon = wrapLon(anim.startLon + dLon * e);
                    this.targetLat = this.lat;
                    this.targetLon = this.lon;
                    if (p >= 1) {
                        anim.phase = "zoom_in";
                        anim.phaseStartMs = nowMs;
                    }
                }
                else if (anim.phase === "zoom_in") {
                    const p = clamp(elapsed / 650, 0, 1);
                    const e = easeInOutCubic(p);
                    this.lat = destLat;
                    this.lon = destLon;
                    this.targetLat = this.lat;
                    this.targetLon = this.lon;
                    this.zoom = JUMP_OUT_ZOOM + (destZoom - JUMP_OUT_ZOOM) * e;
                    this.targetZoom = this.zoom;
                    if (this.mode === "3d" && this.zoom >= TRANSITION_3D_TO_2D_ZOOM) {
                        this.switchMode("2d");
                    }
                    if (p >= 1) {
                        if (anim.targetSatId && targetSat) {
                            this.focusedSatId = anim.targetSatId;
                            this.elHint.textContent = `FOCUS: ${targetSat.name} — 2D orbital lock (drag to exit)`;
                        }
                        else if (anim.label) {
                            this.elHint.textContent = anim.label;
                        }
                        this.jumpAnim = null;
                    }
                }
                this.needsRender = true;
            }
        }
        else if (this.focusedSatId) {
            const sat = this.liveSatellites.find((s) => s.id === this.focusedSatId);
            if (sat) {
                this.targetLat = clamp(sat.current.lat, -85, 85);
                this.targetLon = wrapLon(sat.current.lon);
                // Once close to target, lock directly to keep satellite dead-center as background glides
                if (Math.abs(this.targetLat - this.lat) < 0.15 && Math.abs(wrapLon(this.targetLon - this.lon)) < 0.15) {
                    this.lat = this.targetLat;
                    this.lon = this.targetLon;
                }
                if (this.mode === "3d" && this.zoom >= TRANSITION_3D_TO_2D_ZOOM) {
                    this.switchMode("2d");
                }
                this.needsRender = true;
            }
        }
        if (this.autoRotate && this.mode === "3d" && !this.isDragging && !this.focusedSatId && !this.jumpAnim) {
            this.targetLon = wrapLon(this.targetLon + 0.08);
        }
        // Smooth camera damping
        const lerp = 0.16;
        const dLat = this.targetLat - this.lat;
        const dLon = wrapLon(this.targetLon - this.lon);
        const dZoom = this.targetZoom - this.zoom;
        const isMoving = Math.abs(dLat) > 1e-4 || Math.abs(dLon) > 1e-4 || Math.abs(dZoom) > 1e-4;
        if (isMoving) {
            this.lat += dLat * lerp;
            this.lon = wrapLon(this.lon + dLon * lerp);
            this.zoom += dZoom * lerp;
            this.needsRender = true;
        }
        const shouldRender = this.needsRender ||
            isMoving ||
            (this.autoRotate && this.mode === "3d") ||
            nowMs < this.activeFadeUntil;
        if (!shouldRender) {
            return;
        }
        this.needsRender = false;
        gl.viewport(0, 0, this.canvas.width, this.canvas.height);
        gl.clearColor(0.016, 0.016, 0.032, 1.0);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        if (this.mode === "3d") {
            let camPos;
            let lookTarget = [0, 0, 0];
            let camUp = [0, 1, 0];
            const chaseSat = this.chaseSatId ? this.liveSatellites.find((s) => s.id === this.chaseSatId) : undefined;
            if (chaseSat) {
                const pose = this.satRenderer.getChasePose(chaseSat);
                if (this.chaseTransition) {
                    const ct = this.chaseTransition;
                    const p = clamp((nowMs - ct.startMs) / ct.durationMs, 0, 1);
                    const e = easeInOutCubic(p);
                    const lerpV = (a, b) => [
                        a[0] + (b[0] - a[0]) * e,
                        a[1] + (b[1] - a[1]) * e,
                        a[2] + (b[2] - a[2]) * e,
                    ];
                    camPos = lerpV(ct.fromEye, pose.eye);
                    lookTarget = lerpV(ct.fromTarget, pose.target);
                    camUp = lerpV(ct.fromUp, pose.up);
                    if (p >= 1) {
                        this.chaseTransition = null;
                    }
                    else {
                        this.needsRender = true;
                    }
                }
                else {
                    camPos = pose.eye;
                    lookTarget = pose.target;
                    camUp = pose.up;
                }
            }
            else {
                const dist = zoom3DToDistance(this.zoom);
                camPos = latLonToVec3(this.lat, this.lon, dist);
            }
            this.lastLookTarget = lookTarget;
            this.lastCameraUp = camUp;
            const aspect = this.canvas.width / Math.max(1, this.canvas.height);
            const proj = mat4Perspective((42 * Math.PI) / 180, aspect, 0.02, 100.0);
            const view = mat4LookAt(camPos, lookTarget, camUp);
            const viewProj = mat4Multiply(proj, view);
            this.lastCameraPos = camPos;
            this.lastViewProj = viewProj;
            this.lastInvViewProj = mat4Invert(viewProj);
            this.globe3D.render({
                viewProj,
                cameraPos: camPos,
                time: t,
                pixelRatio: Math.min(window.devicePixelRatio || 1, 2),
                style: this.style,
                visionMode: this.visionMode,
                chaseEarth: this.realEarth || Boolean(chaseSat),
                showGrid: this.showGrid,
                showAtmosphere: this.showAtmosphere,
                hoveredCountry: this.hoveredCountry,
                selectedCountry: this.selectedCountry,
            });
            this.overlayRenderer.render3D({
                viewProj,
                camPos,
                time: t,
                flights: this.showFlights ? this.flights : [],
                hazards: this.showHazards ? this.hazards : [],
                places: this.showPlaces ? this.savedPlaces : [],
                plottedPoints: this.plottedPoints,
                focusedFlightHex: this.focusedFlightHex,
                selectedFlightRoute: this.showFlights ? this.selectedFlightRoute : null,
            });
            this.satRenderer.render3D(this.liveSatellites, viewProj, camPos, this.hoveredSatId);
        }
        else {
            this.tiles2D.render({
                viewportW: window.innerWidth,
                viewportH: window.innerHeight,
                centerLat: this.lat,
                centerLon: this.lon,
                zoom: this.zoom,
                style: this.style,
                visionMode: this.visionMode,
                time: t,
            });
            this.overlayRenderer.render2D({
                viewportW: window.innerWidth,
                viewportH: window.innerHeight,
                centerLat: this.lat,
                centerLon: this.lon,
                zoom: this.zoom,
                time: t,
                flights: this.showFlights ? this.flights : [],
                hazards: this.showHazards ? this.hazards : [],
                places: this.showPlaces ? this.savedPlaces : [],
                plottedPoints: this.plottedPoints,
                focusedFlightHex: this.focusedFlightHex,
                selectedFlightRoute: this.showFlights ? this.selectedFlightRoute : null,
            });
            this.satRenderer.render2D(this.liveSatellites, window.innerWidth, window.innerHeight, this.lat, this.lon, this.zoom, this.hoveredSatId);
        }
        // HUD readouts
        this.elZoomBadge.textContent = `Z ${this.zoom.toFixed(2)}`;
        this.fpsFrames++;
        if (nowMs - this.fpsLastTime >= 500) {
            this.currentFps = Math.round((this.fpsFrames * 1000) / (nowMs - this.fpsLastTime));
            this.elFpsBadge.textContent = `${this.currentFps} FPS`;
            this.fpsFrames = 0;
            this.fpsLastTime = nowMs;
        }
        if (isMoving || (this.autoRotate && this.mode === "3d") || nowMs < this.activeFadeUntil || this.jumpAnim !== null) {
            this.rafScheduled = true;
            requestAnimationFrame((nt) => this.loop(nt));
        }
    }
    async pollControlCommands() {
        try {
            const res = await fetch("/api/control/pending");
            if (!res.ok)
                return;
            const data = (await res.json());
            const cmds = data.commands || [];
            if (!cmds.length)
                return;
            this.lastUserActivityMs = performance.now();
            document.body.classList.remove("hud-idle");
            for (const cmd of cmds) {
                const action = String(cmd.action || "").toLowerCase();
                if (action === "plot_point") {
                    this.exitSatelliteFocus();
                    const lat = clamp(Number(cmd.lat ?? this.targetLat), -85, 85);
                    const lon = wrapLon(Number(cmd.lon ?? this.targetLon));
                    const label = String(cmd.label || cmd.place_name || `${lat.toFixed(5)}, ${lon.toFixed(5)}`);
                    const id = String(cmd.id || label.toLowerCase().replace(/\s+/g, "_"));
                    this.plottedPoints = [
                        ...this.plottedPoints.filter((p) => p.id !== id),
                        { id, label, lat, lon, createdAt: performance.now() },
                    ];
                    this.elHint.textContent = `📡 PLOTTED ${label} (${lat.toFixed(5)}°, ${lon.toFixed(5)}°)`;
                    if (cmd.fly !== false) {
                        const zoom = cmd.zoom !== undefined ? Number(cmd.zoom) : 15.5;
                        const farMove = Math.abs(lat - this.lat) > 8 || Math.abs(wrapLon(lon - this.lon)) > 8;
                        if ((cmd.jump || this.mode === "2d") && farMove && zoom >= TRANSITION_3D_TO_2D_ZOOM) {
                            this.autoRotate = false;
                            this.jumpAnim = {
                                targetLat: lat,
                                targetLon: lon,
                                targetZoom: clamp(zoom, MIN_ZOOM_3D, MAX_ZOOM_2D),
                                label,
                                phase: this.mode === "2d" || this.zoom > JUMP_OUT_ZOOM + 0.5 ? "zoom_out" : "travel",
                                phaseStartMs: performance.now(),
                                startLat: this.lat,
                                startLon: this.lon,
                                startZoom: this.zoom,
                            };
                        }
                        else {
                            this.flyTo(lat, lon, zoom);
                        }
                    }
                    this.requestRender();
                }
                else if (action === "clear_points") {
                    const targetId = cmd.id ? String(cmd.id).toLowerCase().replace(/\s+/g, "_") : "";
                    this.plottedPoints = targetId ? this.plottedPoints.filter((p) => p.id !== targetId) : [];
                    this.requestRender();
                }
                else if (action === "fly_to") {
                    if (this.showHazards)
                        this.hazardsLastActiveMs = performance.now();
                    if (this.showFlights)
                        this.flightsLastActiveMs = performance.now();
                    this.exitSatelliteFocus();
                    const lat = Number(cmd.lat ?? this.targetLat);
                    const lon = Number(cmd.lon ?? this.targetLon);
                    const zoom = cmd.zoom !== undefined ? Number(cmd.zoom) : this.targetZoom;
                    const farMove = Math.abs(lat - this.lat) > 8 || Math.abs(wrapLon(lon - this.lon)) > 8;
                    if ((cmd.jump || this.mode === "2d") && farMove && zoom >= TRANSITION_3D_TO_2D_ZOOM) {
                        this.autoRotate = false;
                        this.jumpAnim = {
                            targetLat: clamp(lat, -85, 85),
                            targetLon: wrapLon(lon),
                            targetZoom: clamp(zoom, MIN_ZOOM_3D, MAX_ZOOM_2D),
                            label: cmd.label ? String(cmd.label) : undefined,
                            phase: this.mode === "2d" || this.zoom > JUMP_OUT_ZOOM + 0.5 ? "zoom_out" : "travel",
                            phaseStartMs: performance.now(),
                            startLat: this.lat,
                            startLon: this.lon,
                            startZoom: this.zoom,
                        };
                        this.requestRender();
                    }
                    else {
                        this.flyTo(lat, lon, zoom);
                    }
                }
                else if (action === "set_style") {
                    const s = String(cmd.style || "").toLowerCase();
                    if (["dark", "street", "satellite", "hybrid"].includes(s)) {
                        this.style = s;
                        this.requestRender();
                        document.querySelectorAll("#style-switcher .pill").forEach((b) => {
                            b.classList.toggle("active", b.dataset.style === s);
                        });
                    }
                }
                else if (action === "set_mode") {
                    const m = String(cmd.mode || "toggle").toLowerCase();
                    if (m === "toggle") {
                        document.getElementById("btn-mode-toggle")?.click();
                    }
                    else if (m === "2d" && this.mode !== "2d") {
                        this.targetZoom = Math.max(this.targetZoom, 6.0);
                        this.zoom = this.targetZoom;
                        this.switchMode("2d");
                    }
                    else if (m === "3d" && this.mode !== "3d") {
                        this.targetZoom = Math.min(this.targetZoom, 3.2);
                        this.zoom = this.targetZoom;
                        this.switchMode("3d");
                    }
                }
                else if (action === "zoom_in") {
                    document.getElementById("btn-zoom-in")?.click();
                }
                else if (action === "zoom_out") {
                    document.getElementById("btn-zoom-out")?.click();
                }
                else if (action === "set_zoom") {
                    const z = clamp(Number(cmd.zoom ?? this.targetZoom), MIN_ZOOM_3D, MAX_ZOOM_2D);
                    this.flyTo(this.targetLat, this.targetLon, z);
                }
                else if (action === "reset") {
                    document.getElementById("btn-reset")?.click();
                }
                else if (action === "set_grid") {
                    const val = cmd.value;
                    this.showGrid = val === "toggle" ? !this.showGrid : Boolean(val);
                    this.requestRender();
                    this.updateToggleUI();
                }
                else if (action === "set_atmosphere") {
                    const val = cmd.value;
                    this.showAtmosphere = val === "toggle" ? !this.showAtmosphere : Boolean(val);
                    this.requestRender();
                    this.updateToggleUI();
                }
                else if (action === "set_spin") {
                    const val = cmd.value;
                    this.autoRotate = val === "toggle" ? !this.autoRotate : Boolean(val);
                    this.requestRender();
                    this.updateToggleUI();
                }
                else if (action === "satellites_panel") {
                    const panel = document.getElementById("sat-panel");
                    const val = cmd.value;
                    const open = val === "toggle" ? panel?.classList.contains("hidden") : Boolean(val);
                    panel?.classList.toggle("hidden", !open);
                    document.getElementById("btn-sats")?.classList.toggle("active", Boolean(open));
                }
                else if (action === "focus_satellite") {
                    const satId = String(cmd.satellite_id || "").toLowerCase();
                    await this.startSatelliteFocus(satId);
                }
                else if (action === "unfocus_satellite") {
                    this.exitSatelliteFocus();
                }
                else if (action === "refresh_satellites") {
                    await this.refreshActiveSatellites();
                    this.requestRender();
                }
                else if (action === "set_vision") {
                    const v = String(cmd.vision || "normal").toLowerCase();
                    if (["normal", "flir", "nvg", "crt"].includes(v))
                        this.setVisionMode(v);
                }
                else if (action === "set_flights") {
                    const val = cmd.value;
                    this.showFlights = val === "toggle" ? !this.showFlights : Boolean(val);
                    this.updateAbilitiesUI();
                    if (this.showFlights) {
                        this.flightsLastActiveMs = performance.now();
                        await this.refreshFlights();
                    }
                    else {
                        this.flights = [];
                        this.focusedFlightHex = null;
                    }
                    this.requestRender();
                }
                else if (action === "focus_flight") {
                    this.showFlights = true;
                    this.flightsLastActiveMs = performance.now();
                    this.focusedFlightHex = cmd.hex ? String(cmd.hex) : null;
                    this.selectedFlightRoute = cmd.route ?? null;
                    this.updateAbilitiesUI();
                    this.exitSatelliteFocus();
                    const lat = Number(cmd.lat ?? this.lat);
                    const lon = Number(cmd.lon ?? this.lon);
                    const zoom = Number(cmd.zoom ?? 7.8);
                    const farMove = Math.abs(lat - this.lat) > 8 || Math.abs(wrapLon(lon - this.lon)) > 8;
                    if ((cmd.jump || this.mode === "2d") && farMove && zoom >= TRANSITION_3D_TO_2D_ZOOM) {
                        this.autoRotate = false;
                        this.jumpAnim = {
                            targetLat: clamp(lat, -85, 85),
                            targetLon: wrapLon(lon),
                            targetZoom: clamp(zoom, MIN_ZOOM_3D, MAX_ZOOM_2D),
                            label: cmd.label ? String(cmd.label) : undefined,
                            phase: this.mode === "2d" || this.zoom > JUMP_OUT_ZOOM + 0.5 ? "zoom_out" : "travel",
                            phaseStartMs: performance.now(),
                            startLat: this.lat,
                            startLon: this.lon,
                            startZoom: this.zoom,
                        };
                        this.requestRender();
                    }
                    else {
                        this.flyTo(lat, lon, zoom);
                    }
                    await this.refreshFlights();
                }
                else if (action === "set_hazards") {
                    const val = cmd.value;
                    const kind = cmd.kind ? String(cmd.kind).toLowerCase() : "";
                    this.showHazards = val === "toggle" ? !this.showHazards : Boolean(val);
                    if (this.showHazards) {
                        this.hazardFilter = kind || "all";
                    }
                    this.updateAbilitiesUI();
                    if (this.showHazards) {
                        this.hazardsLastActiveMs = performance.now();
                        await this.refreshHazards();
                    }
                    else {
                        this.hazards = [];
                    }
                    this.requestRender();
                }
                else if (action === "chase_satellite") {
                    const satId = String(cmd.satellite_id || "").toLowerCase();
                    await this.startSatelliteChase(satId);
                }
                else if (action === "refresh_places") {
                    await this.refreshSavedPlaces();
                    this.requestRender();
                }
                else if (action === "set_places") {
                    const val = cmd.value;
                    this.showPlaces = val === "toggle" ? !this.showPlaces : Boolean(val);
                    this.updateAbilitiesUI();
                    if (this.showPlaces)
                        await this.refreshSavedPlaces();
                    this.requestRender();
                }
                else if (action === "set_real_earth") {
                    const val = cmd.value;
                    this.realEarth = val === "toggle" ? !this.realEarth : Boolean(val);
                    if (this.realEarth) {
                        this.globe3D.ensureChaseEarthTexture();
                        if (this.mode !== "3d") {
                            this.targetZoom = Math.min(this.targetZoom, 3.2);
                            this.zoom = this.targetZoom;
                            this.switchMode("3d");
                        }
                    }
                    this.updateAbilitiesUI();
                    this.requestRender();
                }
            }
            this.syncControlState();
        }
        catch {
            // Ignore transient polling errors
        }
    }
    checkIdleTimers() {
        const now = performance.now();
        // 1. Auto-hide HUD after 3s of inactivity (keep visible if typing or modal/drawer open)
        const activeId = document.activeElement?.id || "";
        const satOpen = !document.getElementById("sat-panel")?.classList.contains("hidden");
        const modalOpen = !document.getElementById("place-modal")?.classList.contains("hidden");
        const typing = activeId === "search-input" || activeId === "sat-filter" || activeId === "place-name-input";
        if (!typing && !satOpen && !modalOpen && now - this.lastUserActivityMs > 3000) {
            document.body.classList.add("hud-idle");
        }
    }
    setVisionMode(v) {
        this.visionMode = v;
        document.querySelectorAll("#vision-switcher .pill").forEach((b) => {
            b.classList.toggle("active", b.dataset.vision === v);
        });
        this.requestRender();
    }
    updateAbilitiesUI() {
        document.getElementById("btn-real-earth")?.classList.toggle("active", this.realEarth);
        document.getElementById("btn-flights")?.classList.toggle("active", this.showFlights);
        document.getElementById("btn-hazards")?.classList.toggle("active", this.showHazards);
        document.getElementById("btn-places")?.classList.toggle("active", this.showPlaces);
        document.getElementById("btn-chase")?.classList.toggle("active", this.chaseSatId !== null);
    }
    async refreshFlights() {
        try {
            const res = await fetch(`/api/abilities/flights?lat=${this.lat.toFixed(4)}&lon=${this.lon.toFixed(4)}&dist=220`);
            if (!res.ok)
                return;
            const data = (await res.json());
            this.flights = data.flights || [];
            this.requestRender();
        }
        catch {
            // Ignore transient ADS-B errors
        }
    }
    async fetchFlightRoute(callsign) {
        const cs = callsign.trim().toUpperCase();
        if (!cs)
            return null;
        if (this.flightRoutes.has(cs))
            return this.flightRoutes.get(cs) ?? null;
        this.flightRoutes.set(cs, null);
        try {
            const res = await fetch(`/api/abilities/flights/route?callsign=${encodeURIComponent(cs)}`);
            if (!res.ok)
                return null;
            const data = (await res.json());
            const rt = data.ok && data.route ? data.route : null;
            this.flightRoutes.set(cs, rt);
            return rt;
        }
        catch {
            return null;
        }
    }
    async refreshHazards() {
        try {
            const q = this.hazardFilter && this.hazardFilter !== "all" ? `?kind=${encodeURIComponent(this.hazardFilter)}` : "";
            const res = await fetch(`/api/abilities/hazards${q}`);
            if (!res.ok)
                return;
            const data = (await res.json());
            this.hazards = [
                ...(data.earthquakes || []),
                ...(data.wildfires || []),
                ...(data.cyclones || []),
                ...(data.volcanoes || []),
            ];
            this.requestRender();
        }
        catch {
            // Ignore transient hazard feed errors
        }
    }
    async refreshSavedPlaces() {
        try {
            const res = await fetch("/api/abilities/places");
            if (!res.ok)
                return;
            const data = (await res.json());
            this.savedPlaces = data.places || [];
            this.requestRender();
        }
        catch {
            // Ignore transient places errors
        }
    }
    async startSatelliteChase(satId) {
        if (!satId)
            return;
        await this.refreshActiveSatellites();
        const sat = this.liveSatellites.find((s) => s.id === satId);
        if (!sat)
            return;
        this.exitSatelliteFocus();
        this.autoRotate = false;
        this.chaseTransition = {
            fromEye: [...this.lastCameraPos],
            fromTarget: [...this.lastLookTarget],
            fromUp: [...this.lastCameraUp],
            startMs: performance.now(),
            durationMs: 1100,
        };
        this.chaseSatId = satId;
        this.globe3D.ensureChaseEarthTexture();
        if (this.mode !== "3d") {
            this.zoom = 2.6;
            this.targetZoom = 2.6;
            this.switchMode("3d");
        }
        this.updateAbilitiesUI();
        this.elHint.textContent = `3D CHASE CAM: ${sat.name} (drag or Reset to exit)`;
        this.requestRender();
    }
    async startSatelliteFocus(satId) {
        if (!satId)
            return;
        await this.refreshActiveSatellites();
        const sat = this.liveSatellites.find((s) => s.id === satId);
        if (!sat)
            return;
        this.autoRotate = false;
        this.updateToggleUI();
        const switchingFromOther = (this.focusedSatId !== null && this.focusedSatId !== satId) ||
            (this.mode === "2d" &&
                (Math.abs(this.lat - sat.current.lat) > 8 || Math.abs(wrapLon(this.lon - sat.current.lon)) > 8));
        if (switchingFromOther) {
            // Jumping animation: zoom out -> travel to Y -> zoom in
            this.focusedSatId = null;
            this.jumpAnim = {
                targetSatId: satId,
                phase: "zoom_out",
                phaseStartMs: performance.now(),
                startLat: this.lat,
                startLon: this.lon,
                startZoom: this.zoom,
            };
            this.elHint.textContent = `JUMPING TO ${sat.name}...`;
            this.requestRender();
        }
        else {
            // First focus: smooth zoom animation into 2D view centered on satellite
            this.jumpAnim = null;
            this.focusedSatId = satId;
            this.targetLat = clamp(sat.current.lat, -85, 85);
            this.targetLon = wrapLon(sat.current.lon);
            this.targetZoom = FOCUS_2D_ZOOM;
            this.elHint.textContent = `FOCUS: ${sat.name} — 2D orbital lock (drag to exit)`;
            this.requestRender();
        }
    }
    exitSatelliteFocus() {
        const hadAny = Boolean(this.focusedSatId || this.jumpAnim || this.chaseSatId);
        this.focusedSatId = null;
        this.jumpAnim = null;
        this.chaseSatId = null;
        if (!hadAny)
            return;
        this.updateAbilitiesUI();
        this.elHint.textContent =
            this.mode === "3d"
                ? "Scroll past Z 5.0 to enter 2D street-level tiles"
                : "2D WebGL2 Tiles (cached in .caches) — zoom out < Z 4.45 for 3D";
        this.syncControlState();
    }
    syncControlState() {
        const state = {
            mode: this.mode,
            style: this.style,
            lat: Number(this.lat.toFixed(4)),
            lon: Number(this.lon.toFixed(4)),
            zoom: Number(this.zoom.toFixed(2)),
            grid: this.showGrid,
            atmosphere: this.showAtmosphere,
            spin: this.autoRotate,
            active_satellites: this.activeSatIds,
            focused_satellite: this.focusedSatId,
            real_earth: this.realEarth,
        };
        const encoded = JSON.stringify(state);
        if (encoded === this.lastSyncedStateJson)
            return;
        this.lastSyncedStateJson = encoded;
        fetch("/api/control/state", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: encoded,
        }).catch(() => { });
    }
}
window.addEventListener("DOMContentLoaded", () => {
    const app = new GlobeApp();
    app.start().catch((err) => {
        console.error("Failed to start A.Y.U. Globe:", err);
    });
});
//# sourceMappingURL=main.js.map