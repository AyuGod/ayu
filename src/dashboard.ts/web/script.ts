/**
 * HoloOrb Neural Dashboard - Core Script & UI Bridge
 * TypeScript Translation (Fully Typed, Zero Logic Dropped)
 */

import HoloOrbRemastered, {
    type HoloOrbOptions,
    type OrbLayers,
    type OrbState,
    type PresetName,
    type PaletteName
} from './orb';
import type { ChatManager } from '../chat/chat';
import { HudWingsController } from './ui/index';

/* =========================================================================
 * SECTION 1: INTERFACES & GLOBAL TYPES
 * ========================================================================= */

export interface DashboardState {
    preset: PresetName;
    palette: PaletteName;
    color: string;
    hot: string;
    coreColor: string;
    density: number;
    glow: number;
    brightness: number;
    speed: number;
    seed: number;
    state: OrbState;
    coreRadius: number;
    interactive: boolean;
    autoRotate: boolean;
    maxDpr: number;
    layers: Required<OrbLayers>;
}

export interface DashBridgeResponse {
    status: string;
    [key: string]: any;
}

export interface DashBridge {
    _listeners: Record<string, Array<(data?: any) => void>>;
    on(event: string, fn: (data?: any) => void): void;
    emit(event: string, data?: any): void;
    sendPrompt(text: string): Promise<DashBridgeResponse>;
    respondConfirm(id: string, approved: boolean): Promise<DashBridgeResponse>;
    setMuted(muted: boolean): Promise<void>;
    setFocusMode(enabled?: boolean): Promise<DashBridgeResponse>;
    getCognitiveStatus(): Promise<any>;
    sendCognitiveFeedback(decisionId: string, feedback: string): Promise<any>;
}

export interface SituationalParameters {
    speed: number;
    glow: number;
    coreRadius: number;
    brightness: number;
}

declare global {
    interface Window {
        dashBridge: DashBridge;
        orb: HoloOrbRemastered | null;
        orbState: DashboardState;
        currentEngine: string;
        chatManager?: ChatManager;
        situationalOrchestrator?: {
            setSituation: (situation: string) => void;
            setFocusMode?: (enabled: boolean) => void;
            isFocusMode?: boolean;
            [key: string]: any;
        };
        _appendLiveTranscript?: (speaker: string, text: string) => void;
        _showToolConfirmationCard?: (id: string, title: string, description: string) => void;
        AudioContext: typeof AudioContext;
        webkitAudioContext: typeof AudioContext;
        HoloOrb?: any;
        ayuMount?: {
            mount: (container: HTMLElement) => void;
            unmount: () => void;
        };
        ayuController?: {
            getState: () => any;
            setThemeIndex: (idx: number) => void;
            setExplode: (val: number) => void;
            setHexDensity: (val: number) => void;
            toggleMic: () => void;
            toggleCam: () => void;
            toggleControls: () => void;
            setHudVisible: (visible: boolean) => void;
            setSpeed: (val: number) => void;
            setAutoRotate: (enabled: boolean) => void;
            setVoiceLevel: (level: number) => void;
            setAiState: (aiState: OrbState) => void;
            resetView: () => void;
            upsertOrbitalCard?: (card: any) => void;
            setOrbitalCards?: (cards: any[]) => void;
            summonOrbitalCard?: (idOrQuery: string) => boolean;
            dismissOrbitalCard?: (cardId?: string) => void;
        };
    }
}

/* =========================================================================
 * SECTION 2: STATE MANAGEMENT
 * ========================================================================= */

// State management for all tunable properties
const state: DashboardState = {
    preset: 'minimal',
    palette: 'arctic_mist',
    color: '#9cebe5',
    hot: '#effdfc',
    coreColor: '#308287',
    density: 1,
    glow: 1,
    brightness: 1,
    speed: 1,
    seed: 7,
    state: 'idle',
    coreRadius: 0.95,
    interactive: true,
    autoRotate: true,
    maxDpr: 2,
    layers: {
        core: false,
        iris: true,
        inner: true,
        shell: true,
        caps: true,
        band: true,
        streak: true,
        arcs: true
    }
};

let currentEngine = 'ayu.tsx';
let lastCoreEngine = 'ayu.tsx';
let sentinelFrame: HTMLIFrameElement | null = null;
let orb: HoloOrbRemastered | null = null;
let voicePulseActive = false;
let micActive = false;
let micAudioContext: AudioContext | null = null;
let micAnalyser: AnalyserNode | null = null;
let micStream: MediaStream | null = null;
let voicePulseRaf: number | null = null;
let situationalOrchestrator: SituationalOrchestrator | null = null;

/* =========================================================================
 * SECTION 3: PYTHON LIVE ENGINE BRIDGE INTERFACE
 * ========================================================================= */

// Bridge interface connecting WebGL UI with Python LiveSessionEngine
window.dashBridge = {
    _listeners: {},
    on(event: string, fn: (data?: any) => void): void {
        if (!this._listeners[event]) this._listeners[event] = [];
        this._listeners[event].push(fn);
    },
    emit(event: string, data?: any): void {
        if (this._listeners[event]) {
            this._listeners[event].forEach(fn => {
                try {
                    fn(data);
                } catch (e) {
                    console.error('[Bridge Error]', e);
                }
            });
        }
    },
    async sendPrompt(text: string): Promise<DashBridgeResponse> {
        try {
            const res = await fetch('/api/prompt', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text })
            });
            return await res.json();
        } catch (e) {
            return { status: 'offline' };
        }
    },
    async respondConfirm(id: string, approved: boolean): Promise<DashBridgeResponse> {
        try {
            const res = await fetch('/api/confirm', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ id, approved })
            });
            return await res.json();
        } catch (e) {
            return { status: 'error' };
        }
    },
    async setMuted(muted: boolean): Promise<void> {
        try {
            await fetch('/api/mute', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ muted })
            });
        } catch (e) {}
    },
    async setFocusMode(enabled?: boolean): Promise<DashBridgeResponse> {
        try {
            const body = enabled !== undefined ? JSON.stringify({ enabled }) : JSON.stringify({});
            const res = await fetch('/api/focus_mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body
            });
            const data = await res.json();
            if (data && typeof data.focus_mode === 'boolean') {
                situationalOrchestrator?.setFocusMode(data.focus_mode);
            }
            return data;
        } catch (e) {
            return { status: 'offline' };
        }
    },
    async getCognitiveStatus(): Promise<any> {
        try {
            const res = await fetch('/api/cognitive/status');
            return await res.json();
        } catch (e) {
            return { status: 'offline' };
        }
    },
    async sendCognitiveFeedback(decisionId: string, feedback: string): Promise<any> {
        try {
            const res = await fetch('/api/cognitive/feedback', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ decision_id: decisionId, feedback })
            });
            return await res.json();
        } catch (e) {
            return { status: 'error' };
        }
    }
};

if (typeof window !== 'undefined' && (window as any).chatManager) {
    if (typeof ((window as any).chatManager as any).bindBridge === 'function') {
        ((window as any).chatManager as any).bindBridge();
    }
}

/* =========================================================================
 * SECTION 4: ORB FACTORY & LIFECYCLE
 * ========================================================================= */

function updateAyuTunablesVisibility(isAyu: boolean): void {
    const ayuSection = document.getElementById('ayu-tunables-section');
    if (ayuSection) {
        ayuSection.style.display = isAyu ? '' : 'none';
    }
}

function mountAyuEngine(): void {
    const container = document.getElementById('orb');
    if (!container) return;

    const doMount = () => {
        if (currentEngine !== 'ayu.tsx') return;
        if (window.ayuMount) {
            window.ayuMount.mount(container);
            window.ayuController?.setSpeed(state.speed);
            window.ayuController?.setAutoRotate(state.autoRotate);
            window.ayuController?.setAiState(state.state);
            fetch('/api/orbital_cards')
                .then(r => r.json())
                .then(data => {
                    if (data && Array.isArray(data.cards)) {
                        window.ayuController?.setOrbitalCards?.(data.cards);
                    }
                })
                .catch(() => {});
        }
    };

    if (window.ayuMount) {
        doMount();
    } else {
        const bundleUrl = './ayu.bundle.js';
        import(bundleUrl)
            .then(() => doMount())
            .catch(err => {
                console.error('[ayu.tsx] Failed to load ayu.bundle.js:', err);
                showToast('Failed to load Helios Core (ayu.tsx), falling back to orb.ts');
                currentEngine = 'orb.ts';
                createOrb('orb.ts');
            });
    }
}

function setSentinelBackendMode(enabled: boolean): void {
    fetch('/api/sentinel_mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
    }).catch(() => {});
    const btn = document.getElementById('dock-btn-sentinel');
    if (btn) {
        btn.classList.toggle('active', enabled);
        const tip = btn.querySelector('.dock-tooltip');
        if (tip) tip.textContent = enabled ? 'Core Mode' : 'Sentinel Mode';
    }
}

function syncHudWingsTheme(): void {
    const hw = (window as any).hudWings;
    if (!hw || typeof hw.syncTheme !== 'function') return;
    if (currentEngine === 'sentinel') {
        if (sentinelSettings.theme === 'crimson') {
            hw.syncTheme({ primary: '#ff3b1f', ice: '#ff9d8a', white: '#ffe8e0' });
        } else if (sentinelSettings.theme === 'custom') {
            hw.syncTheme({ primary: sentinelSettings.customPrimary || '#00d9ff' });
        } else {
            // Solar Circuit (molten amber-gold)
            hw.syncTheme({ primary: '#ff8a24', ice: '#ffd79b', white: '#fff7e6' });
        }
        return;
    }
    hw.syncTheme({ primary: state.color || '#7ef3ff', white: state.hot || '#f4feff' });
}

function unmountSentinelEngine(): void {
    if (sentinelFrame) {
        sentinelFrame.remove();
        sentinelFrame = null;
    }
    document.body.classList.remove('sentinel-active');
}

function mountSentinelEngine(): void {
    const container = document.getElementById('orb');
    if (!container) return;
    unmountSentinelEngine();
    const iframe = document.createElement('iframe');
    iframe.id = 'sentinel-frame';
    iframe.src = '/sentinel/sentinel.html';
    iframe.allow = 'camera; microphone';
    iframe.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;border:0;background:#030102;z-index:1;';
    iframe.addEventListener('load', () => {
        syncAllSentinelSettingsToFrame();
    });
    container.appendChild(iframe);
    sentinelFrame = iframe;
    document.body.classList.add('sentinel-active');
}

function createOrb(engine: string): HoloOrbRemastered | null {
    if (orb) {
        orb.destroy();
        orb = null;
        window.orb = null;
    }

    if (engine === 'sentinel') {
        if (window.ayuMount) {
            window.ayuMount.unmount();
        }
        updateAyuTunablesVisibility(false);
        mountSentinelEngine();
        setSentinelBackendMode(true);
        window.currentEngine = currentEngine;
        syncHudWingsTheme();
        return null;
    }

    unmountSentinelEngine();
    setSentinelBackendMode(false);
    lastCoreEngine = engine;

    if (engine === 'ayu.tsx') {
        updateAyuTunablesVisibility(true);
        mountAyuEngine();
        window.currentEngine = currentEngine;
        syncHudWingsTheme();
        return null;
    }

    if (window.ayuMount) {
        window.ayuMount.unmount();
    }
    updateAyuTunablesVisibility(false);

    // Support orbremastered.js, orb.ts, and legacy orb.js
    let EngineClass: typeof HoloOrbRemastered | null = null;
    if (engine === 'orbremastered.js' || engine === 'orb.ts' || engine === 'orb') {
        EngineClass = HoloOrbRemastered;
    } else if (typeof window !== 'undefined' && window.HoloOrb) {
        EngineClass = window.HoloOrb;
    } else {
        EngineClass = HoloOrbRemastered;
    }

    if (!EngineClass) {
        console.error(`[HoloOrb] Engine class for "${engine}" not found!`);
        showToast(`Error: ${engine} is not loaded.`);
        return null;
    }

    orb = new EngineClass({
        container: '#orb',
        preset: state.preset,
        density: state.density,
        glow: state.glow,
        speed: state.speed,
        seed: state.seed,
        state: state.state,
        palette: state.palette,
        color: state.color,
        hot: state.hot,
        coreColor: state.coreColor,
        layers: Object.assign({}, state.layers),
        brightness: state.brightness,
        coreRadius: state.coreRadius,
        interactive: state.interactive,
        autoRotate: state.autoRotate,
        maxDpr: state.maxDpr
    });

    if (!orb.ok) {
        console.error(`[${engine}] WebGL2 is not available in this browser.`);
        showToast('WebGL2 not available! Using 2D fallback.');
        return null;
    }

    // Expose to window for external console access
    window.orb = orb;
    window.orbState = state;
    window.currentEngine = currentEngine;

    return orb;
}

function init(): void {
    createOrb(currentEngine);
    situationalOrchestrator = new SituationalOrchestrator(() => orb);
    window.situationalOrchestrator = situationalOrchestrator;

    bindUI();
    bindChat();
    bindAudioEndpoints();
    bindSentinelControls();
    bindLiveBridge();
    updateBrandBadges();
    updateThemeAccents(state.color);

    // Initial status check to hydrate focus mode and mic mute state
    fetch('/api/status')
        .then(res => res.json())
        .then(data => {
            if (data && typeof data.focus_mode === 'boolean' && data.focus_mode) {
                situationalOrchestrator?.setFocusMode(true);
            }
            if (data && typeof data.muted === 'boolean') {
                applyMicMuteUi(data.muted);
            }
        })
        .catch(() => {});
}

let isMicMuted = false;

function applyMicMuteUi(muted: boolean): void {
    isMicMuted = !!muted;
    const btn = document.getElementById('dock-btn-mute');
    const iconOn = document.getElementById('dock-mute-icon-on');
    const iconOff = document.getElementById('dock-mute-icon-off');
    const tip = document.getElementById('dock-mute-tooltip');
    if (btn) {
        btn.classList.toggle('muted', isMicMuted);
        btn.setAttribute('aria-pressed', isMicMuted ? 'true' : 'false');
        btn.title = isMicMuted ? 'Unmute Mic [M]' : 'Mute Mic [M]';
    }
    if (iconOn) iconOn.style.display = isMicMuted ? 'none' : '';
    if (iconOff) iconOff.style.display = isMicMuted ? '' : 'none';
    if (tip) tip.textContent = isMicMuted ? 'Unmute Mic [M]' : 'Mute Mic [M]';
}

async function toggleMicMute(): Promise<void> {
    const nextMuted = !isMicMuted;
    applyMicMuteUi(nextMuted);
    await window.dashBridge.setMuted(nextMuted);
    showToast(nextMuted ? 'Mic Muted' : 'Mic Unmuted');
}

function setVoiceLevel(val: number | string): void {
    const num = Math.max(0, Math.min(1, +val || 0));
    const valLevel = document.getElementById('val-level');
    const audioMeter = document.getElementById('audio-meter');
    const ctrlLevel = document.getElementById('ctrl-level') as HTMLInputElement | null;

    if (valLevel) valLevel.textContent = num.toFixed(2);
    if (audioMeter) audioMeter.style.width = `${num * 100}%`;
    if (ctrlLevel && document.activeElement !== ctrlLevel) ctrlLevel.value = String(num);
    if (orb && typeof orb.setLevel === 'function') orb.setLevel(num);
    if (currentEngine === 'ayu.tsx' && window.ayuController) {
        window.ayuController.setVoiceLevel(num);
    }
}

/* =========================================================================
 * SECTION 5: DOM CONTROLS & EVENT BINDINGS
 * ========================================================================= */

function bindUI(): void {
    const dockZone = document.getElementById('hud-dock-zone');
    const settingsPanel = document.getElementById('settings-panel') as HTMLElement;
    const settingsClose = document.getElementById('settings-close') as HTMLElement;
    const dockBtnSettings = document.getElementById('dock-btn-settings') as HTMLElement;

    const chatPanel = document.getElementById('chat-panel') as HTMLElement;
    const chatClose = document.getElementById('chat-close') as HTMLElement;
    const dockBtnChat = document.getElementById('dock-btn-chat') as HTMLElement;

    // Centralized Panel & Dock Visibility State Manager
    function updatePanelState(isClosing = false): void {
        const isSettingsOpen = !settingsPanel.classList.contains('collapsed');
        const isChatOpen = !chatPanel.classList.contains('collapsed');
        const anyPanelOpen = isSettingsOpen || isChatOpen;

        (window as any).hudWings?.setRightConflict?.(anyPanelOpen);

        dockBtnSettings.classList.toggle('active', isSettingsOpen);
        dockBtnChat.classList.toggle('active', isChatOpen);

        if (anyPanelOpen) {
            document.body.classList.add('panel-active');
            if (dockZone) dockZone.classList.add('panel-active');
        } else {
            document.body.classList.remove('panel-active');
            if (dockZone) {
                dockZone.classList.remove('panel-active');
                if (isClosing) {
                    dockZone.classList.add('dock-cooldown');
                    setTimeout(() => {
                        dockZone.classList.remove('dock-cooldown');
                    }, 350);
                }
            }
        }
    }

    // Open/Close Actions
    function openSettings(): void {
        chatPanel.classList.add('collapsed');
        settingsPanel.classList.remove('collapsed');
        updatePanelState(false);
        loadAudioEndpoints();
    }

    function closeSettings(): void {
        settingsPanel.classList.add('collapsed');
        updatePanelState(true);
    }

    function toggleSettings(): void {
        if (settingsPanel.classList.contains('collapsed')) {
            openSettings();
        } else {
            closeSettings();
        }
    }

    function openChat(): void {
        settingsPanel.classList.add('collapsed');
        chatPanel.classList.remove('collapsed');
        updatePanelState(false);
        const input = document.getElementById('chat-input') as HTMLInputElement | null;
        if (input) setTimeout(() => input.focus(), 60);
    }

    function closeChat(): void {
        chatPanel.classList.add('collapsed');
        updatePanelState(true);
    }

    function toggleChat(): void {
        if (chatPanel.classList.contains('collapsed')) {
            openChat();
        } else {
            closeChat();
        }
    }

    function closeAllPanels(): void {
        const wasOpen =
            !settingsPanel.classList.contains('collapsed') ||
            !chatPanel.classList.contains('collapsed');
        settingsPanel.classList.add('collapsed');
        chatPanel.classList.add('collapsed');
        if (wasOpen) updatePanelState(true);
    }

    // Mount modular on-demand HUD wings (web/ui/*)
    const hudWings = new HudWingsController({
        onToggleMute: () => {
            (document.getElementById('dock-btn-mute') as HTMLButtonElement | null)?.click();
        },
        onToggleChat: () => toggleChat(),
        onToggleSettings: () => toggleSettings(),
        onSetAiState: (state) => {
            const btn = document.querySelector<HTMLButtonElement>(`#state-group [data-state="${state}"]`);
            if (btn) {
                btn.click();
            } else if ((window as any).ayuController?.setAiState) {
                (window as any).ayuController.setAiState(state);
            }
        },
    });
    hudWings.mount();
    syncHudWingsTheme();

    // Settings fallback slider for HUD Panel Opacity (AI also controls via set_bg_alpha)
    const hudAlphaSlider = document.getElementById('ctrl-hud-bg-alpha') as HTMLInputElement | null;
    const hudAlphaVal = document.getElementById('val-hud-bg-alpha');
    if (hudAlphaSlider) {
        const cur = (window as any).hudWings?.getState?.()?.bgAlpha ?? 0.72;
        hudAlphaSlider.value = cur.toFixed(2);
        if (hudAlphaVal) hudAlphaVal.textContent = `${Math.round(cur * 100)}%`;
        hudAlphaSlider.addEventListener('input', () => {
            const v = parseFloat(hudAlphaSlider.value);
            (window as any).hudWings?.setBgAlpha?.(v);
        });
    }

    // Full AI control bridge for holographic HUD wings & on-demand terminals
    if (window.dashBridge && typeof window.dashBridge.on === 'function') {
        window.dashBridge.on('hud_control', (data: any) => {
            const hw = (window as any).hudWings;
            if (!hw || !data) return;
            const action = String(data.action || '').toLowerCase();
            if (action === 'open_all') hw.openAll();
            else if (action === 'close_all') hw.closeAll();
            else if (action === 'open_side' && data.side) hw.setSideOpen(data.side, true);
            else if (action === 'close_side' && data.side) hw.setSideOpen(data.side, false);
            else if (action === 'toggle_side' && data.side) hw.toggleSide(data.side);
            else if (Array.isArray(data.panels) && (action === 'open' || action === 'close' || action === 'toggle')) {
                for (const p of data.panels) {
                    const pid = String(p).toUpperCase();
                    if (action === 'open') hw.open(pid);
                    else if (action === 'close') hw.close(pid);
                    else hw.toggle(pid);
                }
            }
            else if (action === 'open' && data.panel) hw.open(String(data.panel).toUpperCase());
            else if (action === 'close' && data.panel) hw.close(String(data.panel).toUpperCase());
            else if (action === 'toggle' && data.panel) hw.toggle(String(data.panel).toUpperCase());
            else if (action === 'set_bg_alpha' && typeof data.alpha === 'number') hw.setBgAlpha(data.alpha);
            else if (action === 'look_at' && data.side) hw.lookAt(data.side, data.ty ?? 0, data.duration_ms ?? 3000);
            else if (action === 'set_visible' && typeof data.visible === 'boolean') hw.setMasterVisible(data.visible);
        });

        window.dashBridge.on('hud_terminal', (data: any) => {
            const hw = (window as any).hudWings;
            if (!hw || !data) return;
            const action = String(data.action || 'spawn').toLowerCase();
            if (action === 'spawn') {
                hw.spawnTerminal({
                    id: data.id || 'sys_log',
                    title: data.title,
                    side: data.side === 'left' ? 'left' : 'right',
                    tag: data.tag,
                    lines: Array.isArray(data.lines) ? data.lines : undefined,
                    stream: data.stream !== false,
                    meta: data.meta,
                    onlyIfSentinel: Boolean(data.only_if_sentinel),
                });
            } else if (action === 'append' && data.id) {
                if (data.meta && typeof hw.updateTerminalMeta === 'function') {
                    hw.updateTerminalMeta(data.id, data.meta, data.tag);
                }
                if (data.text !== undefined || data.line !== undefined) {
                    hw.appendTerminal(data.id, String(data.text ?? data.line ?? ''), data.level, data.stream !== false);
                }
            } else if (action === 'meta' && data.id && data.meta) {
                if (typeof hw.updateTerminalMeta === 'function') {
                    hw.updateTerminalMeta(data.id, data.meta, data.tag);
                }
            } else if (action === 'clear' && data.id) {
                hw.clearTerminal(data.id);
            } else if (action === 'close_all') {
                hw.closeAllTerminals();
            } else if (action === 'close' && data.id) {
                hw.closeTerminal(data.id);
            }
        });
    }

    dockBtnSettings.addEventListener('click', (e) => {
        // If clicking directly on flyout items, avoid double-toggle
        const target = e.target as HTMLElement | null;
        if (target && target.closest('.dock-flyout-item')) return;
        toggleSettings();
    });
    settingsClose.addEventListener('click', closeSettings);

    // Settings Flyout Option 1: Orb Tuner
    const optTuner = document.getElementById('opt-settings-tuner');
    if (optTuner) {
        optTuner.addEventListener('click', (e) => {
            e.stopPropagation();
            openSettings();
            const nodeTuner = document.getElementById('node-tuner');
            if (nodeTuner) nodeTuner.classList.add('is-open');
            const nodeAudio = document.getElementById('node-audio-endpoints');
            if (nodeAudio) nodeAudio.classList.remove('is-open');
        });
    }

    // Settings Flyout Option 2: Audio Endpoints
    const optAudio = document.getElementById('opt-settings-audio');
    if (optAudio) {
        optAudio.addEventListener('click', (e) => {
            e.stopPropagation();
            openSettings();
            const nodeAudio = document.getElementById('node-audio-endpoints');
            if (nodeAudio) {
                nodeAudio.classList.add('is-open');
                setTimeout(() => nodeAudio.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50);
            }
            const nodeTuner = document.getElementById('node-tuner');
            if (nodeTuner) nodeTuner.classList.remove('is-open');
            const nodeSentinel = document.getElementById('node-sentinel');
            if (nodeSentinel) nodeSentinel.classList.remove('is-open');
            loadAudioEndpoints();
        });
    }

    // Settings Flyout Option 3: Sentinel Controls
    const optSentinel = document.getElementById('opt-settings-sentinel');
    if (optSentinel) {
        optSentinel.addEventListener('click', (e) => {
            e.stopPropagation();
            openSettings();
            const nodeSentinel = document.getElementById('node-sentinel');
            if (nodeSentinel) {
                nodeSentinel.classList.add('is-open');
                setTimeout(() => nodeSentinel.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50);
            }
            const nodeTuner = document.getElementById('node-tuner');
            if (nodeTuner) nodeTuner.classList.remove('is-open');
            const nodeAudio = document.getElementById('node-audio-endpoints');
            if (nodeAudio) nodeAudio.classList.remove('is-open');
        });
    }

    dockBtnChat.addEventListener('click', toggleChat);
    chatClose.addEventListener('click', closeChat);

    // Biometric Access Toggle (settings.json speech_filters.speaker_verification_enabled)
    const biometricToggle = document.getElementById('toggle-biometric-access') as HTMLInputElement | null;
    const biometricStatusText = document.getElementById('biometric-status-text') as HTMLElement | null;
    function applyBiometricUi(enabled: boolean): void {
        if (biometricToggle) biometricToggle.checked = enabled;
        if (biometricStatusText) {
            biometricStatusText.textContent = enabled ? 'Enforced' : 'Open (Any Voice)';
            biometricStatusText.classList.toggle('green', enabled);
        }
    }
    if (biometricToggle) {
        fetch('/api/settings/biometric')
            .then((r) => r.json())
            .then((d) => {
                if (typeof d?.enabled === 'boolean') applyBiometricUi(d.enabled);
            })
            .catch(() => {});
        biometricToggle.addEventListener('change', () => {
            const nextVal = Boolean(biometricToggle.checked);
            applyBiometricUi(nextVal);
            fetch('/api/settings/biometric', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ enabled: nextVal }),
            }).catch(() => {});
        });
    }

    // Global Keyboard Shortcuts
    window.addEventListener('keydown', (e: KeyboardEvent) => {
        const target = e.target as HTMLElement | null;
        if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT')) return;

        if (e.key === 'h' || e.key === 'H' || e.key === 's' || e.key === 'S') {
            e.preventDefault();
            toggleSettings();
        } else if (e.key === 'a' || e.key === 'A') {
            // Option 2 shortcut: Direct Audio Endpoints
            e.preventDefault();
            openSettings();
            const nodeAudio = document.getElementById('node-audio-endpoints');
            if (nodeAudio) {
                nodeAudio.classList.add('is-open');
                setTimeout(() => nodeAudio.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 50);
            }
            loadAudioEndpoints();
        } else if (e.key === 'c' || e.key === 'C') {
            e.preventDefault();
            toggleChat();
        } else if (e.key === 'm' || e.key === 'M') {
            e.preventDefault();
            void toggleMicMute();
        } else if (e.key === 'f' || e.key === 'F') {
            // Focus Mode: Internal Shortcut Listener (Toggle)
            // Operates strictly internally without displaying any UI elements or visual indicators
            e.preventDefault();
            const targetState = !(situationalOrchestrator && situationalOrchestrator.isFocusMode);
            window.dashBridge.setFocusMode(targetState).catch(err => {
                console.debug('[FocusMode] Internal shortcut dispatch error:', err);
            });
        } else if (e.key === 'Escape') {
            closeAllPanels();
        }
    });

    // Initialize clean Idle State
    updatePanelState(false);

    // Interactive Settings Tree Nodes
    document.querySelectorAll<HTMLElement>('.tree-node-header').forEach(header => {
        header.addEventListener('click', () => {
            const nodeId = header.getAttribute('data-toggle');
            if (nodeId) {
                const node = document.getElementById(nodeId);
                if (node) {
                    node.classList.toggle('is-open');
                    if (nodeId === 'node-audio-endpoints' && node.classList.contains('is-open')) {
                        loadAudioEndpoints();
                    }
                }
            }
        });
    });

    // Engine Switcher
    const engineButtons = document.querySelectorAll<HTMLButtonElement>('#engine-group .btn-group-btn');
    engineButtons.forEach(btn => {
        btn.classList.toggle('active', btn.dataset.engine === currentEngine);
        btn.addEventListener('click', () => {
            const targetEngine = btn.dataset.engine;
            if (!targetEngine || targetEngine === currentEngine) return;
            engineButtons.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            switchEngine(targetEngine);
        });
    });

    function switchEngine(engineName: string): void {
        currentEngine = engineName;
        engineButtons.forEach(b => b.classList.toggle('active', b.dataset.engine === currentEngine));
        createOrb(currentEngine);
        updateBrandBadges();
        showToast(engineName === 'sentinel' ? 'Sentinel Mode Active (Ultron Voice + 1:1 Lip-Sync)' : `Switched to Core (${engineName})`);
    }

    const dockMuteBtn = document.getElementById('dock-btn-mute');
    if (dockMuteBtn) {
        dockMuteBtn.addEventListener('click', () => {
            void toggleMicMute();
        });
    }

    const dockSentinelBtn = document.getElementById('dock-btn-sentinel');
    if (dockSentinelBtn) {
        dockSentinelBtn.addEventListener('click', () => {
            const target = currentEngine === 'sentinel' ? lastCoreEngine : 'sentinel';
            switchEngine(target);
        });
    }

    // Helios Core (ayu.tsx) Tunables
    const ayuThemeButtons = document.querySelectorAll<HTMLButtonElement>('#ayu-theme-group .btn-group-btn');
    ayuThemeButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            const idx = Number(btn.dataset.ayuTheme);
            if (!Number.isFinite(idx)) return;
            window.ayuController?.setThemeIndex(idx);
        });
    });

    const ctrlAyuExplode = document.getElementById('ctrl-ayu-explode') as HTMLInputElement | null;
    const valAyuExplode = document.getElementById('val-ayu-explode');
    if (ctrlAyuExplode) {
        ctrlAyuExplode.addEventListener('input', () => {
            const v = parseFloat(ctrlAyuExplode.value);
            if (valAyuExplode) valAyuExplode.textContent = `${Math.round(v * 100)}%`;
            window.ayuController?.setExplode(v);
        });
    }

    const ctrlAyuDensity = document.getElementById('ctrl-ayu-density') as HTMLInputElement | null;
    const valAyuDensity = document.getElementById('val-ayu-density');
    if (ctrlAyuDensity) {
        ctrlAyuDensity.addEventListener('input', () => {
            const v = parseFloat(ctrlAyuDensity.value);
            if (valAyuDensity) valAyuDensity.textContent = `${Math.round(v * 100)}%`;
            window.ayuController?.setHexDensity(v);
        });
    }

    const btnAyuExplode = document.getElementById('btn-ayu-explode') as HTMLButtonElement | null;
    if (btnAyuExplode) {
        btnAyuExplode.addEventListener('click', () => {
            const cur = window.ayuController?.getState()?.explodeSlider ?? 0;
            window.ayuController?.setExplode(cur > 0.45 ? 0 : 1);
        });
    }

    const btnAyuMic = document.getElementById('btn-ayu-mic') as HTMLButtonElement | null;
    if (btnAyuMic) {
        btnAyuMic.addEventListener('click', () => window.ayuController?.toggleMic());
    }

    const btnAyuCam = document.getElementById('btn-ayu-cam') as HTMLButtonElement | null;
    if (btnAyuCam) {
        btnAyuCam.addEventListener('click', () => window.ayuController?.toggleCam());
    }

    const btnAyuReset = document.getElementById('btn-ayu-reset') as HTMLButtonElement | null;
    if (btnAyuReset) {
        btnAyuReset.addEventListener('click', () => window.ayuController?.resetView());
    }

    window.addEventListener('ayu:state', (ev: Event) => {
        const d = (ev as CustomEvent).detail;
        if (!d) return;
        ayuThemeButtons.forEach(b => {
            b.classList.toggle('active', Number(b.dataset.ayuTheme) === d.themeIndex);
        });
        if (ctrlAyuExplode && document.activeElement !== ctrlAyuExplode) {
            ctrlAyuExplode.value = String(d.explodeSlider ?? 0);
        }
        if (valAyuExplode) {
            valAyuExplode.textContent = `${Math.round((d.explodeSlider ?? 0) * 100)}%`;
        }
        if (btnAyuExplode) {
            btnAyuExplode.classList.toggle('active', (d.explodeSlider ?? 0) > 0.45);
        }
        if (ctrlAyuDensity && document.activeElement !== ctrlAyuDensity) {
            ctrlAyuDensity.value = String(d.hexDensity ?? 0.68);
        }
        if (valAyuDensity) {
            valAyuDensity.textContent = `${Math.round((d.hexDensity ?? 0.68) * 100)}%`;
        }
        if (btnAyuMic) btnAyuMic.classList.toggle('active', Boolean(d.micActive));
        if (btnAyuCam) btnAyuCam.classList.toggle('active', Boolean(d.camActive));
    });

    // Presets
    const presetButtons = document.querySelectorAll<HTMLButtonElement>('#preset-group .btn-group-btn');
    presetButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            presetButtons.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            const presetName = btn.dataset.preset;
            if (presetName) applyPreset(presetName);
        });
    });

    // AI States
    const stateButtons = document.querySelectorAll<HTMLButtonElement>('#state-group .btn-group-btn');
    stateButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            stateButtons.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            const st = btn.dataset.state as OrbState;
            if (st) selectState(st);
        });
    });

    // Speaking Level Slider
    const ctrlLevel = document.getElementById('ctrl-level') as HTMLInputElement;
    ctrlLevel.addEventListener('input', (e: Event) => {
        const val = +(e.target as HTMLInputElement).value;
        setVoiceLevel(val);
        if (state.state !== 'speaking') {
            selectState('speaking');
        }
    });

    // Auto Voice Simulation
    const btnVoiceSim = document.getElementById('btn-voice-sim') as HTMLButtonElement;
    btnVoiceSim.addEventListener('click', () => {
        voicePulseActive = !voicePulseActive;
        btnVoiceSim.classList.toggle('active', voicePulseActive);

        if (voicePulseActive) {
            if (micActive) stopMic();
            selectState('speaking');
            runVoiceSimulation();
        } else {
            if (voicePulseRaf !== null) cancelAnimationFrame(voicePulseRaf);
            setVoiceLevel(0);
        }
    });

    function runVoiceSimulation(): void {
        if (!voicePulseActive) return;
        const t = performance.now() * 0.005;
        const lvl = Math.max(
            0,
            Math.sin(t * 3.1) * 0.45 + Math.sin(t * 5.7) * 0.35 + Math.sin(t * 1.3) * 0.2
        );
        setVoiceLevel(lvl);
        ctrlLevel.value = String(lvl);
        voicePulseRaf = requestAnimationFrame(runVoiceSimulation);
    }

    // Live Microphone Reactive
    const btnMic = document.getElementById('btn-mic') as HTMLButtonElement;
    btnMic.addEventListener('click', () => {
        if (!micActive) {
            startMic();
        } else {
            stopMic();
        }
    });

    function startMic(): void {
        if (voicePulseActive) {
            voicePulseActive = false;
            btnVoiceSim.classList.remove('active');
            if (voicePulseRaf !== null) cancelAnimationFrame(voicePulseRaf);
        }

        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            showToast('Microphone access is not supported by your browser environment.');
            return;
        }

        navigator.mediaDevices
            .getUserMedia({ audio: true, video: false })
            .then(stream => {
                micStream = stream;
                const AudioCtx = window.AudioContext || window.webkitAudioContext;
                micAudioContext = new AudioCtx();
                const source = micAudioContext.createMediaStreamSource(stream);
                micAnalyser = micAudioContext.createAnalyser();
                micAnalyser.fftSize = 256;
                source.connect(micAnalyser);

                micActive = true;
                btnMic.classList.add('active');
                selectState('speaking');
                showToast('Microphone connected! Speak to pulse the orb.');
                processMicAudio();
            })
            .catch(err => {
                console.warn('[HoloOrb] Mic error:', err);
                showToast('Microphone access denied or unavailable.');
            });
    }

    function stopMic(): void {
        micActive = false;
        btnMic.classList.remove('active');
        if (micStream) {
            micStream.getTracks().forEach(t => t.stop());
            micStream = null;
        }
        if (micAudioContext) {
            micAudioContext.close();
            micAudioContext = null;
        }
        setVoiceLevel(0);
    }

    function processMicAudio(): void {
        if (!micActive || !micAnalyser) return;
        const data = new Uint8Array(micAnalyser.frequencyBinCount);
        micAnalyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i];
        const avg = sum / data.length / 255;
        const boosted = Math.min(1, avg * 2.5);
        setVoiceLevel(boosted);
        ctrlLevel.value = String(boosted);
        requestAnimationFrame(processMicAudio);
    }

    // Palette Buttons
    const paletteButtons = document.querySelectorAll<HTMLButtonElement>('#palette-group .btn-group-btn');
    paletteButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            paletteButtons.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            const pal = btn.dataset.palette;
            if (pal) applyPalette(pal);
        });
    });

    // Color Pickers
    const ctrlColor = document.getElementById('ctrl-color') as HTMLInputElement;
    const ctrlHot = document.getElementById('ctrl-hot') as HTMLInputElement;
    const ctrlCore = document.getElementById('ctrl-core') as HTMLInputElement;

    let colorRaf: number | null = null;
    ctrlColor.addEventListener('input', (e: Event) => {
        state.color = (e.target as HTMLInputElement).value;
        const hex = document.getElementById('hex-color');
        if (hex) hex.textContent = state.color;
        if (colorRaf !== null) cancelAnimationFrame(colorRaf);
        colorRaf = requestAnimationFrame(() => {
            colorRaf = null;
            if (orb) orb.set({ color: state.color });
            updateThemeAccents(state.color);
            clearPaletteActive();
        });
    });

    let hotRaf: number | null = null;
    ctrlHot.addEventListener('input', (e: Event) => {
        state.hot = (e.target as HTMLInputElement).value;
        const hex = document.getElementById('hex-hot');
        if (hex) hex.textContent = state.hot;
        if (hotRaf !== null) cancelAnimationFrame(hotRaf);
        hotRaf = requestAnimationFrame(() => {
            hotRaf = null;
            if (orb) orb.set({ hot: state.hot });
            clearPaletteActive();
        });
    });

    let coreRaf: number | null = null;
    ctrlCore.addEventListener('input', (e: Event) => {
        state.coreColor = (e.target as HTMLInputElement).value;
        const hex = document.getElementById('hex-core');
        if (hex) hex.textContent = state.coreColor;
        if (coreRaf !== null) cancelAnimationFrame(coreRaf);
        coreRaf = requestAnimationFrame(() => {
            coreRaf = null;
            if (orb) orb.set({ coreColor: state.coreColor });
            clearPaletteActive();
        });
    });

    function clearPaletteActive(): void {
        paletteButtons.forEach(b => b.classList.remove('active'));
    }

    // Range Sliders
    bindSlider('ctrl-density', 'val-density', 'density', (v: number) => {
        if (orb) orb.set({ density: v });
    });
    bindSlider('ctrl-glow', 'val-glow', 'glow', (v: number) => {
        if (orb) orb.set({ glow: v });
    });
    bindSlider('ctrl-brightness', 'val-brightness', 'brightness', (v: number) => {
        if (orb) orb.set({ brightness: v });
    });
    bindSlider('ctrl-speed', 'val-speed', 'speed', (v: number) => {
        if (orb) orb.set({ speed: v });
        if (currentEngine === 'ayu.tsx') window.ayuController?.setSpeed(v);
    });
    bindSlider('ctrl-coreRadius', 'val-coreRadius', 'coreRadius', (v: number) => {
        if (orb) orb.set({ coreRadius: v });
    });

    // Seed
    const ctrlSeed = document.getElementById('ctrl-seed') as HTMLInputElement;
    const btnRandomSeed = document.getElementById('btn-random-seed') as HTMLButtonElement;

    ctrlSeed.addEventListener('change', (e: Event) => {
        state.seed = parseInt((e.target as HTMLInputElement).value, 10) || 1;
        if (orb) orb.set({ seed: state.seed });
    });

    btnRandomSeed.addEventListener('click', () => {
        state.seed = Math.floor(Math.random() * 99999) + 1;
        ctrlSeed.value = String(state.seed);
        if (orb) orb.set({ seed: state.seed });
    });

    // DPR Buttons
    const dprButtons = document.querySelectorAll<HTMLButtonElement>('#dpr-group .btn-group-btn');
    dprButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            dprButtons.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            state.maxDpr = +(btn.dataset.dpr || 2);
            if (orb) orb.set({ maxDpr: state.maxDpr });
        });
    });

    // Behaviors (Interactive & AutoRotate)
    const ctrlInteractive = document.getElementById('ctrl-interactive') as HTMLInputElement;
    const ctrlAutoRotate = document.getElementById('ctrl-autoRotate') as HTMLInputElement;

    ctrlInteractive.addEventListener('change', (e: Event) => {
        state.interactive = (e.target as HTMLInputElement).checked;
        if (orb) orb.set({ interactive: state.interactive });
    });

    ctrlAutoRotate.addEventListener('change', (e: Event) => {
        state.autoRotate = (e.target as HTMLInputElement).checked;
        if (orb) orb.set({ autoRotate: state.autoRotate });
        if (currentEngine === 'ayu.tsx') window.ayuController?.setAutoRotate(state.autoRotate);
    });

    // Layers
    const layerCheckboxes = document.querySelectorAll<HTMLInputElement>('#layer-grid input[type="checkbox"]');
    layerCheckboxes.forEach(cb => {
        cb.addEventListener('change', () => {
            const layerName = cb.dataset.layer as keyof OrbLayers | undefined;
            if (layerName) {
                state.layers[layerName] = cb.checked;
                const parent = cb.closest('.layer-item');
                if (parent) parent.classList.toggle('active', cb.checked);
                if (orb) orb.set({ layers: { [layerName]: cb.checked } });
            }
        });
    });

    // Footer Actions: Copy Config & Reset
    const btnCopy = document.getElementById('btn-copy-config');
    if (btnCopy) btnCopy.addEventListener('click', copyConfigSnippet);

    const btnReset = document.getElementById('btn-reset');
    if (btnReset) btnReset.addEventListener('click', resetToDefaults);
}

/* =========================================================================
 * SECTION 5B: AUDIO ENDPOINTS & HARDWARE ROUTING
 * ========================================================================= */

function updateAudioBadgeAndMode(isHp: boolean): void {
    const badgeHp = document.getElementById('badge-headphone');
    const txtHpMode = document.getElementById('txt-headphone-mode');

    if (badgeHp) {
        badgeHp.textContent = isHp ? '🎧 Headphones Active' : '🔊 Speakers Active';
        badgeHp.className = isHp ? 'tree-badge active' : 'tree-badge speaker';
    }
    if (txtHpMode) {
        txtHpMode.textContent = isHp
            ? 'Headphones Active (Full-Duplex Barge-in)'
            : 'Speakers Active (Echo Suppression Active)';
        txtHpMode.className = `tree-info-text ${isHp ? 'green' : 'speaker'}`;
    }
}

async function loadAudioEndpoints(): Promise<void> {
    try {
        const res = await fetch('/api/audio_devices');
        if (!res.ok) return;
        const data = await res.json();
        const selMic = document.getElementById('sel-mic') as HTMLSelectElement | null;
        const selSpk = document.getElementById('sel-spk') as HTMLSelectElement | null;

        const defaultMicLabel = data.resolved_input
            ? `Default (${data.resolved_input})`
            : 'Default Microphone';
        const defaultSpkLabel = data.resolved_output
            ? `Default (${data.resolved_output}${data.headphones ? ' - 🎧 Headset' : ''})`
            : 'Default Speaker';

        if (selMic && Array.isArray(data.inputs)) {
            const curVal = selMic.value;
            selMic.innerHTML = '';
            const defOpt = document.createElement('option');
            defOpt.value = '';
            defOpt.textContent = defaultMicLabel;
            selMic.appendChild(defOpt);

            data.inputs.forEach((dev: string) => {
                const opt = document.createElement('option');
                opt.value = dev;
                opt.textContent = dev;
                if ((data.current_input && data.current_input === dev) || (!data.current_input && curVal === dev)) {
                    opt.selected = true;
                }
                selMic.appendChild(opt);
            });
            if (!data.current_input && !curVal) {
                defOpt.selected = true;
            }
        }

        if (selSpk && Array.isArray(data.outputs)) {
            const curVal = selSpk.value;
            selSpk.innerHTML = '';
            const defOpt = document.createElement('option');
            defOpt.value = '';
            defOpt.textContent = defaultSpkLabel;
            selSpk.appendChild(defOpt);

            data.outputs.forEach((dev: string) => {
                const opt = document.createElement('option');
                opt.value = dev;
                opt.textContent = dev;
                if ((data.current_output && data.current_output === dev) || (!data.current_output && curVal === dev)) {
                    opt.selected = true;
                }
                selSpk.appendChild(opt);
            });
            if (!data.current_output && !curVal) {
                defOpt.selected = true;
            }
        }

        const isHp = Boolean(data.headphones);
        updateAudioBadgeAndMode(isHp);
    } catch (err) {
        console.warn('[AudioEndpoints] Failed loading endpoints:', err);
    }
}

function bindAudioEndpoints(): void {
    const selMic = document.getElementById('sel-mic') as HTMLSelectElement | null;
    const selSpk = document.getElementById('sel-spk') as HTMLSelectElement | null;
    const badgeHp = document.getElementById('badge-headphone');

    if (selMic) {
        selMic.addEventListener('change', async () => {
            const val = selMic.value;
            try {
                const res = await fetch('/api/audio_device', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ direction: 'input', device: val })
                });
                const data = await res.json();
                if (data && typeof data.headphones === 'boolean') {
                    updateAudioBadgeAndMode(data.headphones);
                }
                showToast(`Microphone switched: ${val || 'Default'}`);
                await loadAudioEndpoints();
            } catch (e) {
                console.error('Error changing mic:', e);
            }
        });
    }

    if (selSpk) {
        selSpk.addEventListener('change', async () => {
            const val = selSpk.value;
            try {
                const res = await fetch('/api/audio_device', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ direction: 'output', device: val })
                });
                const data = await res.json();
                if (data && typeof data.headphones === 'boolean') {
                    updateAudioBadgeAndMode(data.headphones);
                }
                showToast(`Speaker switched: ${val || 'Default'}`);
                await loadAudioEndpoints();
            } catch (e) {
                console.error('Error changing speaker:', e);
            }
        });
    }

    // Interactive badge: click to toggle Headphone / Speaker Barge-in Mode
    if (badgeHp) {
        badgeHp.title = 'Click to toggle Headphone / Speaker mode';
        badgeHp.addEventListener('click', async () => {
            const currentlyHp = badgeHp.classList.contains('active');
            const targetHp = !currentlyHp;
            updateAudioBadgeAndMode(targetHp);
            try {
                await fetch('/api/headphone_mode', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ enabled: targetHp })
                });
                showToast(`Audio Profile: ${targetHp ? '🎧 Headphones (Full-Duplex)' : '🔊 Speakers (Echo Guard)'}`);
            } catch (e) {
                console.error('Error toggling headphone mode:', e);
            }
        });
    }

    // React to auto hotplug events pushed from Python LiveSessionWorker
    window.dashBridge.on('audio_endpoint_changed', (data: any) => {
        if (data && typeof data.headphones === 'boolean') {
            updateAudioBadgeAndMode(Boolean(data.headphones));
        }
        loadAudioEndpoints();
        if (data && data.reason && data.reason !== 'Hardware initialized') {
            const hp = Boolean(data.headphones);
            showToast(`Audio Auto-Migrated: ${hp ? '🎧 Headphones Connected (Full-Duplex Active)' : '🔊 Speakers Connected'}`);
        }
    });

    // Initial endpoints hydration
    loadAudioEndpoints();
}

/* =========================================================================
 * SECTION 6: NEURAL CHAT COMPONENT
 * ========================================================================= */

function bindChat(): void {
    if (window.chatManager) {
        window.chatManager.init();
        if (typeof (window.chatManager as any).bindBridge === 'function') {
            (window.chatManager as any).bindBridge();
        }
        return;
    }

    const chatInput = document.getElementById('chat-input') as HTMLInputElement;
    const chatSend = document.getElementById('chat-send') as HTMLButtonElement;
    const chatMessages = document.getElementById('chat-messages') as HTMLElement;

    async function sendMessage(text?: string): Promise<void> {
        const msgText = (text || chatInput.value).trim();
        if (!msgText) return;

        // Render User Bubble
        appendChatMessage('user', 'Operator', msgText);
        chatInput.value = '';

        // Mark previous AI messages as finalized so next stream chunk starts a new bubble
        document.querySelectorAll('.chat-msg.ai').forEach(m => m.classList.add('finalized'));

        // Set thinking state
        selectState('thinking');
        if (situationalOrchestrator) {
            situationalOrchestrator.setSituation('thinking');
        }

        // Attempt send via live bridge
        const res = await window.dashBridge.sendPrompt(msgText);
        if (!res || res.status !== 'ok') {
            // Client simulation fallback if engine offline
            setTimeout(() => {
                handleAiResponse(msgText, 'idle');
            }, 400);
        }
    }

    chatSend.addEventListener('click', () => sendMessage());

    chatInput.addEventListener('keydown', (e: KeyboardEvent) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            sendMessage();
        }
    });

    // Quick suggestion chips
    document.querySelectorAll<HTMLButtonElement>('.chat-chip').forEach(chip => {
        chip.addEventListener('click', () => {
            const cmd = chip.getAttribute('data-command');
            if (cmd) sendMessage(cmd);
        });
    });

    function appendChatMessage(senderType: string, senderName: string, text: string): void {
        const msgDiv = document.createElement('div');
        msgDiv.className = `chat-msg ${senderType}`;

        const timeStr = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        msgDiv.innerHTML = `
            <div class="chat-msg-header">
                <span class="chat-avatar">${senderType === 'user' ? 'OP' : 'AI'}</span>
                <span class="chat-sender">${senderName}</span>
                <span class="chat-time">${timeStr}</span>
            </div>
            <div class="chat-bubble">${escapeHtml(text)}</div>
        `;

        chatMessages.appendChild(msgDiv);
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    function appendLiveTranscript(speaker: string, text: string): void {
        if (!text) return;
        const lastMsg = chatMessages.lastElementChild;
        if (lastMsg && lastMsg.classList.contains('ai') && !lastMsg.classList.contains('finalized')) {
            const bubble = lastMsg.querySelector('.chat-bubble');
            if (bubble) {
                bubble.textContent += text;
                chatMessages.scrollTop = chatMessages.scrollHeight;
                return;
            }
        }
        appendChatMessage(speaker || 'ai', speaker === 'user' ? 'Operator' : 'AYU Neural Core', text);
    }

    function showToolConfirmationCard(id: string, title: string, description: string): void {
        const card = document.createElement('div');
        card.className = 'chat-confirm-card';
        card.id = `confirm-${id}`;
        card.innerHTML = `
            <div class="confirm-title">⚠️ ${escapeHtml(title)}</div>
            <div class="confirm-desc">${escapeHtml(description)}</div>
            <div class="confirm-actions">
                <button class="confirm-btn approve">Approve & Execute</button>
                <button class="confirm-btn reject">Decline</button>
            </div>
        `;

        const approveBtn = card.querySelector<HTMLButtonElement>('.approve');
        if (approveBtn) {
            approveBtn.addEventListener('click', () => {
                window.dashBridge.respondConfirm(id, true);
                card.remove();
            });
        }

        const rejectBtn = card.querySelector<HTMLButtonElement>('.reject');
        if (rejectBtn) {
            rejectBtn.addEventListener('click', () => {
                window.dashBridge.respondConfirm(id, false);
                card.remove();
            });
        }

        chatMessages.appendChild(card);
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    window._appendLiveTranscript = appendLiveTranscript;
    window._showToolConfirmationCard = showToolConfirmationCard;

    function handleAiResponse(inputText: string, prevState: OrbState): void {
        const lower = inputText.toLowerCase();
        let reply = 'Transmission received and computed by neural visualizer.';

        if (lower.includes('ocean') || lower.includes('kamai')) {
            applyPreset('kamai');
            reply = 'Calibrating orbital harmonics to Ocean/Kamai matrix. Blue coherent frequency engaged.';
        } else if (lower.includes('jarvis') || lower.includes('ember')) {
            applyPreset('jarvis');
            reply = 'Restoring Jarvis Ember profile. All shell, caps, and orbital arcs initialized.';
        } else if (lower.includes('minimal') || lower.includes('ice')) {
            applyPreset('minimal');
            reply = 'Streamlining visuals to Minimal Ice configuration. Subdued orbital ribbons.';
        } else if (lower.includes('think')) {
            selectState('thinking');
            reply = 'Neural Core entered extended inference mode. Damping rotational flux.';
        } else if (lower.includes('speak')) {
            selectState('speaking');
            reply = 'Audio modulator activated. Simulating voice wave pulses on core.';
        } else if (lower.includes('idle')) {
            selectState('idle');
            reply = 'Orb state set to idle standby.';
        } else if (lower.includes('reset')) {
            resetToDefaults();
            reply = 'Default configurations, seed, and visual matrix restored.';
        } else {
            reply = `Instruction registered: "${inputText}". Orb kinematics stable. WebGL 2 rendering at ${state.density.toFixed(2)}x density.`;
        }

        // Enter Speaking state while outputting message
        selectState('speaking');
        appendChatMessage('ai', 'AYU Neural Core', reply);

        // Pulse speaking level briefly then restore state
        let pulseCount = 0;
        const pulseInterval = setInterval(() => {
            pulseCount++;
            const fakeLevel = Math.max(0.15, Math.sin(pulseCount * 0.8) * 0.7);
            if (orb) orb.setLevel(fakeLevel);
            if (pulseCount > 8) {
                clearInterval(pulseInterval);
                if (orb) orb.setLevel(0);
                selectState(prevState === 'thinking' ? 'idle' : prevState);
            }
        }, 120);
    }
}

/* =========================================================================
 * SECTION 7: SITUATIONAL ORCHESTRATION & AUTOMATION ENGINE
 * ========================================================================= */

export class SituationalOrchestrator {
    private getOrb: () => HoloOrbRemastered | null;
    public current: SituationalParameters;
    public target: SituationalParameters;
    public smoothing: number;
    public fpsCounter: number;
    public fpsLowTimer: number;
    public lastFrameTime: number;
    public activeSituation: string;
    public isFocusMode: boolean = false;
    public isConfirming: boolean = false;
    private _preFocusCore: boolean = false;
    private _flashTimer: ReturnType<typeof setTimeout> | null;
    private _confirmStartTime: number = 0;
    private _confirmTimer: ReturnType<typeof setTimeout> | null = null;
    private _preConfirmSituation: string = 'idle';
    private _preConfirmPalette: string = 'arctic_mist';

    constructor(getOrb: () => HoloOrbRemastered | null) {
        this.getOrb = getOrb;
        this.current = {
            speed: 1.0,
            glow: 1.0,
            coreRadius: 0.95,
            brightness: 1.0
        };
        this.target = Object.assign({}, this.current);
        this.smoothing = 0.08;
        this.fpsCounter = 60;
        this.fpsLowTimer = 0;
        this.lastFrameTime = performance.now();
        this.activeSituation = 'idle';
        this.isFocusMode = false;
        this.isConfirming = false;
        this._preFocusCore = false;
        this._flashTimer = null;
        this._confirmStartTime = 0;
        this._confirmTimer = null;
        this._preConfirmSituation = 'idle';
        this._preConfirmPalette = 'arctic_mist';

        this.initGovernor();
        this.initLoop();
        this.setSituation('idle');
    }

    setFocusMode(enabled: boolean): void {
        if (this.isFocusMode === enabled) return;
        this.isFocusMode = enabled;
        const currentOrb = this.getOrb();
        if (enabled) {
            this._preFocusCore = Boolean(state.layers.core);
            state.layers.core = true;
            if (currentOrb) {
                currentOrb.set({ layers: { ...state.layers, core: true }, density: 1.85 });
            }
            const layerCoreChk = document.getElementById('layer-core') as HTMLInputElement | null;
            if (layerCoreChk) layerCoreChk.checked = true;
        } else {
            state.layers.core = this._preFocusCore;
            if (currentOrb) {
                currentOrb.set({ layers: { ...state.layers, core: this._preFocusCore }, density: 1.0 });
            }
            const layerCoreChk = document.getElementById('layer-core') as HTMLInputElement | null;
            if (layerCoreChk) layerCoreChk.checked = this._preFocusCore;
        }
        this.setSituation(this.activeSituation);
    }

    setSituation(situation: string): void {
        this.activeSituation = situation;
        const currentOrb = this.getOrb();
        if (!currentOrb) return;

        // If in confirmation mode and an active speech interaction begins, dismiss confirmation
        if (this.isConfirming && (situation === 'listening' || situation === 'speaking' || situation === 'thinking')) {
            this.stopConfirmation(false);
        }

        // If confirmation is actively breathing, let its loop govern glow/brightness targets
        if (this.isConfirming) return;

        // If a tool flash is currently active, keep the flash until its timer expires
        if (this._flashTimer) return;

        if (this.isFocusMode) {
            // Focus Mode parameters requested:
            // glow = 2.60, brightness = 1.50, speed = 1.50, core radius = 0.95, core = enabled
            this.target.glow = 2.60;
            this.target.brightness = 1.50;
            this.target.speed = 1.50;
            this.target.coreRadius = 0.95;

            if (!state.layers.core) {
                state.layers.core = true;
                currentOrb.set({ layers: { ...state.layers, core: true } });
                const layerCoreChk = document.getElementById('layer-core') as HTMLInputElement | null;
                if (layerCoreChk) layerCoreChk.checked = true;
            }

            switch (situation) {
                case 'listening':
                    currentOrb.set({ interactive: true });
                    applyPalette('aurora');
                    break;

                case 'thinking':
                    applyPalette('indigo');
                    break;

                case 'speaking':
                    applyPalette('ember');
                    break;

                case 'tool':
                case 'tool_running':
                    this.flashToolUsage(200);
                    break;

                case 'idle':
                default:
                    applyPalette('aztec_purple');
                    break;
            }
            return;
        }

        switch (situation) {
            case 'listening':
                this.target.speed = 0.8;
                this.target.glow = 1.35;
                this.target.coreRadius = 1.02;
                this.target.brightness = 1.15;
                currentOrb.set({ interactive: true });
                applyPalette('aurora');
                break;

            case 'thinking':
                this.target.speed = 2.6;
                this.target.glow = 1.6;
                this.target.coreRadius = 0.86;
                this.target.brightness = 1.3;
                applyPalette('indigo');
                break;

            case 'speaking':
                this.target.speed = 1.3;
                this.target.glow = 1.45;
                this.target.coreRadius = 0.98;
                this.target.brightness = 1.2;
                applyPalette('ember');
                break;

            case 'tool':
            case 'tool_running':
                this.flashToolUsage(200);
                break;

            case 'error':
            case 'offline':
                this.target.speed = 0.35;
                this.target.glow = 0.7;
                this.target.coreRadius = 0.9;
                this.target.brightness = 0.8;
                break;

            case 'idle':
            default:
                this.target.speed = 0.6;
                this.target.glow = 0.95;
                this.target.coreRadius = 0.95;
                this.target.brightness = 1.0;
                applyPalette('arctic_mist');
                break;
        }
    }

    flashToolUsage(durationMs = 200): void {
        // Flash Mint Lagoon for exactly 1/5th of a second (200 ms)
        applyPalette('mint_lagoon');
        this.target.speed = 2.4;
        this.target.glow = 1.7;
        this.target.coreRadius = 0.92;
        this.target.brightness = 1.3;

        if (this._flashTimer) {
            clearTimeout(this._flashTimer);
        }

        this._flashTimer = setTimeout(() => {
            this._flashTimer = null;
            this.setSituation(this.activeSituation);
        }, durationMs);
    }

    startConfirmation(durationMs = 8000): void {
        if (this._flashTimer) {
            clearTimeout(this._flashTimer);
            this._flashTimer = null;
        }
        if (this._confirmTimer) {
            clearTimeout(this._confirmTimer);
            this._confirmTimer = null;
        }

        this._preConfirmSituation = this.activeSituation;
        this._preConfirmPalette = state.palette || 'arctic_mist';
        this.isConfirming = true;
        this._confirmStartTime = performance.now();

        // Switch to Electric Pink palette and update theme accents
        applyPalette('electric_pink');
        updateThemeAccents('#ff2a8d');

        const brandState = document.getElementById('brand-state');
        if (brandState) brandState.textContent = 'CONFIRM? [SPACE]';

        this._confirmTimer = setTimeout(() => {
            this.stopConfirmation(true);
        }, durationMs);
    }

    stopConfirmation(restoreDefaults = true): void {
        if (!this.isConfirming) return;
        this.isConfirming = false;
        if (this._confirmTimer) {
            clearTimeout(this._confirmTimer);
            this._confirmTimer = null;
        }

        const brandState = document.getElementById('brand-state');
        if (brandState) brandState.textContent = this.activeSituation.toUpperCase();

        if (restoreDefaults) {
            if (this._preConfirmPalette) {
                applyPalette(this._preConfirmPalette);
            }
            this.setSituation(this.activeSituation);
        }
    }

    applyVisemeImpulse(openness: number, _width?: number): void {
        this.target.coreRadius = 0.95 + openness * 0.12;
        this.target.glow = 1.3 + openness * 0.35;
    }

    private initGovernor(): void {
        window.addEventListener('blur', () => {
            if (this.activeSituation === 'idle') {
                this.target.glow = 0.55;
                this.target.speed = 0.25;
                this.target.brightness = 0.7;
            }
        });
        window.addEventListener('focus', () => {
            this.setSituation(this.activeSituation);
        });
    }

    private initLoop(): void {
        const tick = (now: DOMHighResTimeStamp): void => {
            const dt = (now - this.lastFrameTime) / 1000;
            this.lastFrameTime = now;

            if (this.isConfirming) {
                const elapsed = (now - this._confirmStartTime) / 1000;
                // Harmonic sinusoidal breathing cycle with a smooth 1.8-second period
                // Math.sin oscillates between -1 and +1 -> breath ranges smoothly from 0.0 to 1.0
                const breath = 0.5 + 0.5 * Math.sin(elapsed * (Math.PI * 2 / 1.8));

                // Smooth breathing glow: continuous sinusoidal wave from 0.85 to 2.40
                this.target.glow = 0.85 + breath * 1.55;

                // Smooth breathing brightness: continuous sinusoidal wave from 0.80 to 1.50
                this.target.brightness = 0.80 + breath * 0.70;

                // Gentle breathing modulation of core radius and speed
                this.target.speed = 0.65 + breath * 0.70;
                this.target.coreRadius = 0.93 + breath * 0.10;
            }

            if (dt > 0 && dt < 0.5) {
                const currentFps = 1 / dt;
                this.fpsCounter = this.fpsCounter * 0.9 + currentFps * 0.1;

                if (this.fpsCounter < 45) {
                    this.fpsLowTimer += dt;
                    if (this.fpsLowTimer > 3.0) {
                        const currentOrb = this.getOrb();
                        if (currentOrb && state.maxDpr > 1) {
                            state.maxDpr = 1;
                            currentOrb.set({ maxDpr: 1 });
                            syncUIFromState();
                            showToast('Adaptive Governor: Adjusted DPR to 1x for 60 FPS fluidity.');
                            this.fpsLowTimer = 0;
                        }
                    }
                } else {
                    this.fpsLowTimer = 0;
                }
            }

            let changed = false;
            for (const k in this.target) {
                const key = k as keyof SituationalParameters;
                const diff = this.target[key] - this.current[key];
                if (Math.abs(diff) > 0.001) {
                    this.current[key] += diff * this.smoothing;
                    state[key] = this.current[key];
                    changed = true;
                }
            }

            const currentOrb = this.getOrb();
            if (changed && currentOrb) {
                currentOrb.set(this.current);
            }

            requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
    }
}

/* =========================================================================
 * SECTION 8: LIVE BRIDGE EVENT LISTENERS
 * ========================================================================= */

function bindLiveBridge(): void {
    const brandBadge = document.getElementById('brand-state');
    const chatStatusPill = document.querySelector('.chat-status-pill');

    window.dashBridge.on('mute_state', (data: any) => {
        if (data && typeof data.muted === 'boolean') {
            applyMicMuteUi(data.muted);
        }
    });

    window.dashBridge.on('state', (data: any) => {
        const rawState = (data && data.state ? data.state : 'idle').toLowerCase();
        let mappedOrbState: string = 'idle';

        if (rawState.includes('listen')) {
            mappedOrbState = 'listening';
        } else if (rawState.includes('think')) {
            mappedOrbState = 'thinking';
        } else if (rawState.includes('speak')) {
            mappedOrbState = 'speaking';
        } else if (rawState.includes('tool')) {
            mappedOrbState = 'tool';
        } else if (rawState.includes('connect')) {
            mappedOrbState = 'connecting';
        } else if (rawState.includes('error') || rawState.includes('offline')) {
            mappedOrbState = 'error';
        }

        if (['idle', 'thinking', 'speaking'].includes(mappedOrbState)) {
            selectState(mappedOrbState as OrbState);
        }

        if (situationalOrchestrator) {
            situationalOrchestrator.setSituation(mappedOrbState);
        }

        if (sentinelFrame && sentinelFrame.contentWindow) {
            const sState = ['idle', 'listening', 'thinking', 'speaking'].includes(mappedOrbState)
                ? mappedOrbState
                : 'idle';
            sentinelFrame.contentWindow.postMessage({ state: sState }, window.location.origin);
        }

        if (brandBadge) {
            brandBadge.textContent = rawState.toUpperCase();
        }
        if (chatStatusPill) {
            chatStatusPill.innerHTML = `<span class="status-dot"></span> ${rawState.toUpperCase()}`;
        }
    });

    let lastSentinelPoseAt = 0;

    window.dashBridge.on('level', (data: any) => {
        const level = data ? Number(data.level) : 0;
        setVoiceLevel(level);
        // Fallback lip-sync for Sentinel when 10-channel sentinel_pose frames aren't streaming
        if (sentinelFrame && sentinelFrame.contentWindow && performance.now() - lastSentinelPoseAt > 180) {
            const clamped = Math.max(0, Math.min(1, level));
            if (clamped > 0.03) {
                sentinelFrame.contentWindow.postMessage(
                    {
                        lips: {
                            jawOpen: clamped * 0.85,
                            upperUp: clamped * 0.25,
                            lowerDown: clamped * 0.55,
                            funnel: clamped * 0.12,
                            ttl: 0.22,
                        },
                    },
                    window.location.origin
                );
            }
        }
    });

    window.dashBridge.on('viseme', (data: any) => {
        if (!data) return;
        const openness = Math.max(0, Math.min(1, Number(data.openness || 0)));
        const width = Math.max(-1, Math.min(1, Number(data.width || 0)));
        const energy = Math.max(0, Math.min(1, Number(data.energy || openness)));

        setVoiceLevel(Math.max(openness * 0.9, energy));
        if (situationalOrchestrator) {
            situationalOrchestrator.applyVisemeImpulse(openness, width);
        }
        // Fallback viseme-driven lip-sync for Sentinel when sentinel_pose isn't active
        if (sentinelFrame && sentinelFrame.contentWindow && performance.now() - lastSentinelPoseAt > 180) {
            const pucker = width < 0 ? Math.min(1, -width) * 0.75 : 0;
            const stretch = width > 0 ? Math.min(1, width) * 0.65 : 0;
            sentinelFrame.contentWindow.postMessage(
                {
                    lips: {
                        jawOpen: openness * 0.95,
                        upperUp: openness * 0.3,
                        lowerDown: openness * 0.65,
                        pucker,
                        funnel: openness * 0.15,
                        stretch,
                        press: openness < 0.05 && energy > 0.08 ? 0.55 : 0,
                        ttl: 0.2,
                    },
                },
                window.location.origin
            );
        }
    });

    window.dashBridge.on('sentinel_pose', (data: any) => {
        if (!data || !sentinelFrame || !sentinelFrame.contentWindow) return;
        lastSentinelPoseAt = performance.now();
        sentinelFrame.contentWindow.postMessage({ sentinelPose: data }, window.location.origin);
    });

    // Orb visual reactions to bridge events (chat panel rendering is handled exclusively by chat.js)
    let pendingAddresseePrompt: string | null = null;
    let pendingEventId: string | null = null;
    let addresseeDismissTimer: any = null;

    function postAddresseeFeedback(eventId: string | null, label: 'to_ai' | 'to_human', weight: number = 1.0): void {
        if (!eventId) return;
        fetch('/api/addressee_feedback', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ event_id: eventId, label, weight }),
        }).catch(() => {});
    }

    window.dashBridge.on('addressee_confirmation', (data: any) => {
        if (!data) return;
        pendingAddresseePrompt = data.prompt || 'Respond? [Space]';
        pendingEventId = data.event_id ? String(data.event_id) : null;
        showToast(`💬 ${pendingAddresseePrompt}`);
        if (situationalOrchestrator) {
            situationalOrchestrator.flashToolUsage(400);
        }
        if (addresseeDismissTimer) clearTimeout(addresseeDismissTimer);
        addresseeDismissTimer = setTimeout(() => {
            const expiredEventId = pendingEventId;
            pendingAddresseePrompt = null;
            pendingEventId = null;
            postAddresseeFeedback(expiredEventId, 'to_human', 0.5);
        }, 6000);
    });

    window.addEventListener('keydown', (e: KeyboardEvent) => {
        if (e.code === 'Space' && pendingAddresseePrompt) {
            const activeTag = (document.activeElement?.tagName || '').toLowerCase();
            if (activeTag !== 'input' && activeTag !== 'textarea') {
                const confirmedEventId = pendingEventId;
                pendingAddresseePrompt = null;
                pendingEventId = null;
                if (addresseeDismissTimer) {
                    clearTimeout(addresseeDismissTimer);
                    addresseeDismissTimer = null;
                }
                postAddresseeFeedback(confirmedEventId, 'to_ai', 1.0);
                fetch('/api/prompt', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ prompt: 'Yes, please respond.' }),
                }).catch(() => {});
                showToast('⚡ Authorized: Answering...');
                e.preventDefault();
            }
        }
    });

    window.dashBridge.on('confirm', () => {
        if (situationalOrchestrator) {
            situationalOrchestrator.flashToolUsage(200);
        }
    });

    window.dashBridge.on('cognitive_delivery', (data: any) => {
        if (!data) return;
        const ch = String(data.channel || 'HUD_NOTICE');
        if (ch === 'AURA_PULSE') {
            if (situationalOrchestrator) {
                situationalOrchestrator.flashToolUsage(180);
            }
            return;
        }
        const sender = String(data.sender || 'Cognitive');
        const preview = String(data.preview || '');
        showToast(`[${ch}] ${sender}: ${preview.slice(0, 72)}`);
        if (situationalOrchestrator) {
            situationalOrchestrator.flashToolUsage(250);
        }
    });

    window.dashBridge.on('tool_call', () => {
        if (situationalOrchestrator) {
            situationalOrchestrator.flashToolUsage(200);
        }
    });

    window.dashBridge.on('tool_event', (data: any) => {
        if (situationalOrchestrator && data && (data.phase === 'executing' || data.status === 'running')) {
            situationalOrchestrator.flashToolUsage(200);
        }
    });

    window.dashBridge.on('log', (data: any) => {
        if (data && data.message) {
            console.info('[LiveEngine Log]', data.message);
            if (data.message.startsWith('ERR:')) {
                showToast(data.message);
            }
        }
    });

    window.dashBridge.on('orbital_card', (data: any) => {
        if (data && data.id) {
            window.ayuController?.upsertOrbitalCard?.(data);
        }
    });

    window.dashBridge.on('summon_orbital_card', (data: any) => {
        const target = data?.id || data?.query;
        if (target) {
            const ok = window.ayuController?.summonOrbitalCard?.(String(target));
            if (!ok) {
                showToast(`Orbital card not found: ${target}`);
            }
        }
    });

    window.dashBridge.on('dismiss_orbital_card', (data: any) => {
        window.ayuController?.dismissOrbitalCard?.(data?.id ? String(data.id) : undefined);
    });

    window.dashBridge.on('focus_mode', (data: any) => {
        let isEnabled = false;
        if (typeof data === 'boolean') {
            isEnabled = data;
        } else if (data && typeof data.enabled === 'boolean') {
            isEnabled = data.enabled;
        } else if (data && data.enabled && typeof data.enabled.enabled === 'boolean') {
            isEnabled = data.enabled.enabled;
        } else if (data && 'enabled' in data) {
            isEnabled = Boolean(data.enabled);
        }
        if (situationalOrchestrator) {
            situationalOrchestrator.setFocusMode(isEnabled);
        }
    });
}

function escapeHtml(text: string): string {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function applyPreset(presetName: string): void {
    state.preset = presetName;

    const EngineRef = HoloOrbRemastered;
    const p = EngineRef.PRESETS[presetName];
    if (p) {
        state.palette = p.palette;
        const pal = EngineRef.PALETTES[p.palette];
        if (pal) {
            state.color = pal.color;
            state.hot = pal.hot;
            state.coreColor = pal.core;
        }
        state.layers = Object.assign({}, p.layers);
    }

    if (orb) {
        orb.set({
            preset: state.preset,
            palette: state.palette,
            color: state.color,
            hot: state.hot,
            coreColor: state.coreColor,
            layers: Object.assign({}, state.layers)
        });
    }

    syncUIFromState();
}

function applyPalette(palName: string): void {
    state.palette = palName;
    const EngineRef = HoloOrbRemastered;
    const pal = EngineRef.PALETTES[palName];
    if (pal) {
        state.color = pal.color;
        state.hot = pal.hot;
        state.coreColor = pal.core;
    }

    if (orb) {
        orb.set({
            palette: state.palette,
            color: state.color,
            hot: state.hot,
            coreColor: state.coreColor
        });
    }

    document.querySelectorAll<HTMLButtonElement>('#palette-group .btn-group-btn').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.palette === palName);
    });

    syncColorInputs();
    updateThemeAccents(state.color);
}

function selectState(st: OrbState): void {
    state.state = st;
    document.querySelectorAll<HTMLButtonElement>('#state-group .btn-group-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.state === st);
    });
    if (orb) orb.setState(st);
    if (currentEngine === 'ayu.tsx') window.ayuController?.setAiState(st);
    updateBrandBadges();

    const speakingBox = document.getElementById('speaking-box');
    if (speakingBox) {
        speakingBox.style.borderColor = st === 'speaking' ? 'var(--accent)' : 'var(--border-subtle)';
    }
}

function bindSlider(
    inputId: string,
    valId: string,
    prop: keyof DashboardState,
    updateFn: (v: number) => void
): void {
    const input = document.getElementById(inputId) as HTMLInputElement | null;
    const valSpan = document.getElementById(valId);
    if (!input || !valSpan) return;

    let rafHandle: number | null = null;
    input.addEventListener('input', (e: Event) => {
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (isNaN(v)) return;
        (state as any)[prop] = v;
        valSpan.textContent = v.toFixed(2);

        if (rafHandle !== null) {
            cancelAnimationFrame(rafHandle);
        }
        rafHandle = requestAnimationFrame(() => {
            rafHandle = null;
            updateFn(v);
        });
    });
}

function syncColorInputs(): void {
    const ctrlColor = document.getElementById('ctrl-color') as HTMLInputElement | null;
    const hexColor = document.getElementById('hex-color');
    if (ctrlColor) ctrlColor.value = state.color;
    if (hexColor) hexColor.textContent = state.color;

    const ctrlHot = document.getElementById('ctrl-hot') as HTMLInputElement | null;
    const hexHot = document.getElementById('hex-hot');
    if (ctrlHot) ctrlHot.value = state.hot;
    if (hexHot) hexHot.textContent = state.hot;

    const ctrlCore = document.getElementById('ctrl-core') as HTMLInputElement | null;
    const hexCore = document.getElementById('hex-core');
    if (ctrlCore) ctrlCore.value = state.coreColor;
    if (hexCore) hexCore.textContent = state.coreColor;
}

function syncUIFromState(): void {
    // Preset buttons
    document.querySelectorAll<HTMLButtonElement>('#preset-group .btn-group-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.preset === state.preset);
    });

    // Palette buttons
    document.querySelectorAll<HTMLButtonElement>('#palette-group .btn-group-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.palette === state.palette);
    });

    syncColorInputs();
    updateThemeAccents(state.color);

    // Layer checkboxes
    (Object.keys(state.layers) as (keyof OrbLayers)[]).forEach(layerName => {
        const cb = document.getElementById('layer-' + layerName) as HTMLInputElement | null;
        if (cb) {
            cb.checked = !!state.layers[layerName];
            const parent = cb.closest('.layer-item');
            if (parent) parent.classList.toggle('active', cb.checked);
        }
    });

    updateBrandBadges();
}

function updateBrandBadges(): void {
    const badgeEngine = document.getElementById('badge-engine');
    if (badgeEngine) badgeEngine.textContent = currentEngine;
    const brandEngine = document.getElementById('brand-engine');
    if (brandEngine) brandEngine.textContent = currentEngine.toUpperCase();
    const brandPreset = document.getElementById('brand-preset');
    if (brandPreset) brandPreset.textContent = state.preset.toUpperCase();
    const brandState = document.getElementById('brand-state');
    if (brandState) brandState.textContent = state.state.toUpperCase();
}

function updateThemeAccents(hexColor: string): void {
    document.documentElement.style.setProperty('--accent', hexColor);
    document.documentElement.style.setProperty('--accent-glow', hexColor + '66');
    const brandDot = document.getElementById('brand-dot');
    if (brandDot) {
        brandDot.style.background = hexColor;
        brandDot.style.boxShadow = `0 0 12px ${hexColor}`;
    }
}

function resetToDefaults(): void {
    if (voicePulseActive) {
        voicePulseActive = false;
        const btnVoiceSim = document.getElementById('btn-voice-sim');
        if (btnVoiceSim) btnVoiceSim.classList.remove('active');
        if (voicePulseRaf !== null) cancelAnimationFrame(voicePulseRaf);
    }
    if (micActive) {
        const btnMic = document.getElementById('btn-mic');
        if (btnMic) btnMic.classList.remove('active');
        if (micStream) micStream.getTracks().forEach(t => t.stop());
        if (micAudioContext) micAudioContext.close();
        micActive = false;
    }

    if (currentEngine === 'ayu.tsx') {
        window.ayuController?.resetView();
    }
    state.preset = 'jarvis';
    state.palette = 'ember';
    state.color = '#ff9a3d';
    state.hot = '#ffe6c2';
    state.coreColor = '#ff7a2a';
    state.density = 1;
    state.glow = 1;
    state.brightness = 1;
    state.speed = 1;
    state.seed = 7;
    state.state = 'idle';
    state.coreRadius = 0.95;
    state.interactive = true;
    state.autoRotate = true;
    state.maxDpr = 2;
    state.layers = {
        core: false,
        iris: true,
        inner: true,
        shell: true,
        caps: true,
        band: true,
        streak: true,
        arcs: true
    };

    // Update range inputs
    const ctrlDensity = document.getElementById('ctrl-density') as HTMLInputElement | null;
    if (ctrlDensity) ctrlDensity.value = '1';
    const valDensity = document.getElementById('val-density');
    if (valDensity) valDensity.textContent = '1.00';

    const ctrlGlow = document.getElementById('ctrl-glow') as HTMLInputElement | null;
    if (ctrlGlow) ctrlGlow.value = '1';
    const valGlow = document.getElementById('val-glow');
    if (valGlow) valGlow.textContent = '1.00';

    const ctrlBrightness = document.getElementById('ctrl-brightness') as HTMLInputElement | null;
    if (ctrlBrightness) ctrlBrightness.value = '1';
    const valBrightness = document.getElementById('val-brightness');
    if (valBrightness) valBrightness.textContent = '1.00';

    const ctrlSpeed = document.getElementById('ctrl-speed') as HTMLInputElement | null;
    if (ctrlSpeed) ctrlSpeed.value = '1';
    const valSpeed = document.getElementById('val-speed');
    if (valSpeed) valSpeed.textContent = '1.00';

    const ctrlCoreRadius = document.getElementById('ctrl-coreRadius') as HTMLInputElement | null;
    if (ctrlCoreRadius) ctrlCoreRadius.value = '0.95';
    const valCoreRadius = document.getElementById('val-coreRadius');
    if (valCoreRadius) valCoreRadius.textContent = '0.95';

    const ctrlSeed = document.getElementById('ctrl-seed') as HTMLInputElement | null;
    if (ctrlSeed) ctrlSeed.value = '7';

    const ctrlInteractive = document.getElementById('ctrl-interactive') as HTMLInputElement | null;
    if (ctrlInteractive) ctrlInteractive.checked = true;

    const ctrlAutoRotate = document.getElementById('ctrl-autoRotate') as HTMLInputElement | null;
    if (ctrlAutoRotate) ctrlAutoRotate.checked = true;

    document.querySelectorAll<HTMLButtonElement>('#dpr-group .btn-group-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.dpr === '2');
    });

    document.querySelectorAll<HTMLButtonElement>('#state-group .btn-group-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.state === 'idle');
    });

    if (orb) {
        orb.set(Object.assign({}, state));
        orb.setState('idle');
    }
    syncUIFromState();
    showToast('Restored default configuration.');
}

function copyConfigSnippet(): void {
    const className = 'HoloOrbRemastered';
    const configCode = `const orb = new ${className}({
    container: '#orb',
    preset: '${state.preset}',
    palette: '${state.palette}',
    color: '${state.color}',
    hot: '${state.hot}',
    coreColor: '${state.coreColor}',
    density: ${state.density},
    glow: ${state.glow},
    brightness: ${state.brightness},
    speed: ${state.speed},
    seed: ${state.seed},
    state: '${state.state}',
    coreRadius: ${state.coreRadius},
    interactive: ${state.interactive},
    autoRotate: ${state.autoRotate},
    maxDpr: ${state.maxDpr},
    layers: ${JSON.stringify(state.layers, null, 8)}
});`;

    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard
            .writeText(configCode)
            .then(() => {
                showToast('Copied JS configuration to clipboard!');
            })
            .catch(() => {
                fallbackCopy(configCode);
            });
    } else {
        fallbackCopy(configCode);
    }
}

function fallbackCopy(text: string): void {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
    showToast('Copied JS configuration to clipboard!');
}

let toastTimer: ReturnType<typeof setTimeout> | null = null;
function showToast(msg: string): void {
    const toast = document.getElementById('toast');
    if (!toast) return;
    toast.textContent = msg;
    toast.classList.add('show');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
        toast.classList.remove('show');
    }, 2800);
}

/* =========================================================================
 * SECTION 8B: SENTINEL CONTROLS (SETTINGS NODE 3)
 * ========================================================================= */

const SENTINEL_STORAGE_KEY = 'ayu_sentinel_settings';

interface EyeAdjustItem {
    size: number;
    width: number;
    height: number;
    dy: number;
    dx: number;
    tilt: number;
}

const DEFAULT_EYE_ADJUST = (): EyeAdjustItem => ({
    size: 1.31,
    width: 1.08,
    height: 0.85,
    dy: -0.09,
    dx: 0.025,
    tilt: 0.0,
});

const DEFAULT_SENTINEL_ATTACHMENTS: Record<string, boolean> = {
    spineCrest: true,
    earPods: true,
    jawCollar: true,
    parietalRibs: false,
    crownHalo: false,
    occipitalSpine: true,
    cyberHorns: false,
    neuralTubes: true,
    browVisor: false,
    jawMandible: false,
};

const DEFAULT_SENTINEL_BRIGHTNESS: Record<string, number> = {
    spineCrest: 0.18,
    earPods: 0.40,
    jawCollar: 0.18,
    parietalRibs: 0.18,
    crownHalo: 0.18,
    occipitalSpine: 0.18,
    cyberHorns: 0.18,
    neuralTubes: 0.18,
    browVisor: 0.18,
    jawMandible: 0.18,
};

const sentinelSettings = {
    orbitEnabled: false,
    cursorTracking: true,
    headSource: 'humanoid',
    theme: 'circuit',
    customPrimary: '#00d9ff',
    customAccent: '#7c3aed',
    pcb: false,
    faceWave: true,
    state: 'idle',
    faceDepth: 1.5,
    faceDensity: 2.0,
    headWidth: 1.0,
    exprGain: 1.0,
    attachments: { ...DEFAULT_SENTINEL_ATTACHMENTS },
    arcStairs: true,
    arcSep: 0.15,
    podEarSep: -0.08,
    neuralCount: 18,
    neuralPull: 0.39,
    neuralInertia: 0.75,
    neuralGravity: 1.55,
    attachBrightness: { ...DEFAULT_SENTINEL_BRIGHTNESS },
    eyeTarget: 'both' as 'both' | 'left' | 'right',
    eyeLeft: DEFAULT_EYE_ADJUST(),
    eyeRight: DEFAULT_EYE_ADJUST(),
    shapeSync: true,
    mirror: true,
    autoBlink: true,
};

function loadSentinelSettings(): void {
    try {
        const raw = localStorage.getItem(SENTINEL_STORAGE_KEY);
        if (!raw) return;
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object') return;
        if (typeof parsed.orbitEnabled === 'boolean') sentinelSettings.orbitEnabled = parsed.orbitEnabled;
        if (typeof parsed.cursorTracking === 'boolean') sentinelSettings.cursorTracking = parsed.cursorTracking;
        if (typeof parsed.headSource === 'string') sentinelSettings.headSource = parsed.headSource;
        if (typeof parsed.theme === 'string') sentinelSettings.theme = parsed.theme;
        if (typeof parsed.customPrimary === 'string') sentinelSettings.customPrimary = parsed.customPrimary;
        if (typeof parsed.customAccent === 'string') sentinelSettings.customAccent = parsed.customAccent;
        if (typeof parsed.pcb === 'boolean') sentinelSettings.pcb = parsed.pcb;
        if (typeof parsed.faceWave === 'boolean') sentinelSettings.faceWave = parsed.faceWave;
        if (typeof parsed.state === 'string') sentinelSettings.state = parsed.state;
        if (typeof parsed.faceDepth === 'number') sentinelSettings.faceDepth = parsed.faceDepth;
        if (typeof parsed.faceDensity === 'number') sentinelSettings.faceDensity = parsed.faceDensity;
        if (typeof parsed.headWidth === 'number') sentinelSettings.headWidth = parsed.headWidth;
        if (typeof parsed.exprGain === 'number') sentinelSettings.exprGain = parsed.exprGain;
        if (parsed.attachments && typeof parsed.attachments === 'object') {
            sentinelSettings.attachments = { ...DEFAULT_SENTINEL_ATTACHMENTS, ...parsed.attachments };
        }
        if (typeof parsed.arcStairs === 'boolean') sentinelSettings.arcStairs = parsed.arcStairs;
        if (typeof parsed.arcSep === 'number') sentinelSettings.arcSep = parsed.arcSep;
        if (typeof parsed.podEarSep === 'number') sentinelSettings.podEarSep = parsed.podEarSep;
        if (typeof parsed.neuralCount === 'number') sentinelSettings.neuralCount = parsed.neuralCount;
        if (typeof parsed.neuralPull === 'number') sentinelSettings.neuralPull = parsed.neuralPull;
        if (typeof parsed.neuralInertia === 'number') sentinelSettings.neuralInertia = parsed.neuralInertia;
        if (typeof parsed.neuralGravity === 'number') sentinelSettings.neuralGravity = parsed.neuralGravity;
        if (parsed.attachBrightness && typeof parsed.attachBrightness === 'object') {
            sentinelSettings.attachBrightness = { ...DEFAULT_SENTINEL_BRIGHTNESS, ...parsed.attachBrightness };
        }
        if (parsed.eyeLeft && typeof parsed.eyeLeft === 'object') {
            sentinelSettings.eyeLeft = { ...DEFAULT_EYE_ADJUST(), ...parsed.eyeLeft };
        }
        if (parsed.eyeRight && typeof parsed.eyeRight === 'object') {
            sentinelSettings.eyeRight = { ...DEFAULT_EYE_ADJUST(), ...parsed.eyeRight };
        }
        if (typeof parsed.shapeSync === 'boolean') sentinelSettings.shapeSync = parsed.shapeSync;
        if (typeof parsed.mirror === 'boolean') sentinelSettings.mirror = parsed.mirror;
        if (typeof parsed.autoBlink === 'boolean') sentinelSettings.autoBlink = parsed.autoBlink;
    } catch {
        // Ignore malformed saved settings
    }
}

function saveSentinelSettings(): void {
    try {
        localStorage.setItem(SENTINEL_STORAGE_KEY, JSON.stringify(sentinelSettings));
    } catch {
        // Ignore storage quota errors
    }
}

function postToSentinel(payload: Record<string, any>): void {
    if (sentinelFrame && sentinelFrame.contentWindow) {
        sentinelFrame.contentWindow.postMessage(payload, window.location.origin);
    }
}

function syncAllSentinelSettingsToFrame(): void {
    postToSentinel({
        orbitEnabled: sentinelSettings.orbitEnabled,
        cursorTracking: sentinelSettings.cursorTracking,
        headSource: sentinelSettings.headSource,
        theme: sentinelSettings.theme,
        customColor: sentinelSettings.theme === 'custom'
            ? { primary: sentinelSettings.customPrimary, accent: sentinelSettings.customAccent, switchTheme: false }
            : undefined,
        pcb: sentinelSettings.pcb,
        faceWave: sentinelSettings.faceWave,
        state: sentinelSettings.state,
        faceDepth: sentinelSettings.faceDepth,
        faceDensity: sentinelSettings.faceDensity,
        headWidth: sentinelSettings.headWidth,
        exprGain: sentinelSettings.exprGain,
        attachments: sentinelSettings.attachments,
        arcStairs: sentinelSettings.arcStairs,
        arcSep: sentinelSettings.arcSep,
        podEarSep: sentinelSettings.podEarSep,
        neuralCount: sentinelSettings.neuralCount,
        neuralPull: sentinelSettings.neuralPull,
        neuralInertia: sentinelSettings.neuralInertia,
        neuralGravity: sentinelSettings.neuralGravity,
        attachBrightness: sentinelSettings.attachBrightness,
        eyeAdjust: { target: 'left', ...sentinelSettings.eyeLeft },
        shapeSync: sentinelSettings.shapeSync,
        mirror: sentinelSettings.mirror,
        autoBlink: sentinelSettings.autoBlink,
    });
    postToSentinel({
        eyeAdjust: { target: 'right', ...sentinelSettings.eyeRight },
    });
}

function bindSentinelControls(): void {
    loadSentinelSettings();

    const setText = (id: string, text: string) => {
        const el = document.getElementById(id);
        if (el) el.textContent = text;
    };
    const setVal = (id: string, val: string) => {
        const el = document.getElementById(id) as HTMLInputElement | null;
        if (el) el.value = val;
    };

    const syncOrbitUi = () => {
        const tog = document.getElementById('tog-sentinel-orbit') as HTMLInputElement | null;
        if (tog) tog.checked = sentinelSettings.orbitEnabled;
        const badge = document.getElementById('badge-sentinel-orbit');
        if (badge) {
            badge.textContent = sentinelSettings.orbitEnabled ? 'Orbit Unlocked' : 'Orbit Locked';
            badge.classList.toggle('active', sentinelSettings.orbitEnabled);
        }
    };

    const syncCursorUi = () => {
        const tog = document.getElementById('tog-sentinel-cursor') as HTMLInputElement | null;
        if (tog) tog.checked = sentinelSettings.cursorTracking;
    };

    const syncStyleUi = () => {
        document.querySelectorAll<HTMLElement>('[data-sentinel-style]').forEach((b) => {
            b.classList.toggle('active', b.dataset.sentinelStyle === sentinelSettings.headSource);
        });
        const attSec = document.getElementById('sentinel-attachments-section');
        if (attSec) attSec.style.display = sentinelSettings.headSource === 'humanoid' ? '' : 'none';
    };

    const syncThemeUi = () => {
        document.querySelectorAll<HTMLElement>('[data-sentinel-theme]').forEach((b) => {
            b.classList.toggle('active', b.dataset.sentinelTheme === sentinelSettings.theme);
        });
        const customRow = document.getElementById('sentinel-custom-color-row');
        if (customRow) customRow.style.display = sentinelSettings.theme === 'custom' ? 'flex' : 'none';
        setVal('sentinel-custom-primary', sentinelSettings.customPrimary);
        setVal('sentinel-custom-accent', sentinelSettings.customAccent);
        const pcbBtn = document.getElementById('tog-sentinel-pcb');
        if (pcbBtn) {
            pcbBtn.classList.toggle('active', sentinelSettings.pcb);
            pcbBtn.textContent = `PCB BG: ${sentinelSettings.pcb ? 'ON' : 'OFF'}`;
        }
    };

    const syncStateUi = () => {
        document.querySelectorAll<HTMLElement>('[data-sentinel-state]').forEach((b) => {
            b.classList.toggle('active', b.dataset.sentinelState === sentinelSettings.state);
        });
        const fw = document.getElementById('tog-sentinel-face-wave');
        if (fw) {
            fw.classList.toggle('active', sentinelSettings.faceWave);
            fw.textContent = `Face Wave: ${sentinelSettings.faceWave ? 'ON' : 'OFF'}`;
        }
    };

    const syncMorphUi = () => {
        setVal('ctrl-sentinel-face-depth', String(sentinelSettings.faceDepth));
        setText('val-sentinel-face-depth', sentinelSettings.faceDepth.toFixed(2));
        setVal('ctrl-sentinel-face-density', String(sentinelSettings.faceDensity));
        setText('val-sentinel-face-density', sentinelSettings.faceDensity.toFixed(2));
        setVal('ctrl-sentinel-head-width', String(sentinelSettings.headWidth));
        setText('val-sentinel-head-width', sentinelSettings.headWidth.toFixed(2));
        setVal('ctrl-sentinel-expr-gain', String(sentinelSettings.exprGain));
        setText('val-sentinel-expr-gain', sentinelSettings.exprGain.toFixed(2));
    };

    const syncAttachUi = () => {
        document.querySelectorAll<HTMLElement>('[data-sentinel-attach]').forEach((b) => {
            const key = b.dataset.sentinelAttach || '';
            b.classList.toggle('active', !!sentinelSettings.attachments[key]);
        });
        const arcTog = document.getElementById('tog-sentinel-arc-stairs') as HTMLInputElement | null;
        if (arcTog) arcTog.checked = sentinelSettings.arcStairs;
        setVal('ctrl-sentinel-arc-sep', String(sentinelSettings.arcSep));
        setText('val-sentinel-arc-sep', sentinelSettings.arcSep.toFixed(2));
        setVal('ctrl-sentinel-pod-ear-sep', String(sentinelSettings.podEarSep));
        setText('val-sentinel-pod-ear-sep', (sentinelSettings.podEarSep > 0 ? '+' : '') + sentinelSettings.podEarSep.toFixed(2));
        setVal('ctrl-sentinel-neural-count', String(sentinelSettings.neuralCount));
        setText('val-sentinel-neural-count', `${sentinelSettings.neuralCount} / 24`);
        setVal('ctrl-sentinel-neural-pull', sentinelSettings.neuralPull.toFixed(2));
        setText('val-sentinel-neural-pull', `${Math.round(sentinelSettings.neuralPull * 100)}%`);
        setVal('ctrl-sentinel-neural-inertia', sentinelSettings.neuralInertia.toFixed(2));
        setText('val-sentinel-neural-inertia', `${Math.round(sentinelSettings.neuralInertia * 100)}%`);
        setVal('ctrl-sentinel-neural-gravity', sentinelSettings.neuralGravity.toFixed(2));
        setText('val-sentinel-neural-gravity', `${sentinelSettings.neuralGravity.toFixed(2)}g`);

        document.querySelectorAll<HTMLInputElement>('.sentinel-br-slider').forEach((sl) => {
            const key = sl.dataset.br || '';
            const v = sentinelSettings.attachBrightness[key] ?? 0.18;
            sl.value = String(v);
            setText(`val-sentinel-br-${key}`, v.toFixed(2));
        });
    };

    const syncEyeUi = () => {
        const mode = sentinelSettings.eyeTarget;
        document.querySelectorAll<HTMLElement>('[data-sentinel-eye-target]').forEach((b) => {
            b.classList.toggle('active', b.dataset.sentinelEyeTarget === mode);
        });
        const src = mode === 'right' ? sentinelSettings.eyeRight : sentinelSettings.eyeLeft;
        setVal('ctrl-sentinel-eye-size', String(src.size));
        setText('val-sentinel-eye-size', src.size.toFixed(2));
        setVal('ctrl-sentinel-eye-width', String(src.width));
        setText('val-sentinel-eye-width', src.width.toFixed(2));
        setVal('ctrl-sentinel-eye-height', String(src.height));
        setText('val-sentinel-eye-height', src.height.toFixed(2));
        setVal('ctrl-sentinel-eye-y', String(src.dy));
        setText('val-sentinel-eye-y', (src.dy >= 0 ? '+' : '') + src.dy.toFixed(3));
        setVal('ctrl-sentinel-eye-x', String(src.dx));
        setText('val-sentinel-eye-x', (src.dx >= 0 ? '+' : '') + src.dx.toFixed(3));
        setVal('ctrl-sentinel-eye-tilt', String(src.tilt));
        setText('val-sentinel-eye-tilt', `${Math.round(src.tilt * 57.3)}°`);
        setText('lbl-sentinel-eye-x', mode === 'both' ? 'Spacing (In / Out)' : 'Horizontal (In / Out)');
    };

    const syncQuickUi = () => {
        document.getElementById('tog-sentinel-shape')?.classList.toggle('active', sentinelSettings.shapeSync);
        document.getElementById('tog-sentinel-mirror')?.classList.toggle('active', sentinelSettings.mirror);
        document.getElementById('tog-sentinel-blink')?.classList.toggle('active', sentinelSettings.autoBlink);
    };

    syncOrbitUi();
    syncCursorUi();
    syncStyleUi();
    syncThemeUi();
    syncStateUi();
    syncMorphUi();
    syncAttachUi();
    syncEyeUi();
    syncQuickUi();

    // Camera & Tracking
    document.getElementById('tog-sentinel-orbit')?.addEventListener('change', (e) => {
        sentinelSettings.orbitEnabled = (e.target as HTMLInputElement).checked;
        syncOrbitUi();
        saveSentinelSettings();
        postToSentinel({ orbitEnabled: sentinelSettings.orbitEnabled });
    });

    document.getElementById('tog-sentinel-cursor')?.addEventListener('change', (e) => {
        sentinelSettings.cursorTracking = (e.target as HTMLInputElement).checked;
        syncCursorUi();
        saveSentinelSettings();
        postToSentinel({ cursorTracking: sentinelSettings.cursorTracking });
    });

    document.getElementById('btn-sentinel-reset-view')?.addEventListener('click', () => {
        postToSentinel({ resetView: true });
    });

    // Human Head Sync
    document.getElementById('btn-sentinel-cam-sync')?.addEventListener('click', () => {
        postToSentinel({ camSync: 'toggle' });
    });
    document.getElementById('btn-sentinel-calibrate')?.addEventListener('click', () => {
        postToSentinel({ calibrate: true });
    });
    document.getElementById('tog-sentinel-shape')?.addEventListener('click', () => {
        sentinelSettings.shapeSync = !sentinelSettings.shapeSync;
        syncQuickUi();
        saveSentinelSettings();
        postToSentinel({ shapeSync: sentinelSettings.shapeSync });
    });
    document.getElementById('tog-sentinel-mirror')?.addEventListener('click', () => {
        sentinelSettings.mirror = !sentinelSettings.mirror;
        syncQuickUi();
        saveSentinelSettings();
        postToSentinel({ mirror: sentinelSettings.mirror });
    });
    document.getElementById('tog-sentinel-blink')?.addEventListener('click', () => {
        sentinelSettings.autoBlink = !sentinelSettings.autoBlink;
        syncQuickUi();
        saveSentinelSettings();
        postToSentinel({ autoBlink: sentinelSettings.autoBlink });
    });

    // Head Style
    document.querySelectorAll<HTMLElement>('[data-sentinel-style]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const style = btn.dataset.sentinelStyle;
            if (!style) return;
            sentinelSettings.headSource = style;
            syncStyleUi();
            saveSentinelSettings();
            postToSentinel({ headSource: style });
        });
    });

    // Theme & PCB
    document.querySelectorAll<HTMLElement>('[data-sentinel-theme]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const theme = btn.dataset.sentinelTheme;
            if (!theme) return;
            sentinelSettings.theme = theme;
            syncThemeUi();
            saveSentinelSettings();
            postToSentinel({ theme });
            syncHudWingsTheme();
            if (theme === 'custom') {
                postToSentinel({ customColor: { primary: sentinelSettings.customPrimary, accent: sentinelSettings.customAccent, switchTheme: false } });
            }
        });
    });
    document.getElementById('tog-sentinel-pcb')?.addEventListener('click', () => {
        sentinelSettings.pcb = !sentinelSettings.pcb;
        if (sentinelSettings.pcb && sentinelSettings.theme === 'crimson') {
            sentinelSettings.theme = 'circuit';
            postToSentinel({ theme: 'circuit' });
        }
        syncThemeUi();
        saveSentinelSettings();
        syncHudWingsTheme();
        postToSentinel({ pcb: sentinelSettings.pcb });
    });
    document.getElementById('sentinel-custom-primary')?.addEventListener('input', (e) => {
        sentinelSettings.customPrimary = (e.target as HTMLInputElement).value;
        sentinelSettings.theme = 'custom';
        syncThemeUi();
        saveSentinelSettings();
        syncHudWingsTheme();
        postToSentinel({ customColor: { primary: sentinelSettings.customPrimary, accent: sentinelSettings.customAccent, switchTheme: true } });
    });
    document.getElementById('sentinel-custom-accent')?.addEventListener('input', (e) => {
        sentinelSettings.customAccent = (e.target as HTMLInputElement).value;
        sentinelSettings.theme = 'custom';
        syncThemeUi();
        saveSentinelSettings();
        syncHudWingsTheme();
        postToSentinel({ customColor: { primary: sentinelSettings.customPrimary, accent: sentinelSettings.customAccent, switchTheme: true } });
    });
    document.querySelectorAll<HTMLElement>('.sentinel-custom-preset').forEach((btn) => {
        btn.addEventListener('click', () => {
            sentinelSettings.customPrimary = btn.dataset.cp || sentinelSettings.customPrimary;
            sentinelSettings.customAccent = btn.dataset.ca || sentinelSettings.customAccent;
            sentinelSettings.theme = 'custom';
            syncThemeUi();
            saveSentinelSettings();
            syncHudWingsTheme();
            postToSentinel({ customColor: { primary: sentinelSettings.customPrimary, accent: sentinelSettings.customAccent, switchTheme: true } });
        });
    });

    // Sentinel State & Face Wave
    document.querySelectorAll<HTMLElement>('[data-sentinel-state]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const s = btn.dataset.sentinelState;
            if (!s) return;
            sentinelSettings.state = s;
            syncStateUi();
            saveSentinelSettings();
            postToSentinel({ state: s });
        });
    });
    document.getElementById('tog-sentinel-face-wave')?.addEventListener('click', () => {
        sentinelSettings.faceWave = !sentinelSettings.faceWave;
        syncStateUi();
        saveSentinelSettings();
        postToSentinel({ faceWave: sentinelSettings.faceWave });
    });

    // Anatomical Morph & Sync Sliders
    document.getElementById('ctrl-sentinel-face-depth')?.addEventListener('input', (e) => {
        sentinelSettings.faceDepth = parseFloat((e.target as HTMLInputElement).value);
        syncMorphUi();
        saveSentinelSettings();
        postToSentinel({ faceDepth: sentinelSettings.faceDepth });
    });
    document.getElementById('ctrl-sentinel-face-density')?.addEventListener('input', (e) => {
        sentinelSettings.faceDensity = parseFloat((e.target as HTMLInputElement).value);
        syncMorphUi();
        saveSentinelSettings();
        postToSentinel({ faceDensity: sentinelSettings.faceDensity });
    });
    document.getElementById('ctrl-sentinel-head-width')?.addEventListener('input', (e) => {
        sentinelSettings.headWidth = parseFloat((e.target as HTMLInputElement).value);
        syncMorphUi();
        saveSentinelSettings();
        postToSentinel({ headWidth: sentinelSettings.headWidth });
    });
    document.getElementById('ctrl-sentinel-expr-gain')?.addEventListener('input', (e) => {
        sentinelSettings.exprGain = parseFloat((e.target as HTMLInputElement).value);
        syncMorphUi();
        saveSentinelSettings();
        postToSentinel({ exprGain: sentinelSettings.exprGain });
    });

    // Attachments & Physics
    document.querySelectorAll<HTMLElement>('[data-sentinel-attach]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const k = btn.dataset.sentinelAttach;
            if (!k) return;
            sentinelSettings.attachments[k] = !sentinelSettings.attachments[k];
            syncAttachUi();
            saveSentinelSettings();
            postToSentinel({ attachments: { [k]: sentinelSettings.attachments[k] } });
        });
    });
    document.getElementById('btn-sentinel-attach-all')?.addEventListener('click', () => {
        for (const k of Object.keys(DEFAULT_SENTINEL_ATTACHMENTS)) sentinelSettings.attachments[k] = true;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: sentinelSettings.attachments });
    });
    document.getElementById('btn-sentinel-attach-base')?.addEventListener('click', () => {
        sentinelSettings.attachments = { ...DEFAULT_SENTINEL_ATTACHMENTS };
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: sentinelSettings.attachments });
    });
    document.getElementById('btn-sentinel-attach-off')?.addEventListener('click', () => {
        for (const k of Object.keys(DEFAULT_SENTINEL_ATTACHMENTS)) sentinelSettings.attachments[k] = false;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: sentinelSettings.attachments });
    });

    document.getElementById('tog-sentinel-arc-stairs')?.addEventListener('change', (e) => {
        sentinelSettings.arcStairs = (e.target as HTMLInputElement).checked;
        saveSentinelSettings();
        postToSentinel({ arcStairs: sentinelSettings.arcStairs });
    });
    document.getElementById('ctrl-sentinel-arc-sep')?.addEventListener('input', (e) => {
        sentinelSettings.arcSep = parseFloat((e.target as HTMLInputElement).value);
        if (!sentinelSettings.arcStairs) sentinelSettings.arcStairs = true;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ arcStairs: sentinelSettings.arcStairs, arcSep: sentinelSettings.arcSep });
    });
    document.getElementById('ctrl-sentinel-pod-ear-sep')?.addEventListener('input', (e) => {
        sentinelSettings.podEarSep = parseFloat((e.target as HTMLInputElement).value);
        if (!sentinelSettings.attachments.earPods) sentinelSettings.attachments.earPods = true;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: { earPods: true }, podEarSep: sentinelSettings.podEarSep });
    });

    document.getElementById('ctrl-sentinel-neural-count')?.addEventListener('input', (e) => {
        sentinelSettings.neuralCount = parseFloat((e.target as HTMLInputElement).value);
        if (!sentinelSettings.attachments.neuralTubes) sentinelSettings.attachments.neuralTubes = true;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: { neuralTubes: true }, neuralCount: sentinelSettings.neuralCount });
    });
    document.getElementById('ctrl-sentinel-neural-pull')?.addEventListener('input', (e) => {
        sentinelSettings.neuralPull = parseFloat((e.target as HTMLInputElement).value);
        if (!sentinelSettings.attachments.neuralTubes) sentinelSettings.attachments.neuralTubes = true;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: { neuralTubes: true }, neuralPull: sentinelSettings.neuralPull });
    });
    document.getElementById('ctrl-sentinel-neural-inertia')?.addEventListener('input', (e) => {
        sentinelSettings.neuralInertia = parseFloat((e.target as HTMLInputElement).value);
        if (!sentinelSettings.attachments.neuralTubes) sentinelSettings.attachments.neuralTubes = true;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: { neuralTubes: true }, neuralInertia: sentinelSettings.neuralInertia });
    });
    document.getElementById('ctrl-sentinel-neural-gravity')?.addEventListener('input', (e) => {
        sentinelSettings.neuralGravity = parseFloat((e.target as HTMLInputElement).value);
        if (!sentinelSettings.attachments.neuralTubes) sentinelSettings.attachments.neuralTubes = true;
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachments: { neuralTubes: true }, neuralGravity: sentinelSettings.neuralGravity });
    });

    document.getElementById('btn-sentinel-bright-reset')?.addEventListener('click', () => {
        sentinelSettings.attachBrightness = { ...DEFAULT_SENTINEL_BRIGHTNESS };
        setVal('ctrl-sentinel-bright-master', '0.18');
        setText('val-sentinel-bright-master', '0.18');
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ resetAttachBrightness: true });
    });
    document.getElementById('ctrl-sentinel-bright-master')?.addEventListener('input', (e) => {
        const v = parseFloat((e.target as HTMLInputElement).value);
        for (const k of Object.keys(sentinelSettings.attachBrightness)) {
            sentinelSettings.attachBrightness[k] = v;
        }
        setText('val-sentinel-bright-master', v.toFixed(2));
        syncAttachUi();
        saveSentinelSettings();
        postToSentinel({ attachBrightness: sentinelSettings.attachBrightness });
    });
    document.querySelectorAll<HTMLInputElement>('.sentinel-br-slider').forEach((sl) => {
        sl.addEventListener('input', () => {
            const key = sl.dataset.br;
            if (!key) return;
            const v = parseFloat(sl.value);
            sentinelSettings.attachBrightness[key] = v;
            setText(`val-sentinel-br-${key}`, v.toFixed(2));
            saveSentinelSettings();
            postToSentinel({ attachBrightness: { [key]: v } });
        });
    });

    // Eye Adjuster
    const updateSentinelEye = (key: keyof EyeAdjustItem, val: number) => {
        if (sentinelSettings.eyeTarget === 'both') {
            sentinelSettings.eyeLeft[key] = val;
            sentinelSettings.eyeRight[key] = val;
        } else if (sentinelSettings.eyeTarget === 'left') {
            sentinelSettings.eyeLeft[key] = val;
        } else {
            sentinelSettings.eyeRight[key] = val;
        }
        syncEyeUi();
        saveSentinelSettings();
        postToSentinel({ eyeAdjust: { target: sentinelSettings.eyeTarget, [key]: val } });
    };

    document.querySelectorAll<HTMLElement>('[data-sentinel-eye-target]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const t = btn.dataset.sentinelEyeTarget as 'both' | 'left' | 'right' | undefined;
            if (!t) return;
            sentinelSettings.eyeTarget = t;
            syncEyeUi();
        });
    });
    document.getElementById('btn-sentinel-eye-reset')?.addEventListener('click', () => {
        if (sentinelSettings.eyeTarget === 'both') {
            sentinelSettings.eyeLeft = DEFAULT_EYE_ADJUST();
            sentinelSettings.eyeRight = DEFAULT_EYE_ADJUST();
        } else if (sentinelSettings.eyeTarget === 'left') {
            sentinelSettings.eyeLeft = DEFAULT_EYE_ADJUST();
        } else {
            sentinelSettings.eyeRight = DEFAULT_EYE_ADJUST();
        }
        syncEyeUi();
        saveSentinelSettings();
        postToSentinel({
            eyeAdjust: {
                target: sentinelSettings.eyeTarget,
                ...(sentinelSettings.eyeTarget === 'right' ? sentinelSettings.eyeRight : sentinelSettings.eyeLeft),
            },
        });
    });
    document.getElementById('ctrl-sentinel-eye-size')?.addEventListener('input', (e) => updateSentinelEye('size', parseFloat((e.target as HTMLInputElement).value)));
    document.getElementById('ctrl-sentinel-eye-width')?.addEventListener('input', (e) => updateSentinelEye('width', parseFloat((e.target as HTMLInputElement).value)));
    document.getElementById('ctrl-sentinel-eye-height')?.addEventListener('input', (e) => updateSentinelEye('height', parseFloat((e.target as HTMLInputElement).value)));
    document.getElementById('ctrl-sentinel-eye-y')?.addEventListener('input', (e) => updateSentinelEye('dy', parseFloat((e.target as HTMLInputElement).value)));
    document.getElementById('ctrl-sentinel-eye-x')?.addEventListener('input', (e) => updateSentinelEye('dx', parseFloat((e.target as HTMLInputElement).value)));
    document.getElementById('ctrl-sentinel-eye-tilt')?.addEventListener('input', (e) => updateSentinelEye('tilt', parseFloat((e.target as HTMLInputElement).value)));

    // Forward parent cursor coordinates to Sentinel so it sees the cursor even over HUD panels
    window.addEventListener('pointermove', (e: PointerEvent) => {
        if (currentEngine !== 'sentinel' || !sentinelSettings.cursorTracking) return;
        const w = window.innerWidth || 1;
        const h = window.innerHeight || 1;
        const tx = Math.max(-1, Math.min(1, (e.clientX / w) * 2 - 1));
        const ty = Math.max(-1, Math.min(1, (e.clientY / h) * 2 - 1));
        postToSentinel({ cursorTrack: { tx, ty, active: true } });
    }, { passive: true });
    document.addEventListener('pointerleave', () => {
        if (currentEngine === 'sentinel') {
            postToSentinel({ cursorTrack: { tx: 0, ty: 0, active: false } });
        }
    }, { passive: true });

    // Receive status updates back from Sentinel iframe (scan status, webcam sync status)
    window.addEventListener('message', (e: MessageEvent) => {
        if (e.origin !== window.location.origin || !e.data?.sentinelStatus) return;
        const st = e.data.sentinelStatus;
        if (typeof st.scanStatus === 'string') {
            setText('sentinel-scan-status', st.scanStatus);
        }
        const camBtn = document.getElementById('btn-sentinel-cam-sync');
        const camLbl = document.getElementById('sentinel-cam-sync-label');
        const calBtn = document.getElementById('btn-sentinel-calibrate');
        if (typeof st.camLoading === 'boolean' && st.camLoading) {
            if (camLbl) camLbl.textContent = 'Starting AI...';
        } else if (typeof st.camActive === 'boolean') {
            camBtn?.classList.toggle('active', st.camActive);
            if (camLbl) camLbl.textContent = st.camActive ? 'Stop Head Sync' : 'Sync Human Head';
            if (calBtn) calBtn.style.display = st.camActive ? '' : 'none';
        }
    });
}

/* =========================================================================
 * SECTION 9: AUTO BOOTSTRAP
 * ========================================================================= */

if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
}

export {
    state,
    createOrb,
    init,
    setVoiceLevel,
    bindUI,
    bindChat,
    bindLiveBridge,
    applyPreset,
    applyPalette,
    selectState,
    resetToDefaults,
    copyConfigSnippet,
    showToast
};
