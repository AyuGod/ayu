/**
 * A.Y.U. Pure AI-Controlled Holographic HUD Wings Controller
 * - Zero permanent chrome (no rails, no bottom bar)
 * - Dynamic adaptive sizing (1 = centered big hero, 2 = balanced split, 3+ = compact stack)
 * - On-demand holographic terminals via HudTerminalManager
 * - 3–4 randomized holographic flicker/flash spawn animation → persistent
 * - 3.0s directional Sentinel head gaze toward newly spawned panel/terminal
 * - Exact 1:1 ResizeObserver-rendered double-line chamfered SVG frames
 * - Real-time Sentinel / Orb theme color sync + persisted BG transparency
 */

import { HudTelemetryEngine, type HudTelemetrySnapshot } from './hud_telemetry';
import { HudTerminalManager, type HudTerminalMeta, type HudTerminalOptions, type TerminalLevel } from './hud_terminal';

export type HudPanelId = 'L1' | 'L2' | 'L3' | 'R1' | 'R2' | 'R3';

export interface HudThemePalette {
    primary: string;
    ice?: string;
    white?: string;
}

export interface HudWingsCallbacks {
    onToggleMute?: () => void;
    onToggleChat?: () => void;
    onToggleSettings?: () => void;
    onSetAiState?: (state: 'idle' | 'thinking' | 'speaking') => void;
}

export interface HudWingsApi {
    open: (id: HudPanelId) => void;
    close: (id: HudPanelId) => void;
    toggle: (id: HudPanelId) => void;
    closeAll: () => void;
    openAll: () => void;
    setSideOpen: (side: 'left' | 'right', open: boolean) => void;
    toggleSide: (side: 'left' | 'right') => void;
    spawnTerminal: (opts: HudTerminalOptions) => boolean;
    appendTerminal: (id: string, line: string, level?: TerminalLevel, stream?: boolean) => void;
    updateTerminalMeta: (id: string, meta: HudTerminalMeta, tag?: string) => void;
    clearTerminal: (id: string) => void;
    closeTerminal: (id: string) => boolean;
    closeAllTerminals: () => void;
    lookAt: (side: 'left' | 'right' | 'center', ty?: number, durationMs?: number) => void;
    setMasterVisible: (visible: boolean) => void;
    setRightConflict: (blocked: boolean) => void;
    setBgAlpha: (alpha: number) => void;
    syncTheme: (palette: HudThemePalette) => void;
    getState: () => {
        openPanels: Record<HudPanelId, boolean>;
        terminals: Array<{ id: string; title: string; side: 'left' | 'right'; lines: number }>;
        masterVisible: boolean;
        rightConflict: boolean;
        bgAlpha: number;
    };
}

interface PanelMeta {
    id: HudPanelId;
    side: 'left' | 'right';
    title: string;
    defaultTag: string;
}

interface ResolvedTheme {
    primary: string;
    primaryRgb: [number, number, number];
    ice: string;
    iceRgb: [number, number, number];
    white: string;
}

const PANEL_DEFS: PanelMeta[] = [
    { id: 'L1', side: 'left', title: 'CORE SCHEMATIC', defaultTag: 'BLUEPRINT' },
    { id: 'L2', side: 'left', title: 'TELEMETRY METRICS', defaultTag: 'LIVE' },
    { id: 'L3', side: 'left', title: 'SYSTEM STATUS TIMELINE', defaultTag: '60S' },
    { id: 'R1', side: 'right', title: 'SYSTEM STATUS: OPTIMAL', defaultTag: 'OPTIMAL' },
    { id: 'R2', side: 'right', title: 'SIGNAL SPECTRUM', defaultTag: 'FFT' },
    { id: 'R3', side: 'right', title: 'NAVIGATIONAL CONTROL', defaultTag: 'MATRIX' },
];

const STORAGE_KEY = 'ayu_hud_bg_alpha_v1';
const RADIAL_R = 15;
const RADIAL_CIRCUMFERENCE = 2 * Math.PI * RADIAL_R;

function hexToRgb(hex: string): [number, number, number] {
    const clean = hex.trim().replace('#', '');
    if (clean.length === 3) {
        return [
            parseInt(clean[0] + clean[0], 16) || 126,
            parseInt(clean[1] + clean[1], 16) || 243,
            parseInt(clean[2] + clean[2], 16) || 255,
        ];
    }
    const num = parseInt(clean, 16);
    if (!Number.isFinite(num)) return [126, 243, 255];
    return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function mixRgb(a: [number, number, number], b: [number, number, number], t: number): [number, number, number] {
    return [
        Math.round(a[0] + (b[0] - a[0]) * t),
        Math.round(a[1] + (b[1] - a[1]) * t),
        Math.round(a[2] + (b[2] - a[2]) * t),
    ];
}

function rgbToHex([r, g, b]: [number, number, number]): string {
    return `#${((1 << 24) + (r << 16) + (g << 8) + b).toString(16).slice(1)}`;
}

function resolveTheme(palette: HudThemePalette): ResolvedTheme {
    const primaryRgb = hexToRgb(palette.primary || '#7ef3ff');
    const whiteRgb: [number, number, number] = palette.white ? hexToRgb(palette.white) : mixRgb(primaryRgb, [255, 255, 255], 0.88);
    const iceRgb: [number, number, number] = palette.ice ? hexToRgb(palette.ice) : mixRgb(primaryRgb, [255, 255, 255], 0.56);
    return {
        primary: rgbToHex(primaryRgb),
        primaryRgb,
        ice: rgbToHex(iceRgb),
        iceRgb,
        white: rgbToHex(whiteRgb),
    };
}

function rgba([r, g, b]: [number, number, number], a: number): string {
    return `rgba(${r}, ${g}, ${b}, ${a})`;
}

/** Generate exact 1:1 pixel chamfered double-line SVG frame matching the reference blueprint */
function updateFrameSvg(svg: SVGSVGElement, width: number, height: number): void {
    const w = Math.max(80, Math.round(width));
    const h = Math.max(60, Math.round(height));
    const c = 12;
    const ins = 4;
    const ic = 9.5;
    const o = 0.75;

    const outerPts = [
        `${c},${o}`, `${w - c},${o}`, `${w - o},${c}`, `${w - o},${h - c}`,
        `${w - c},${h - o}`, `${c},${h - o}`, `${o},${h - c}`, `${o},${c}`,
    ].join(' ');

    const innerPts = [
        `${c + 1},${ins}`, `${w - c - 1},${ins}`, `${w - ins},${c + 1}`, `${w - ins},${h - c - 1}`,
        `${w - c - 1},${h - ins}`, `${c + 1},${h - ins}`, `${ins},${h - c - 1}`, `${ins},${c + 1}`,
    ].join(' ');

    const topBarW = Math.min(68, Math.max(28, Math.round(w * 0.2)));
    const botBarW = Math.min(56, Math.max(24, Math.round(w * 0.16)));
    const sideTickH = Math.min(30, Math.max(14, Math.round(h * 0.18)));

    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    svg.innerHTML = `
        <polygon class="hud-frame-outer" points="${outerPts}" />
        <polygon class="hud-frame-inner" points="${innerPts}" />
        <rect class="hud-frame-accent" x="${c + 6}" y="0" width="${topBarW}" height="2.4" />
        <rect class="hud-frame-accent" x="${w - c - 6 - botBarW}" y="${h - 2.4}" width="${botBarW}" height="2.4" />
        <rect class="hud-frame-accent" x="0" y="${Math.round(h * 0.3)}" width="2.2" height="${sideTickH}" />
        <rect class="hud-frame-accent" x="${w - 2.2}" y="${Math.round(h * 0.52)}" width="2.2" height="${Math.round(sideTickH * 0.85)}" />
        <line class="hud-frame-tick" x1="${w - c - 26}" y1="0.5" x2="${w - c - 12}" y2="0.5" />
        <line class="hud-frame-tick" x1="${c + 12}" y1="${h - 0.5}" x2="${c + 26}" y2="${h - 0.5}" />
        <line class="hud-frame-tick" x1="0" y1="${ic + 8}" x2="0" y2="${ic + 18}" />
    `;
}

const _flashTimers = new WeakMap<HTMLElement, number[]>();

/** Play 4–5 randomized holographic flash/flicker pulses then lock persistent */
function playSpawnFlash(el: HTMLElement, delayMs = 0): void {
    const prev = _flashTimers.get(el);
    if (prev) {
        for (const t of prev) window.clearTimeout(t);
    }
    const timers: number[] = [];
    _flashTimers.set(el, timers);

    const clearStates = () => {
        el.classList.remove('is-flash-off', 'is-flash-off-r', 'is-flash-hot', 'is-flash-settle');
    };

    const schedule = (fn: () => void, ms: number) => {
        timers.push(window.setTimeout(fn, ms));
    };

    // Start dark immediately so the very first reveal is a sharp holographic ignition
    clearStates();
    el.classList.add('is-flash-off');

    const flashes = Math.random() < 0.5 ? 4 : 5;
    let t = Math.max(20, delayMs);

    for (let i = 0; i < flashes; i++) {
        const offCls = Math.random() < 0.5 ? 'is-flash-off' : 'is-flash-off-r';
        const hotDur = 55 + Math.floor(Math.random() * 65);
        const offDur = 45 + Math.floor(Math.random() * 65);

        schedule(() => {
            el.classList.remove('is-flash-off', 'is-flash-off-r');
            el.classList.add('is-flash-hot');
        }, t);
        t += hotDur;

        if (i < flashes - 1) {
            schedule(() => {
                el.classList.remove('is-flash-hot');
                el.classList.add(offCls);
            }, t);
            t += offDur;
        }
    }

    // Final crisp lock-on → persistent steady state
    schedule(() => {
        el.classList.remove('is-flash-off', 'is-flash-off-r', 'is-flash-hot');
        el.classList.add('is-flash-settle');
    }, t);

    schedule(() => {
        clearStates();
        _flashTimers.delete(el);
    }, t + 260);
}

function buildRadialHtml(id: string, label: string): string {
    return `
        <div class="hud-radial">
            <svg viewBox="0 0 40 40">
                <circle class="hud-radial-track" cx="20" cy="20" r="${RADIAL_R}"></circle>
                <circle class="hud-radial-fill" id="${id}" cx="20" cy="20" r="${RADIAL_R}"
                    stroke-dasharray="${RADIAL_CIRCUMFERENCE.toFixed(2)}"
                    stroke-dashoffset="${(RADIAL_CIRCUMFERENCE * 0.5).toFixed(2)}"></circle>
                <text class="hud-radial-text" id="${id}-txt" x="20" y="20">--</text>
            </svg>
            <span class="hud-radial-label">${label}</span>
        </div>
    `;
}

function navIcon(kind: string): string {
    const s = 'viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"';
    switch (kind) {
        case 'idle': return `<svg ${s}><circle cx="12" cy="12" r="6"/></svg>`;
        case 'think': return `<svg ${s}><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/></svg>`;
        case 'speak': return `<svg ${s}><path d="M5 10v4M9 7v10M13 5v14M17 8v8M21 11v2"/></svg>`;
        case 'mic': return `<svg ${s}><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>`;
        case 't0': return `<svg ${s}><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg>`;
        case 't1': return `<svg ${s}><path d="M12 3l8 9-8 9-8-9z"/></svg>`;
        case 't2': return `<svg ${s}><polygon points="12 2 21 7 21 17 12 22 3 17 3 7"/></svg>`;
        case 't3': return `<svg ${s}><path d="M12 2l2.6 6.4L21 11l-6.4 2.6L12 20l-2.6-6.4L3 11l6.4-2.6z"/></svg>`;
        case 'explode': return `<svg ${s}><path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/></svg>`;
        case 'chat': return `<svg ${s}><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>`;
        case 'settings': return `<svg ${s}><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1L7 17M17 7l2.1-2.1"/></svg>`;
        default: return `<svg ${s}><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M12 15h5"/></svg>`;
    }
}

function buildPanelBody(id: HudPanelId): string {
    switch (id) {
        case 'L1':
            return `<div class="hud-canvas-box"><canvas id="hud-cv-l1" class="hud-canvas"></canvas></div>`;
        case 'L2':
            return `
                <div class="hud-kpi-row">
                    <div class="hud-kpi-box">
                        <div style="flex:1;min-width:0;">
                            <div class="hud-kpi-label">CPU LOAD</div>
                            <div class="hud-kpi-bar"><div class="hud-kpi-fill" id="hud-l2-cpu-bar" style="width:28%;"></div></div>
                        </div>
                        <span class="hud-kpi-val" id="hud-l2-cpu-val">28%</span>
                    </div>
                    <div class="hud-kpi-box">
                        <div style="flex:1;min-width:0;">
                            <div class="hud-kpi-label">MEMORY</div>
                            <div class="hud-kpi-bar"><div class="hud-kpi-fill" id="hud-l2-mem-bar" style="width:52%;"></div></div>
                        </div>
                        <span class="hud-kpi-val" id="hud-l2-mem-val">52%</span>
                    </div>
                </div>
                <div class="hud-canvas-box"><canvas id="hud-cv-l2" class="hud-canvas"></canvas></div>
                <div class="hud-radial-row">
                    ${buildRadialHtml('hud-rad-cpu', 'CPU')}
                    ${buildRadialHtml('hud-rad-mem', 'RAM')}
                    ${buildRadialHtml('hud-rad-fps', 'FPS')}
                    ${buildRadialHtml('hud-rad-aud', 'AUD')}
                </div>
            `;
        case 'L3':
            return `<div class="hud-canvas-box"><canvas id="hud-cv-l3" class="hud-canvas"></canvas></div>`;
        case 'R1':
            return `
                <div class="hud-canvas-box" style="flex:1.4;"><canvas id="hud-cv-r1-area" class="hud-canvas"></canvas></div>
                <div class="hud-eq-row">
                    <div class="hud-mini-stats">
                        <div>NET RX <strong id="hud-r1-rx">0.0k</strong></div>
                        <div>NET TX <strong id="hud-r1-tx">0.0k</strong></div>
                        <div>PROCS <strong id="hud-r1-proc">--</strong></div>
                    </div>
                    <div class="hud-canvas-box"><canvas id="hud-cv-r1-eq" class="hud-canvas"></canvas></div>
                </div>
            `;
        case 'R2':
            return `
                <div class="hud-canvas-box" style="flex:1.25;"><canvas id="hud-cv-r2-spec" class="hud-canvas"></canvas></div>
                <div class="hud-canvas-box" style="flex:0.85;"><canvas id="hud-cv-r2-blocks" class="hud-canvas"></canvas></div>
            `;
        case 'R3':
            return `
                <div class="hud-nav-layout">
                    <div class="hud-nav-grid" id="hud-nav-grid">
                        <button type="button" class="hud-nav-btn" data-nav="state-idle" title="AI State: Idle">${navIcon('idle')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="state-thinking" title="AI State: Thinking">${navIcon('think')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="state-speaking" title="AI State: Speaking">${navIcon('speak')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="mic" title="Mute / Unmute Mic">${navIcon('mic')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="theme-0" title="Theme: Helios / Circuit">${navIcon('t0')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="theme-1" title="Theme: Pulsar / Crimson">${navIcon('t1')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="theme-2" title="Theme: Magnetar">${navIcon('t2')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="theme-3" title="Theme: Nova">${navIcon('t3')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="explode" title="Toggle Exploded Core">${navIcon('explode')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="chat" title="Toggle Chat Panel">${navIcon('chat')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="settings" title="Toggle Settings Panel">${navIcon('settings')}</button>
                        <button type="button" class="hud-nav-btn" data-nav="terminal" title="Spawn System Terminal">${navIcon('terminal')}</button>
                    </div>
                    <div class="hud-nav-legend">
                        <div class="hud-legend-item"><span>STATE</span><span id="hud-leg-state">IDLE</span></div>
                        <div class="hud-legend-item"><span>CORE</span><span id="hud-leg-core">AYU</span></div>
                        <div class="hud-legend-item"><span>SRC</span><span id="hud-leg-src">HYBRID</span></div>
                        <div class="hud-legend-item"><span>UP</span><span id="hud-leg-up">00:00</span></div>
                    </div>
                </div>
            `;
    }
}

function formatUptime(sec: number): string {
    const s = Math.max(0, Math.floor(sec));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    if (h > 0) return `${h}h${String(m).padStart(2, '0')}m`;
    return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

export class HudWingsController {
    private telemetry = new HudTelemetryEngine();
    private terminals: HudTerminalManager;
    private callbacks: HudWingsCallbacks;
    private theme: ResolvedTheme = resolveTheme({ primary: '#7ef3ff' });
    private bgAlpha = 0.72;
    private openPanels: Record<HudPanelId, boolean> = {
        L1: false, L2: false, L3: false, R1: false, R2: false, R3: false,
    };
    private masterVisible = true;
    private rightConflict = false;
    private rafId: number | null = null;
    private lastFrameDraw = 0;

    private gazeTimer: number | null = null;
    private gazeReleaseTimer: number | null = null;

    private canvasSizes = new Map<string, { w: number; h: number }>();
    private frameObserver: ResizeObserver | null = null;
    private canvasObserver: ResizeObserver | null = null;
    private domCache = new Map<string, string>();

    private wingLeftEl: HTMLElement | null = null;
    private wingRightEl: HTMLElement | null = null;

    constructor(callbacks: HudWingsCallbacks = {}) {
        this.callbacks = callbacks;
        this.terminals = new HudTerminalManager((side, action, el) => {
            this.syncClasses();
            if (action === 'spawn' && el) {
                this.frameObserver?.observe(el);
                playSpawnFlash(el);
                this.refreshSvgFrame(el);
                this.lookAtElement(side, el, 3000);
            }
        });
        this.loadBgAlpha();
    }

    private loadBgAlpha(): void {
        try {
            const raw = localStorage.getItem(STORAGE_KEY);
            if (!raw) return;
            const val = parseFloat(raw);
            if (Number.isFinite(val)) this.bgAlpha = Math.min(0.95, Math.max(0.05, val));
        } catch {
            // ignore
        }
    }

    private setTextDirty(id: string, text: string): void {
        if (this.domCache.get(id) === text) return;
        const el = document.getElementById(id);
        if (el) {
            el.textContent = text;
            this.domCache.set(id, text);
        }
    }

    public mount(): void {
        this.wingLeftEl = document.getElementById('hud-wing-left');
        this.wingRightEl = document.getElementById('hud-wing-right');
        if (!this.wingLeftEl || !this.wingRightEl) return;

        this.renderPanels();
        this.bindNavGrid();
        this.setupObservers();
        this.applyBgAlpha(this.bgAlpha, false);
        this.syncClasses();

        this.telemetry.start();
        this.startLoop();

        (window as any).hudWings = this.getApi();
    }

    private getApi(): HudWingsApi {
        return {
            open: (id) => this.setPanelOpen(id, true),
            close: (id) => this.setPanelOpen(id, false),
            toggle: (id) => this.setPanelOpen(id, !this.openPanels[id]),
            closeAll: () => this.closeAll(),
            openAll: () => this.openAll(),
            setSideOpen: (side, open) => this.setSideOpen(side, open),
            toggleSide: (side) => this.toggleSide(side),
            spawnTerminal: (opts) => Boolean(this.terminals.spawn(opts)),
            appendTerminal: (id, line, level, stream) => this.terminals.append(id, line, level, stream !== false),
            updateTerminalMeta: (id, meta, tag) => this.terminals.updateMeta(id, meta, tag),
            clearTerminal: (id) => this.terminals.clear(id),
            closeTerminal: (id) => this.terminals.close(id),
            closeAllTerminals: () => this.terminals.closeAll(),
            lookAt: (side, ty = 0, durationMs = 3000) => this.lookAtSide(side, ty, durationMs),
            setMasterVisible: (visible) => {
                this.masterVisible = visible;
                this.syncClasses();
            },
            setRightConflict: (blocked) => {
                this.rightConflict = blocked;
                this.syncClasses();
            },
            setBgAlpha: (alpha) => this.applyBgAlpha(alpha, true),
            syncTheme: (palette) => this.syncTheme(palette),
            getState: () => ({
                openPanels: { ...this.openPanels },
                terminals: this.terminals.list(),
                masterVisible: this.masterVisible,
                rightConflict: this.rightConflict,
                bgAlpha: this.bgAlpha,
            }),
        };
    }

    /** Turn Sentinel's 3D head smoothly toward a side & vertical offset for durationMs */
    public lookAtSide(side: 'left' | 'right' | 'center', ty = 0, durationMs = 3000): void {
        const frame = document.getElementById('sentinel-frame') as HTMLIFrameElement | null;
        if (!frame?.contentWindow) return;

        if (this.gazeTimer !== null) {
            window.clearInterval(this.gazeTimer);
            this.gazeTimer = null;
        }
        if (this.gazeReleaseTimer !== null) {
            window.clearTimeout(this.gazeReleaseTimer);
            this.gazeReleaseTimer = null;
        }

        const tx = side === 'left' ? -0.88 : side === 'right' ? 0.88 : 0;
        const clampedTy = Math.max(-0.55, Math.min(0.55, ty));
        const send = (active: boolean) => {
            try {
                frame.contentWindow?.postMessage(
                    { cursorTrack: { tx: active ? tx : 0, ty: active ? clampedTy : 0, active } },
                    window.location.origin
                );
            } catch {
                // ignore cross-frame teardown
            }
        };

        send(true);
        // Keep nudging softly during the 3s hold so Sentinel holds eye contact with the spawned terminal
        this.gazeTimer = window.setInterval(() => send(true), 240);
        this.gazeReleaseTimer = window.setTimeout(() => {
            if (this.gazeTimer !== null) {
                window.clearInterval(this.gazeTimer);
                this.gazeTimer = null;
            }
            this.gazeReleaseTimer = null;
            send(false);
        }, Math.max(400, durationMs));
    }

    private lookAtElement(side: 'left' | 'right', el: HTMLElement, durationMs = 3000): void {
        window.requestAnimationFrame(() => {
            const rect = el.getBoundingClientRect();
            const vh = Math.max(1, window.innerHeight);
            const centerNorm = (rect.top + rect.height * 0.5) / vh; // 0..1
            const ty = (0.5 - centerNorm) * 0.9; // positive = look up slightly, negative = look down
            this.lookAtSide(side, ty, durationMs);
        });
    }

    public syncTheme(palette: HudThemePalette): void {
        this.theme = resolveTheme(palette);
        const root = document.documentElement.style;
        root.setProperty('--hud-primary', this.theme.primary);
        root.setProperty('--hud-primary-rgb', this.theme.primaryRgb.join(', '));
        root.setProperty('--hud-ice', this.theme.ice);
        root.setProperty('--hud-ice-rgb', this.theme.iceRgb.join(', '));
        root.setProperty('--hud-white', this.theme.white);
    }

    public applyBgAlpha(alpha: number, persist = true): void {
        const clamped = Math.min(0.95, Math.max(0.05, Number(alpha) || 0.72));
        this.bgAlpha = clamped;
        document.documentElement.style.setProperty('--hud-bg-alpha', clamped.toFixed(2));
        const pct = `${Math.round(clamped * 100)}%`;
        const slider = document.getElementById('ctrl-hud-bg-alpha') as HTMLInputElement | null;
        const valEl = document.getElementById('val-hud-bg-alpha');
        if (slider && Math.abs(parseFloat(slider.value) - clamped) > 0.005) {
            slider.value = clamped.toFixed(2);
        }
        if (valEl) valEl.textContent = pct;
        if (persist) {
            try { localStorage.setItem(STORAGE_KEY, clamped.toFixed(2)); } catch { /* ignore */ }
        }
    }

    private setupObservers(): void {
        if (typeof ResizeObserver === 'undefined') return;

        this.frameObserver = new ResizeObserver((entries) => {
            for (const entry of entries) {
                const mod = entry.target as HTMLElement;
                const svg = mod.querySelector<SVGSVGElement>('.hud-frame-svg');
                if (svg && entry.contentRect.width > 20 && entry.contentRect.height > 20) {
                    updateFrameSvg(svg, entry.contentRect.width, entry.contentRect.height);
                }
            }
        });

        this.canvasObserver = new ResizeObserver((entries) => {
            for (const entry of entries) {
                const cv = entry.target as HTMLCanvasElement;
                if (entry.contentRect.width >= 8 && entry.contentRect.height >= 8) {
                    this.canvasSizes.set(cv.id, { w: entry.contentRect.width, h: entry.contentRect.height });
                }
            }
        });

        document.querySelectorAll<HTMLElement>('.hud-module').forEach((mod) => this.frameObserver?.observe(mod));
        document.querySelectorAll<HTMLCanvasElement>('.hud-canvas').forEach((cv) => this.canvasObserver?.observe(cv));
    }

    private refreshSvgFrame(mod: HTMLElement): void {
        window.requestAnimationFrame(() => {
            const svg = mod.querySelector<SVGSVGElement>('.hud-frame-svg');
            if (!svg) return;
            const r = mod.getBoundingClientRect();
            if (r.width > 20 && r.height > 20) updateFrameSvg(svg, r.width, r.height);
        });
    }

    private getCanvasCtx(id: string): { ctx: CanvasRenderingContext2D; w: number; h: number } | null {
        const cv = document.getElementById(id) as HTMLCanvasElement | null;
        if (!cv) return null;
        let size = this.canvasSizes.get(id);
        if (!size || size.w < 8 || size.h < 8) {
            const rect = cv.getBoundingClientRect();
            if (rect.width < 8 || rect.height < 8) return null;
            size = { w: rect.width, h: rect.height };
            this.canvasSizes.set(id, size);
        }
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        const tw = Math.round(size.w * dpr);
        const th = Math.round(size.h * dpr);
        if (cv.width !== tw || cv.height !== th) {
            cv.width = tw;
            cv.height = th;
        }
        const ctx = cv.getContext('2d');
        if (!ctx) return null;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        return { ctx, w: size.w, h: size.h };
    }

    private renderPanels(): void {
        const buildModule = (d: PanelMeta) => `
            <section class="hud-module is-collapsed" id="hud-mod-${d.id}" data-panel="${d.id}">
                <svg class="hud-frame-svg" aria-hidden="true"></svg>
                <span class="hud-flare hud-flare-tl" aria-hidden="true"></span>
                <span class="hud-flare hud-flare-tr" aria-hidden="true"></span>
                <span class="hud-flare hud-flare-bl" aria-hidden="true"></span>
                <span class="hud-flare hud-flare-br" aria-hidden="true"></span>
                <div class="hud-module-surface">
                    <div class="hud-module-header">
                        <div class="hud-module-title-wrap">
                            <span class="hud-module-pip"></span>
                            <span class="hud-module-title" id="hud-title-${d.id}">${d.title}</span>
                        </div>
                        <div class="hud-module-status">
                            <span class="hud-status-tag" id="hud-tag-${d.id}">${d.defaultTag}</span>
                            <button type="button" class="hud-mod-close" data-mod-close="${d.id}" title="Close ${d.title}">×</button>
                        </div>
                    </div>
                    <div class="hud-module-body">${buildPanelBody(d.id)}</div>
                </div>
            </section>
        `;

        if (this.wingLeftEl) {
            this.wingLeftEl.innerHTML = PANEL_DEFS.filter((d) => d.side === 'left').map(buildModule).join('');
        }
        if (this.wingRightEl) {
            this.wingRightEl.innerHTML = PANEL_DEFS.filter((d) => d.side === 'right').map(buildModule).join('');
        }

        document.querySelectorAll<HTMLButtonElement>('[data-mod-close]').forEach((btn) => {
            btn.addEventListener('click', () => {
                this.setPanelOpen(btn.dataset.modClose as HudPanelId, false);
            });
        });
    }

    private bindNavGrid(): void {
        const grid = document.getElementById('hud-nav-grid');
        if (!grid) return;
        grid.addEventListener('click', (ev) => {
            const btn = (ev.target as HTMLElement)?.closest<HTMLButtonElement>('[data-nav]');
            if (!btn) return;
            const action = btn.dataset.nav || '';
            const win = window as any;

            if (action === 'state-idle') this.callbacks.onSetAiState?.('idle');
            else if (action === 'state-thinking') this.callbacks.onSetAiState?.('thinking');
            else if (action === 'state-speaking') this.callbacks.onSetAiState?.('speaking');
            else if (action === 'mic') this.callbacks.onToggleMute?.();
            else if (action === 'chat') this.callbacks.onToggleChat?.();
            else if (action === 'settings') this.callbacks.onToggleSettings?.();
            else if (action === 'terminal') {
                this.terminals.spawn({
                    id: 'sys_log',
                    title: 'SYSTEM TERMINAL',
                    side: 'left',
                    lines: ['[OK] Holographic terminal online', '[INFO] Awaiting AI stream...'],
                });
            } else if (action.startsWith('theme-')) {
                const idx = parseInt(action.split('-')[1], 10);
                win.ayuController?.setThemeIndex?.(idx);
            } else if (action === 'explode') {
                const cur = Number(win.ayuController?.getState?.()?.explode ?? 0);
                win.ayuController?.setExplode?.(cur > 0.3 ? 0 : 1);
            }
        });
    }

    public setPanelOpen(id: HudPanelId, open: boolean): void {
        const wasOpen = this.openPanels[id];
        this.openPanels[id] = open;
        this.syncClasses();

        if (open && !wasOpen) {
            const mod = document.getElementById(`hud-mod-${id}`);
            const meta = PANEL_DEFS.find((d) => d.id === id);
            if (mod) {
                playSpawnFlash(mod);
                this.refreshSvgFrame(mod);
                if (meta) this.lookAtElement(meta.side, mod, 3000);
            }
        }
    }

    public closeAll(): void {
        for (const d of PANEL_DEFS) this.openPanels[d.id] = false;
        this.terminals.closeAll();
        this.syncClasses();
    }

    public openAll(): void {
        this.masterVisible = true;
        for (const d of PANEL_DEFS) {
            this.openPanels[d.id] = true;
        }
        this.syncClasses();
        PANEL_DEFS.forEach((d, idx) => {
            const mod = document.getElementById(`hud-mod-${d.id}`);
            if (mod) {
                playSpawnFlash(mod, 30 + idx * 55);
                this.refreshSvgFrame(mod);
            }
        });
        this.lookAtSide('center', 0, 1200);
    }

    public setSideOpen(side: 'left' | 'right', open: boolean): void {
        const defs = PANEL_DEFS.filter((d) => d.side === side);
        for (const d of defs) this.setPanelOpen(d.id, open);
    }

    public toggleSide(side: 'left' | 'right'): void {
        const defs = PANEL_DEFS.filter((d) => d.side === side);
        const anyOpen = defs.some((d) => this.openPanels[d.id]);
        for (const d of defs) this.setPanelOpen(d.id, !anyOpen);
    }

    private countVisibleOnSide(side: 'left' | 'right'): number {
        const wing = side === 'left' ? this.wingLeftEl : this.wingRightEl;
        if (!wing) return 0;
        let count = 0;
        wing.querySelectorAll<HTMLElement>('.hud-module').forEach((m) => {
            if (!m.classList.contains('is-collapsed')) count++;
        });
        return count;
    }

    private syncClasses(): void {
        for (const def of PANEL_DEFS) {
            const mod = document.getElementById(`hud-mod-${def.id}`);
            mod?.classList.toggle('is-collapsed', !this.openPanels[def.id]);
        }

        const leftCount = Math.min(3, this.countVisibleOnSide('left'));
        const rightCount = Math.min(3, this.countVisibleOnSide('right'));
        this.wingLeftEl?.setAttribute('data-count', String(leftCount));
        this.wingRightEl?.setAttribute('data-count', String(rightCount));

        this.wingLeftEl?.classList.toggle('is-master-hidden', !this.masterVisible);
        this.wingRightEl?.classList.toggle('is-master-hidden', !this.masterVisible);
        this.wingRightEl?.classList.toggle('is-yielded', this.rightConflict);

        // Ensure SVG borders snap to new adaptive dimensions
        window.requestAnimationFrame(() => {
            document.querySelectorAll<HTMLElement>('.hud-module:not(.is-collapsed)').forEach((m) => {
                this.refreshSvgFrame(m);
            });
        });
    }

    private startLoop(): void {
        const loop = (now: number) => {
            this.rafId = window.requestAnimationFrame(loop);
            if (now - this.lastFrameDraw < 40) return;
            this.lastFrameDraw = now;

            const anyActive =
                this.masterVisible &&
                PANEL_DEFS.some((d) => this.openPanels[d.id] && (d.side === 'left' || !this.rightConflict));
            if (!anyActive) return;

            const snap = this.telemetry.tick(now);
            this.renderDynamicFrame(snap);
        };
        this.rafId = window.requestAnimationFrame(loop);
    }

    private drawGrid(ctx: CanvasRenderingContext2D, w: number, h: number, cols = 8, rows = 4): void {
        ctx.strokeStyle = rgba(this.theme.primaryRgb, 0.14);
        ctx.lineWidth = 0.7;
        ctx.beginPath();
        for (let i = 1; i < cols; i++) {
            const x = (w / cols) * i;
            ctx.moveTo(x, 0);
            ctx.lineTo(x, h);
        }
        for (let j = 1; j < rows; j++) {
            const y = (h / rows) * j;
            ctx.moveTo(0, y);
            ctx.lineTo(w, y);
        }
        ctx.stroke();
    }

    private drawAreaSeries(
        ctx: CanvasRenderingContext2D,
        data: number[],
        w: number,
        h: number,
        stroke: string,
        fillTop: string,
        fillBot: string,
        maxVal = 100
    ): void {
        if (data.length < 2) return;
        const padY = 4;
        const usableH = h - padY * 2;
        const stepX = w / (data.length - 1);

        ctx.beginPath();
        data.forEach((v, i) => {
            const x = i * stepX;
            const y = h - padY - (Math.min(maxVal, Math.max(0, v)) / maxVal) * usableH;
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        });
        ctx.strokeStyle = stroke;
        ctx.lineWidth = 1.4;
        ctx.stroke();

        ctx.lineTo(w, h);
        ctx.lineTo(0, h);
        ctx.closePath();
        const grad = ctx.createLinearGradient(0, 0, 0, h);
        grad.addColorStop(0, fillTop);
        grad.addColorStop(1, fillBot);
        ctx.fillStyle = grad;
        ctx.fill();
    }

    private renderDynamicFrame(s: HudTelemetrySnapshot): void {
        if (this.openPanels.L1) this.drawSchematic(s);
        if (this.openPanels.L2) this.drawMetrics(s);
        if (this.openPanels.L3) this.drawTimeline(s);
        if (!this.rightConflict) {
            if (this.openPanels.R1) this.drawSystemStatus(s);
            if (this.openPanels.R2) this.drawSpectrum(s);
            if (this.openPanels.R3) this.updateNavLegend(s);
        }
    }

    private drawSchematic(s: HudTelemetrySnapshot): void {
        const sized = this.getCanvasCtx('hud-cv-l1');
        if (!sized) return;
        const { ctx, w, h } = sized;
        const t = this.theme;

        ctx.clearRect(0, 0, w, h);
        this.drawGrid(ctx, w, h, 8, 5);

        const cx = w * 0.5;
        const cy = h * 0.5;
        const r = Math.min(w, h) * 0.34;
        const pulse = 1 + s.audioLevel * 0.14 + Math.sin(s.timeSec * 2.2) * 0.03;

        ctx.strokeStyle = rgba(t.iceRgb, 0.35);
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.moveTo(12, cy); ctx.lineTo(w - 12, cy);
        ctx.moveTo(cx, 10); ctx.lineTo(cx, h - 10);
        ctx.stroke();

        ctx.strokeStyle = rgba(t.iceRgb, 0.72);
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.ellipse(cx, cy, r * 1.85, r * 0.76, 0, 0, Math.PI * 2);
        ctx.stroke();

        ctx.strokeStyle = rgba(t.primaryRgb, 0.52);
        ctx.beginPath();
        ctx.ellipse(cx, cy, r * 1.4, r * 0.5, 0, 0, Math.PI * 2);
        ctx.stroke();

        for (let k = 0; k < 3; k++) {
            const rad = r * (0.48 + k * 0.27) * (k === 0 ? pulse : 1);
            const rot = s.timeSec * (k % 2 === 0 ? 0.6 : -0.4) + k * 1.15;
            ctx.strokeStyle = k === 0 ? t.white : rgba(t.primaryRgb, 0.78);
            ctx.lineWidth = k === 0 ? 1.7 : 1.1;
            ctx.beginPath();
            ctx.arc(cx, cy, rad, rot, rot + Math.PI * 1.25);
            ctx.stroke();
        }

        const grad = ctx.createRadialGradient(cx, cy, 1, cx, cy, r * 0.68 * pulse);
        grad.addColorStop(0, t.white);
        grad.addColorStop(0.28, rgba(t.primaryRgb, 0.58));
        grad.addColorStop(1, rgba(t.primaryRgb, 0));
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(cx, cy, r * 0.68 * pulse, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = rgba(t.iceRgb, 0.8);
        ctx.font = '8px Consolas, monospace';
        ctx.fillText(`STATE:${s.aiState.toUpperCase()}`, 7, 11);
        ctx.fillText(`FPS:${s.fps}`, w - 40, 11);
        ctx.fillText(`AMP:${Math.round(s.audioLevel * 100)}%`, 7, h - 6);
    }

    private setRadial(id: string, pct: number, label: string): void {
        const el = document.getElementById(id);
        if (el) {
            const clamped = Math.min(100, Math.max(0, pct));
            const off = (RADIAL_CIRCUMFERENCE * (1 - clamped / 100)).toFixed(2);
            if (this.domCache.get(`${id}:off`) !== off) {
                el.setAttribute('stroke-dashoffset', off);
                this.domCache.set(`${id}:off`, off);
            }
        }
        this.setTextDirty(`${id}-txt`, label);
    }

    private drawMetrics(s: HudTelemetrySnapshot): void {
        this.setTextDirty('hud-l2-cpu-val', `${Math.round(s.cpu)}%`);
        this.setTextDirty('hud-l2-mem-val', `${Math.round(s.mem)}%`);
        const cpuBar = document.getElementById('hud-l2-cpu-bar');
        const memBar = document.getElementById('hud-l2-mem-bar');
        if (cpuBar) cpuBar.style.width = `${Math.min(100, Math.max(0, s.cpu)).toFixed(0)}%`;
        if (memBar) memBar.style.width = `${Math.min(100, Math.max(0, s.mem)).toFixed(0)}%`;

        this.setRadial('hud-rad-cpu', s.cpu, `${Math.round(s.cpu)}`);
        this.setRadial('hud-rad-mem', s.mem, `${Math.round(s.mem)}`);
        this.setRadial('hud-rad-fps', (s.fps / 120) * 100, `${s.fps}`);
        this.setRadial('hud-rad-aud', s.audioLevel * 100, `${Math.round(s.audioLevel * 100)}`);

        const sized = this.getCanvasCtx('hud-cv-l2');
        if (!sized) return;
        const { ctx, w, h } = sized;
        const t = this.theme;
        ctx.clearRect(0, 0, w, h);
        this.drawGrid(ctx, w, h, 8, 3);
        this.drawAreaSeries(ctx, s.memHistory, w, h, rgba(t.primaryRgb, 0.7), rgba(t.primaryRgb, 0.24), rgba(t.primaryRgb, 0.02));
        this.drawAreaSeries(ctx, s.waveHistory, w, h, t.white, rgba(t.iceRgb, 0.3), rgba(t.iceRgb, 0.01));
    }

    private drawTimeline(s: HudTelemetrySnapshot): void {
        const sized = this.getCanvasCtx('hud-cv-l3');
        if (!sized) return;
        const { ctx, w, h } = sized;
        const t = this.theme;
        ctx.clearRect(0, 0, w, h);
        this.drawGrid(ctx, w, h, 10, 5);
        this.drawAreaSeries(ctx, s.netHistory, w, h, rgba(t.primaryRgb, 0.76), rgba(t.primaryRgb, 0.24), rgba(t.primaryRgb, 0.02));
        this.drawAreaSeries(ctx, s.cpuHistory, w, h, t.white, rgba(t.iceRgb, 0.34), rgba(t.iceRgb, 0.03));

        const last = s.cpuHistory[s.cpuHistory.length - 1] ?? 0;
        const y = h - 4 - (last / 100) * (h - 8);
        ctx.fillStyle = t.white;
        ctx.beginPath();
        ctx.arc(w - 3, y, 2.6, 0, Math.PI * 2);
        ctx.fill();
    }

    private drawSystemStatus(s: HudTelemetrySnapshot): void {
        const tag = document.getElementById('hud-tag-R1');
        if (tag && this.domCache.get('hud-tag-R1') !== s.status) {
            tag.textContent = s.status;
            tag.classList.toggle('is-elevated', s.status === 'ELEVATED');
            tag.classList.toggle('is-critical', s.status === 'CRITICAL');
            this.domCache.set('hud-tag-R1', s.status);
        }
        this.setTextDirty('hud-title-R1', `SYSTEM STATUS: ${s.status}`);
        this.setTextDirty('hud-r1-rx', `${s.netRxKbps.toFixed(1)}k`);
        this.setTextDirty('hud-r1-tx', `${s.netTxKbps.toFixed(1)}k`);
        this.setTextDirty('hud-r1-proc', `${s.procCount}`);

        const t = this.theme;
        const area = this.getCanvasCtx('hud-cv-r1-area');
        if (area) {
            const { ctx, w, h } = area;
            ctx.clearRect(0, 0, w, h);
            this.drawGrid(ctx, w, h, 9, 4);
            this.drawAreaSeries(ctx, s.memHistory, w, h, rgba(t.primaryRgb, 0.72), rgba(t.primaryRgb, 0.26), rgba(t.primaryRgb, 0.02));
            this.drawAreaSeries(ctx, s.cpuHistory, w, h, t.white, rgba(t.iceRgb, 0.34), rgba(t.iceRgb, 0.03));
        }

        const eq = this.getCanvasCtx('hud-cv-r1-eq');
        if (eq) {
            const { ctx, w, h } = eq;
            ctx.clearRect(0, 0, w, h);
            const cols = s.matrixCols.length;
            const rows = 5;
            const gapX = 2.5;
            const gapY = 2;
            const cellW = (w - gapX * (cols + 1)) / cols;
            const cellH = (h - gapY * (rows + 1)) / rows;
            for (let c = 0; c < cols; c++) {
                const lit = Math.round(s.matrixCols[c] * rows);
                for (let r = 0; r < rows; r++) {
                    const x = gapX + c * (cellW + gapX);
                    const y = h - gapY - (r + 1) * cellH - r * gapY;
                    ctx.fillStyle = r < lit ? (r >= rows - 1 ? t.white : rgba(t.primaryRgb, 0.85)) : rgba(t.primaryRgb, 0.14);
                    ctx.fillRect(x, y, cellW, cellH);
                }
            }
        }
    }

    private drawSpectrum(s: HudTelemetrySnapshot): void {
        const t = this.theme;
        const spec = this.getCanvasCtx('hud-cv-r2-spec');
        if (spec) {
            const { ctx, w, h } = spec;
            ctx.clearRect(0, 0, w, h);
            this.drawGrid(ctx, w, h, 8, 3);
            const bins = s.spectrum.length;
            const gap = 2;
            const bw = Math.max(2, (w - gap * (bins + 1)) / bins);
            for (let i = 0; i < bins; i++) {
                const v = s.spectrum[i];
                const bh = Math.max(3, v * (h - 6));
                const x = gap + i * (bw + gap);
                const grad = ctx.createLinearGradient(0, h - bh, 0, h);
                grad.addColorStop(0, t.white);
                grad.addColorStop(0.5, rgba(t.primaryRgb, 0.86));
                grad.addColorStop(1, rgba(t.primaryRgb, 0.2));
                ctx.fillStyle = grad;
                ctx.fillRect(x, h - bh - 2, bw, bh);
            }
        }

        const blk = this.getCanvasCtx('hud-cv-r2-blocks');
        if (blk) {
            const { ctx, w, h } = blk;
            ctx.clearRect(0, 0, w, h);
            const cols = 12;
            const rows = 4;
            const gap = 3;
            const cw = (w - gap * (cols + 1)) / cols;
            const bh = Math.max(2, (h - gap * (rows + 1)) / rows);
            for (let c = 0; c < cols; c++) {
                const idx = Math.floor((c / cols) * s.spectrum.length);
                const val = s.spectrum[idx] ?? 0.2;
                const lit = Math.max(1, Math.round(val * rows));
                for (let b = 0; b < rows; b++) {
                    const x = gap + c * (cw + gap);
                    const y = h - gap - (b + 1) * bh - b * gap;
                    ctx.fillStyle = b < lit ? rgba(t.iceRgb, 0.82) : rgba(t.primaryRgb, 0.11);
                    ctx.fillRect(x, y, cw, bh);
                }
            }
        }
    }

    private updateNavLegend(s: HudTelemetrySnapshot): void {
        this.setTextDirty('hud-leg-state', s.aiState.toUpperCase());
        this.setTextDirty('hud-leg-core', s.engine.replace('.tsx', '').replace('.ts', '').toUpperCase());
        this.setTextDirty('hud-leg-src', s.liveBackend ? 'LIVE' : 'HYBRID');
        this.setTextDirty('hud-leg-up', formatUptime(s.uptimeSec));

        document.querySelectorAll<HTMLButtonElement>('[data-nav^="state-"]').forEach((btn) => {
            btn.classList.toggle('is-active', btn.dataset.nav === `state-${s.aiState}`);
        });
    }
}
