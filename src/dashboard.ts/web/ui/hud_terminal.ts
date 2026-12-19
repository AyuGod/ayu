/**
 * A.Y.U. On-Demand Holographic Terminal Manager
 * Dual-mode streaming terminal panels inside the exact 1:1 chamfered SVG frame.
 */

export type TerminalLevel = 'INFO' | 'OK' | 'WARN' | 'ERR' | 'CMD';

export interface HudTerminalOptions {
    id: string;
    title?: string;
    side?: 'left' | 'right';
    tag?: string;
    lines?: string[];
    stream?: boolean;
}

interface TerminalRecord {
    id: string;
    title: string;
    side: 'left' | 'right';
    tag: string;
    el: HTMLElement;
    outEl: HTMLElement;
    countEl: HTMLElement;
    lineCount: number;
    typingQueue: Array<{ text: string; level: TerminalLevel }>;
    typingTimer: number | null;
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

        const existing = this.terminals.get(id);
        if (existing) {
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
                        <span class="hud-status-tag">${tag}</span>
                        <button type="button" class="hud-mod-close" data-term-close="${id}" title="Close Terminal">×</button>
                    </div>
                </div>
                <div class="hud-module-body">
                    <div class="hud-term-output" id="hud-term-out-${id}"></div>
                    <div class="hud-term-footer">
                        <span>STREAM READY <span class="hud-term-cursor"></span></span>
                        <span id="hud-term-cnt-${id}">0 LN</span>
                    </div>
                </div>
            </div>
        `;

        container.appendChild(mod);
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
            outEl,
            countEl,
            lineCount: 0,
            typingQueue: [],
            typingTimer: null,
        };
        this.terminals.set(id, rec);

        if (opts.lines?.length) {
            for (const line of opts.lines) this.append(id, line, undefined, opts.stream !== false);
        }

        this.onLifecycle(side, 'spawn', mod);
        return mod;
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

