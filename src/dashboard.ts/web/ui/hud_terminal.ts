/**
 * A.Y.U. On-Demand Holographic Terminal Manager
 * Dual-mode streaming terminal panels inside the exact 1:1 chamfered SVG frame.
 */

export type TerminalLevel = 'INFO' | 'OK' | 'WARN' | 'ERR' | 'CMD';

export interface HudTerminalMeta {
    status?: string;
    turn?: string;
    provider?: string;
    model?: string;
    active_tool?: string;
    elapsed_s?: number;
    goal?: string;
    prompt_tokens?: number;
    last_prompt_tokens?: number;
    completion_tokens?: number;
    cached_tokens?: number;
    context_budget_tokens?: number;
    is_stagnant?: boolean;
}

export interface HudTerminalOptions {
    id: string;
    title?: string;
    side?: 'left' | 'right';
    tag?: string;
    lines?: string[];
    stream?: boolean;
    meta?: HudTerminalMeta;
    onlyIfSentinel?: boolean;
}

interface TerminalRecord {
    id: string;
    title: string;
    side: 'left' | 'right';
    tag: string;
    el: HTMLElement;
    tagEl: HTMLElement;
    metaEl: HTMLElement;
    outEl: HTMLElement;
    countEl: HTMLElement;
    lineCount: number;
    typingQueue: Array<{ text: string; level: TerminalLevel }>;
    typingTimer: number | null;
}

function fmtTok(n: number | undefined): string {
    const v = Math.max(0, Number(n || 0));
    if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
    if (v >= 1_000) return `${(v / 1_000).toFixed(1)}k`;
    return `${Math.round(v)}`;
}

function fmtElapsed(sec: number | undefined): string {
    const s = Math.max(0, Number(sec || 0));
    if (s >= 60) {
        const m = Math.floor(s / 60);
        const r = Math.floor(s % 60);
        return `${m}m ${String(r).padStart(2, '0')}s`;
    }
    return `${s.toFixed(1)}s`;
}

function escHtml(s: string): string {
    return String(s ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function isSentinelModeActive(): boolean {
    const frame = document.getElementById('sentinel-frame') as HTMLIFrameElement | null;
    if (!frame) return false;
    const style = window.getComputedStyle(frame);
    return style.display !== 'none' && style.visibility !== 'hidden' && parseFloat(style.opacity || '1') > 0.05;
}

const MAX_LINES = 250;
const ANSI_REGEX = /\u001b\[[0-9;]*[a-zA-Z]/g;

function stripAnsi(s: string): string {
    return String(s ?? '').replace(ANSI_REGEX, '');
}

function nowStamp(): string {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`;
}

function inferLevel(text: string, explicit?: TerminalLevel): TerminalLevel {
    if (explicit) return explicit;
    if (/^\s*\[?(err|error|fail|crit)/i.test(text)) return 'ERR';
    if (/^\s*\[?(warn|caution)/i.test(text)) return 'WARN';
    if (/^\s*\[?(ok|done|pass|ready|online)/i.test(text)) return 'OK';
    if (/^\s*[>$#]\s|^\[?cmd/i.test(text)) return 'CMD';
    return 'INFO';
}

export class HudTerminalManager {
    private terminals = new Map<string, TerminalRecord>();
    private onLifecycle: (side: 'left' | 'right', action: 'spawn' | 'close', el?: HTMLElement) => void;

    constructor(onLifecycle: (side: 'left' | 'right', action: 'spawn' | 'close', el?: HTMLElement) => void) {
        this.onLifecycle = onLifecycle;
    }

    public spawn(opts: HudTerminalOptions): HTMLElement | null {
        const id = String(opts.id || '').trim().toLowerCase();
        if (!id) return null;

        if (opts.onlyIfSentinel && !isSentinelModeActive()) {
            return null;
        }

        const existing = this.terminals.get(id);
        if (existing) {
            if (opts.tag) {
                existing.tag = opts.tag.toUpperCase();
                existing.tagEl.textContent = existing.tag;
            }
            if (opts.meta) {
                this.renderMeta(existing, opts.meta);
            }
            if (opts.lines?.length) {
                for (const line of opts.lines) this.append(id, line, undefined, opts.stream !== false);
            }
            this.onLifecycle(existing.side, 'spawn', existing.el);
            return existing.el;
        }

        const side: 'left' | 'right' = opts.side === 'left' ? 'left' : 'right';
        const container = document.getElementById(side === 'left' ? 'hud-wing-left' : 'hud-wing-right');
        if (!container) return null;

        const title = (opts.title || `TERMINAL · ${id.toUpperCase()}`).toUpperCase();
        const tag = (opts.tag || 'LIVE').toUpperCase();

        const mod = document.createElement('section');
        mod.className = 'hud-module hud-terminal-module';
        mod.id = `hud-term-${id}`;
        mod.dataset.terminalId = id;
        mod.innerHTML = `
            <svg class="hud-frame-svg" aria-hidden="true"></svg>
            <span class="hud-flare hud-flare-tl" aria-hidden="true"></span>
            <span class="hud-flare hud-flare-tr" aria-hidden="true"></span>
            <span class="hud-flare hud-flare-bl" aria-hidden="true"></span>
            <span class="hud-flare hud-flare-br" aria-hidden="true"></span>
            <div class="hud-module-surface">
                <div class="hud-module-header">
                    <div class="hud-module-title-wrap">
                        <span class="hud-module-pip"></span>
                        <span class="hud-module-title">${title}</span>
                    </div>
                    <div class="hud-module-status">
                        <span class="hud-status-tag" id="hud-term-tag-${id}">${tag}</span>
                        <button type="button" class="hud-mod-close" data-term-close="${id}" title="Close Terminal">×</button>
                    </div>
                </div>
                <div class="hud-module-body">
                    <div class="hud-term-meta is-hidden" id="hud-term-meta-${id}"></div>
                    <div class="hud-term-output" id="hud-term-out-${id}"></div>
                    <div class="hud-term-footer">
                        <span>STREAM READY <span class="hud-term-cursor"></span></span>
                        <span id="hud-term-cnt-${id}">0 LN</span>
                    </div>
                </div>
            </div>
        `;

        container.appendChild(mod);
        const tagEl = mod.querySelector<HTMLElement>(`#hud-term-tag-${id}`)!;
        const metaEl = mod.querySelector<HTMLElement>(`#hud-term-meta-${id}`)!;
        const outEl = mod.querySelector<HTMLElement>(`#hud-term-out-${id}`)!;
        const countEl = mod.querySelector<HTMLElement>(`#hud-term-cnt-${id}`)!;

        mod.querySelector<HTMLButtonElement>(`[data-term-close="${id}"]`)?.addEventListener('click', () => {
            this.close(id);
        });

        const rec: TerminalRecord = {
            id,
            title,
            side,
            tag,
            el: mod,
            tagEl,
            metaEl,
            outEl,
            countEl,
            lineCount: 0,
            typingQueue: [],
            typingTimer: null,
        };
        this.terminals.set(id, rec);

        if (opts.meta) {
            this.renderMeta(rec, opts.meta);
        }

        if (opts.lines?.length) {
            for (const line of opts.lines) this.append(id, line, undefined, opts.stream !== false);
        }

        this.onLifecycle(side, 'spawn', mod);
        return mod;
    }

    public updateMeta(idRaw: string, meta: HudTerminalMeta, tag?: string): void {
        const id = String(idRaw || '').trim().toLowerCase();
        const rec = this.terminals.get(id);
        if (!rec) return;
        if (tag) {
            rec.tag = tag.toUpperCase();
            rec.tagEl.textContent = rec.tag;
        }
        this.renderMeta(rec, meta);
    }

    private renderMeta(rec: TerminalRecord, meta: HudTerminalMeta): void {
        const status = String(meta.status || rec.tag || 'LIVE').toUpperCase();
        const statusCls =
            status.includes('FAIL') || status.includes('ERR') ? 'is-crit'
                : status.includes('STAG') || status.includes('WARN') ? 'is-warn'
                    : status.includes('COMPLET') || status.includes('DONE') || status.includes('OK') ? 'is-ok'
                        : 'is-live';

        rec.tag = status;
        rec.tagEl.textContent = status;

        const turn = meta.turn ? escHtml(meta.turn) : '--';
        const prov = [meta.provider, meta.model].filter(Boolean).join(' · ') || 'auto-router';
        const tool = meta.active_tool ? escHtml(meta.active_tool) : 'idle';
        const elapsed = fmtElapsed(meta.elapsed_s);

        const lastCtx = Number(meta.last_prompt_tokens || 0);
        const budget = Math.max(1, Number(meta.context_budget_tokens || 48_000));
        const pct = Math.min(100, Math.round((lastCtx / budget) * 100));
        const barCls = pct >= 85 ? 'is-crit' : pct >= 65 ? 'is-warn' : '';

        const totalIn = fmtTok(meta.prompt_tokens);
        const totalOut = fmtTok(meta.completion_tokens);
        const totalCache = fmtTok(meta.cached_tokens);
        const goalHtml = meta.goal
            ? `<div class="hud-term-goal" title="${escHtml(meta.goal)}">${escHtml(meta.goal)}</div>`
            : '';

        rec.metaEl.classList.remove('is-hidden');
        rec.metaEl.innerHTML = `
            <div class="hud-term-meta-top">
                <span class="hud-term-badge ${statusCls}">${escHtml(status)}</span>
                <span class="hud-term-kv"><b>TURN</b> ${turn}</span>
                <span class="hud-term-kv"><b>TOOL</b> ${tool}</span>
                <span class="hud-term-kv"><b>TIME</b> ${elapsed}</span>
            </div>
            <div class="hud-term-meta-mid">
                <span class="hud-term-model" title="${escHtml(prov)}">${escHtml(prov)}</span>
                <span class="hud-term-tokens">IN ${totalIn} · OUT ${totalOut} · CACHE ${totalCache}</span>
            </div>
            <div class="hud-term-ctx">
                <div class="hud-term-ctx-head">
                    <span>CONTEXT WINDOW</span>
                    <span>${fmtTok(lastCtx)} / ${fmtTok(budget)} (${pct}%)</span>
                </div>
                <div class="hud-term-ctx-track">
                    <div class="hud-term-ctx-fill ${barCls}" style="width: ${pct}%"></div>
                </div>
            </div>
            ${goalHtml}
        `;
    }

    public append(idRaw: string, textRaw: string, level?: TerminalLevel, animateTyping = true): void {
        const id = String(idRaw || '').trim().toLowerCase();
        const rec = this.terminals.get(id);
        if (!rec) return;

        const clean = stripAnsi(textRaw);
        const lvl = inferLevel(clean, level);

        if (!animateTyping || clean.length > 180) {
            this.writeLineImmediate(rec, clean, lvl);
            return;
        }

        rec.typingQueue.push({ text: clean, level: lvl });
        if (rec.typingTimer === null) {
            this.drainQueue(rec);
        }
    }

    private drainQueue(rec: TerminalRecord): void {
        const next = rec.typingQueue.shift();
        if (!next) {
            rec.typingTimer = null;
            return;
        }

        const msgSpan = this.writeLineImmediate(rec, '', next.level);
        const full = next.text;
        let idx = 0;
        const step = Math.max(2, Math.ceil(full.length / 26));

        const tick = () => {
            idx = Math.min(full.length, idx + step);
            msgSpan.textContent = full.slice(0, idx);
            rec.outEl.scrollTop = rec.outEl.scrollHeight;
            if (idx < full.length) {
                rec.typingTimer = window.setTimeout(tick, 14);
            } else {
                rec.typingTimer = window.setTimeout(() => this.drainQueue(rec), 18);
            }
        };
        tick();
    }

    private writeLineImmediate(rec: TerminalRecord, text: string, level: TerminalLevel): HTMLElement {
        const row = document.createElement('div');
        row.className = 'hud-term-line';

        const ts = document.createElement('span');
        ts.className = 'hud-term-ts';
        ts.textContent = nowStamp();

        const lvlEl = document.createElement('span');
        lvlEl.className = `hud-term-lvl is-${level.toLowerCase()}`;
        lvlEl.textContent = level;

        const msgEl = document.createElement('span');
        msgEl.className = 'hud-term-msg';
        msgEl.textContent = text;

        row.append(ts, lvlEl, msgEl);
        rec.outEl.appendChild(row);
        rec.lineCount++;

        while (rec.outEl.childElementCount > MAX_LINES) {
            rec.outEl.firstElementChild?.remove();
        }
        rec.countEl.textContent = `${rec.outEl.childElementCount} LN`;
        rec.outEl.scrollTop = rec.outEl.scrollHeight;
        return msgEl;
    }

    public clear(idRaw: string): void {
        const id = String(idRaw || '').trim().toLowerCase();
        const rec = this.terminals.get(id);
        if (!rec) return;
        if (rec.typingTimer !== null) {
            window.clearTimeout(rec.typingTimer);
            rec.typingTimer = null;
        }
        rec.typingQueue = [];
        rec.outEl.innerHTML = '';
        rec.lineCount = 0;
        rec.countEl.textContent = '0 LN';
    }

    public close(idRaw: string): boolean {
        const id = String(idRaw || '').trim().toLowerCase();
        const rec = this.terminals.get(id);
        if (!rec) return false;
        if (rec.typingTimer !== null) {
            window.clearTimeout(rec.typingTimer);
            rec.typingTimer = null;
        }
        rec.el.remove();
        this.terminals.delete(id);
        this.onLifecycle(rec.side, 'close');
        return true;
    }

    public closeAll(): void {
        for (const id of Array.from(this.terminals.keys())) {
            this.close(id);
        }
    }

    public list(): Array<{ id: string; title: string; side: 'left' | 'right'; lines: number }> {
        return Array.from(this.terminals.values()).map((r) => ({
            id: r.id,
            title: r.title,
            side: r.side,
            lines: r.outEl.childElementCount,
        }));
    }
}

