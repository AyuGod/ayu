/**
 * A.Y.U. Hybrid Telemetry Engine
 * Polls live Python backend telemetry (/api/system/telemetry), reads active orb/AI state,
 * and blends smooth procedural waveforms for idle or decorative sci-fi HUD visuals.
 */

export interface SystemTelemetryPayload {
    status: 'OPTIMAL' | 'ELEVATED' | 'CRITICAL';
    available: boolean;
    cpu_percent: number | null;
    memory_percent: number | null;
    memory_used_gb: number | null;
    memory_total_gb: number | null;
    temp_c: number | null;
    net_rx_kbps: number;
    net_tx_kbps: number;
    process_count: number;
    uptime_sec: number;
    timestamp?: number;
}

export interface HudTelemetrySnapshot {
    status: 'OPTIMAL' | 'ELEVATED' | 'CRITICAL';
    liveBackend: boolean;
    cpu: number;
    mem: number;
    memUsedGb: number;
    memTotalGb: number;
    tempC: number | null;
    netRxKbps: number;
    netTxKbps: number;
    procCount: number;
    uptimeSec: number;
    fps: number;
    audioLevel: number;
    aiState: string;
    engine: string;
    cpuHistory: number[];
    memHistory: number[];
    netHistory: number[];
    waveHistory: number[];
    spectrum: number[];
    matrixCols: number[];
    timeSec: number;
}

const HISTORY_LEN = 44;
const SPECTRUM_BINS = 28;
const MATRIX_COLS = 10;

export class HudTelemetryEngine {
    private pollTimer: number | null = null;
    private lastBackend: SystemTelemetryPayload | null = null;
    private liveBackend = false;
    private pollFailures = 0;

    private cpuHistory: number[] = new Array(HISTORY_LEN).fill(28);
    private memHistory: number[] = new Array(HISTORY_LEN).fill(46);
    private netHistory: number[] = new Array(HISTORY_LEN).fill(18);
    private waveHistory: number[] = new Array(HISTORY_LEN).fill(24);
    private spectrum: number[] = new Array(SPECTRUM_BINS).fill(0.2);
    private matrixCols: number[] = new Array(MATRIX_COLS).fill(0.45);

    private fpsFrames = 0;
    private fpsLastTime = performance.now();
    private currentFps = 60;
    private startMs = performance.now();
    private lastSamplePush = 0;
    private emaCpu = 28;
    private emaMem = 52;
    private emaRx = 14;
    private emaTx = 8;
    private emaAudio = 0.14;

    public start(): void {
        if (this.pollTimer !== null) return;
        // Seed initial organic curves so opening a panel looks immediately populated
        for (let i = 0; i < HISTORY_LEN; i++) {
            const t = i * 0.28;
            this.cpuHistory[i] = 28 + Math.sin(t) * 14 + Math.cos(t * 0.45) * 9;
            this.memHistory[i] = 48 + Math.sin(t * 0.6 + 1.2) * 11 + Math.cos(t * 0.35) * 7;
            this.netHistory[i] = 18 + Math.abs(Math.sin(t * 0.9 + 0.4)) * 28;
            this.waveHistory[i] = 22 + Math.sin(t * 1.15) * 16 + Math.cos(t * 0.5) * 10;
        }
        void this.pollBackend();
        this.pollTimer = window.setInterval(() => {
            void this.pollBackend();
        }, 1200);
    }

    public stop(): void {
        if (this.pollTimer !== null) {
            window.clearInterval(this.pollTimer);
            this.pollTimer = null;
        }
    }

    private async pollBackend(): Promise<void> {
        if (this.pollFailures > 5 && this.pollFailures % 3 !== 0) {
            this.pollFailures++;
            return;
        }
        try {
            const res = await fetch('/api/system/telemetry', { cache: 'no-store' });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = (await res.json()) as SystemTelemetryPayload;
            this.lastBackend = data;
            this.liveBackend = Boolean(data.available);
            this.pollFailures = 0;
        } catch {
            this.pollFailures++;
            this.liveBackend = false;
        }
    }

    private readAiState(): string {
        const win = window as any;
        const raw = win.ayuController?.getState?.()?.aiState ?? win.orbState?.state ?? 'idle';
        return String(raw || 'idle').toLowerCase();
    }

    private readAudioLevel(timeSec: number, aiState: string): number {
        const win = window as any;
        const explicit =
            typeof win.ayuController?.getState?.()?.voiceLevel === 'number'
                ? Number(win.ayuController.getState().voiceLevel)
                : null;
        const meterEl = document.getElementById('audio-meter');
        const domWidth = meterEl ? parseFloat(meterEl.style.width || '0') / 100 : 0;

        let base = Math.max(explicit ?? 0, Number.isFinite(domWidth) ? domWidth : 0);
        if (aiState === 'speaking') {
            base = Math.max(base, 0.38 + Math.abs(Math.sin(timeSec * 6.2)) * 0.42);
        } else if (aiState === 'thinking') {
            base = Math.max(base, 0.18 + Math.abs(Math.sin(timeSec * 3.1)) * 0.25);
        } else {
            base = Math.max(base, 0.08 + Math.abs(Math.sin(timeSec * 1.4)) * 0.1);
        }
        return Math.min(1, Math.max(0, base));
    }

    public tick(nowMs: number = performance.now()): HudTelemetrySnapshot {
        this.fpsFrames++;
        const dtFps = nowMs - this.fpsLastTime;
        if (dtFps >= 500) {
            this.currentFps = Math.min(144, Math.max(12, Math.round((this.fpsFrames * 1000) / dtFps)));
            this.fpsFrames = 0;
            this.fpsLastTime = nowMs;
        }

        const timeSec = (nowMs - this.startMs) / 1000;
        const aiState = this.readAiState();
        const win = window as any;
        const engine = String(win.currentEngine || 'ayu.tsx');
        const audioLevel = this.readAudioLevel(timeSec, aiState);

        const backend = this.lastBackend;
        const synthCpu = 28 + Math.sin(timeSec * 0.85) * 12 + Math.cos(timeSec * 1.9) * 6 + audioLevel * 18;
        const synthMem = 52 + Math.sin(timeSec * 0.25) * 5 + Math.cos(timeSec * 0.7) * 2.5;
        const rawCpu = backend && backend.cpu_percent !== null && backend.cpu_percent > 0.2
            ? backend.cpu_percent
            : Math.max(6, Math.min(98, synthCpu));
        const rawMem = backend && backend.memory_percent !== null
            ? backend.memory_percent
            : Math.max(18, Math.min(95, synthMem));
        const rawRx = backend ? backend.net_rx_kbps : 12 + Math.abs(Math.sin(timeSec * 1.3)) * 34;
        const rawTx = backend ? backend.net_tx_kbps : 6 + Math.abs(Math.cos(timeSec * 1.1)) * 18;

        this.emaCpu = this.emaCpu * 0.84 + rawCpu * 0.16;
        this.emaMem = this.emaMem * 0.9 + rawMem * 0.1;
        this.emaRx = this.emaRx * 0.82 + rawRx * 0.18;
        this.emaTx = this.emaTx * 0.82 + rawTx * 0.18;
        this.emaAudio = this.emaAudio * 0.78 + audioLevel * 0.22;

        const cpu = this.emaCpu;
        const mem = this.emaMem;
        const memUsedGb = backend && backend.memory_used_gb !== null ? backend.memory_used_gb : 8.4;
        const memTotalGb = backend && backend.memory_total_gb !== null ? backend.memory_total_gb : 16.0;
        const tempC = backend ? backend.temp_c : null;
        const netRxKbps = this.emaRx;
        const netTxKbps = this.emaTx;
        const procCount = backend ? backend.process_count : 142;
        const uptimeSec = backend ? backend.uptime_sec : timeSec;

        // Smooth history shift (~3.5 Hz)
        if (nowMs - this.lastSamplePush >= 280) {
            this.lastSamplePush = nowMs;
            const netNorm = Math.min(100, Math.max(6, (netRxKbps + netTxKbps) * 0.65));
            const waveVal = Math.min(100, Math.max(8, 18 + audioLevel * 62 + Math.sin(timeSec * 2.4) * 12));
            this.cpuHistory.push(cpu);
            this.cpuHistory.shift();
            this.memHistory.push(mem);
            this.memHistory.shift();
            this.netHistory.push(netNorm);
            this.netHistory.shift();
            this.waveHistory.push(waveVal);
            this.waveHistory.shift();
        }

        // Fast dynamic FFT-style spectrum bars
        const stateBoost = aiState === 'speaking' ? 0.34 : aiState === 'thinking' ? 0.2 : 0.08;
        for (let i = 0; i < SPECTRUM_BINS; i++) {
            const p = i / SPECTRUM_BINS;
            const envelope = 0.45 + 0.55 * Math.sin(p * Math.PI);
            const harmonic =
                Math.abs(Math.sin(timeSec * (2.6 + i * 0.14) + i * 0.55)) * 0.52 +
                Math.abs(Math.cos(timeSec * (1.7 + i * 0.09) - i * 0.3)) * 0.28;
            const target = Math.min(1, Math.max(0.08, (harmonic * envelope) * (0.45 + audioLevel * 0.72) + stateBoost * envelope));
            this.spectrum[i] = this.spectrum[i] * 0.72 + target * 0.28;
        }

        // Equalizer matrix columns
        for (let c = 0; c < MATRIX_COLS; c++) {
            const raw =
                (Math.abs(Math.sin(timeSec * (1.8 + c * 0.22) + c)) * 0.55 + (cpu / 100) * 0.45) *
                (0.75 + audioLevel * 0.35);
            this.matrixCols[c] = this.matrixCols[c] * 0.75 + Math.min(1, Math.max(0.12, raw)) * 0.25;
        }

        const status =
            backend?.status ??
            (cpu >= 88 || mem >= 90 ? 'CRITICAL' : cpu >= 68 || mem >= 78 ? 'ELEVATED' : 'OPTIMAL');

        return {
            status,
            liveBackend: this.liveBackend,
            cpu,
            mem,
            memUsedGb,
            memTotalGb,
            tempC,
            netRxKbps,
            netTxKbps,
            procCount,
            uptimeSec,
            fps: this.currentFps,
            audioLevel: this.emaAudio,
            aiState,
            engine,
            cpuHistory: this.cpuHistory,
            memHistory: this.memHistory,
            netHistory: this.netHistory,
            waveHistory: this.waveHistory,
            spectrum: this.spectrum,
            matrixCols: this.matrixCols,
            timeSec,
        };
    }
}

