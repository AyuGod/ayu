/**
 * ═════════════════════════════════════════════════════════════════════════════
 * A.Y.U. Neural Chat Panel Controller
 * z:\A.Y.U.bkp\src\dashboard.ts\chat\chat.ts
 *
 * Capabilities:
 * 1. Full-duplex User & AI Speech & Text Transcription with strict deduplication.
 * 2. Centered Inline Tool Execution Badges ("aligned center in line") with lifecycle state tracking.
 * 3. Experiential Doubt Clarifier Question Cards with Small Input Field.
 * 4. Interactive Action Confirmations & Quick Chips.
 * ═════════════════════════════════════════════════════════════════════════════
 */

import type { DashBridge } from '../web/script';

export interface ToolEventData {
    tool?: string;
    name?: string;
    phase?: string;
    status?: string;
    args?: string;
    elapsed?: string;
    result?: string;
    raw?: string;
    [key: string]: any;
}

export interface DoubtClarifyData {
    id?: string;
    question?: string;
    original_target?: string;
    suggested_target?: string;
    entity_type?: string;
    candidates?: Array<[string, number]>;
    [key: string]: any;
}

export interface TranscriptData {
    text?: string;
    speaker?: string;
    final?: boolean;
    [key: string]: any;
}

export interface ConfirmationData {
    id: string;
    title?: string;
    description?: string;
}

declare global {
    interface Window {
        dashBridge: DashBridge;
        chatManager?: ChatManager;
        situationalOrchestrator?: {
            setSituation: (situation: string) => void;
            setFocusMode?: (enabled: boolean) => void;
            isFocusMode?: boolean;
            [key: string]: any;
        };
        _appendLiveTranscript?: (speaker: string, text: string) => void;
        _showToolConfirmationCard?: (id: string, title: string, desc: string) => void;
    }
}

export function escapeHtml(str: string | null | undefined): string {
    if (!str) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

export function formatTime(date?: Date): string {
    return (date || new Date()).toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit'
    });
}

export class ChatManager {
    public container: HTMLElement | null;
    public input: HTMLInputElement | null;
    public sendBtn: HTMLElement | null;
    public activeAiMsg: HTMLElement | null;
    public toolCalls: Map<string, HTMLElement>;
    public doubtCards: Map<string, HTMLElement>;
    public initialized: boolean;
    public bridgeBound: boolean;

    // Deduplication guards
    private lastUserText: string;
    private lastUserTime: number;
    private lastAiText: string;
    private lastAiTime: number;

    constructor() {
        this.container = null;
        this.input = null;
        this.sendBtn = null;
        this.activeAiMsg = null;
        this.toolCalls = new Map();
        this.doubtCards = new Map();
        this.initialized = false;
        this.bridgeBound = false;

        this.lastUserText = '';
        this.lastUserTime = 0;
        this.lastAiText = '';
        this.lastAiTime = 0;
    }

    public init(): void {
        this.container = document.getElementById('chat-messages');
        this.input = document.getElementById('chat-input') as HTMLInputElement | null;
        this.sendBtn = document.getElementById('chat-send');

        if (!this.container) {
            console.warn('[ChatManager] #chat-messages not found in DOM.');
            return;
        }

        if (!this.initialized) {
            this._bindInputEvents();
            this.initialized = true;
            console.info('[ChatManager] Neural Chat Panel input controls wired.');
        }

        this.bindBridge();
    }

    public bindBridge(): void {
        if (this.bridgeBound) return;
        if (!window.dashBridge) {
            // DashBridge may be initialized by script.ts slightly after chat.ts
            const timer = setInterval(() => {
                if (window.dashBridge && !this.bridgeBound) {
                    clearInterval(timer);
                    this._bindBridgeEvents();
                }
            }, 50);
            setTimeout(() => clearInterval(timer), 6000);
            return;
        }
        this._bindBridgeEvents();
    }

    private _bindInputEvents(): void {
        if (this.sendBtn) {
            this.sendBtn.addEventListener('click', (e: Event) => {
                e.stopImmediatePropagation();
                this.handleSendMessage();
            });
        }

        if (this.input) {
            this.input.addEventListener('keydown', (e: KeyboardEvent) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    e.stopImmediatePropagation();
                    this.handleSendMessage();
                }
            });
        }

        // Quick suggestion chips
        document.querySelectorAll<HTMLButtonElement>('.chat-chip').forEach(chip => {
            chip.addEventListener('click', (e: Event) => {
                e.stopImmediatePropagation();
                const cmd = chip.getAttribute('data-command');
                if (cmd) {
                    if (cmd === 'doubt:test' || cmd.startsWith('doubt:')) {
                        this.triggerTestDoubt();
                    } else {
                        this.handleSendMessage(cmd);
                    }
                }
            });
        });
    }

    private _bindBridgeEvents(): void {
        if (this.bridgeBound || !window.dashBridge) {
            return;
        }
        this.bridgeBound = true;
        console.info('[ChatManager] Bound to window.dashBridge successfully.');

        // Transcripts: finalized full utterances
        window.dashBridge.on('transcript', (data: TranscriptData) => {
            if (!data || !data.text) return;
            const text = String(data.text).trim();
            if (!text) return;

            const speaker = (data.speaker || 'ai').toLowerCase();
            const isFinal = data.final !== false;

            if (speaker === 'user') {
                this.appendUserMessage(text);
            } else {
                this.appendAiMessage(text, false, isFinal);
            }
        });

        // Streaming text chunks from AI
        window.dashBridge.on('transcript_chunk', (data: TranscriptData) => {
            if (!data || !data.text) return;
            this.appendAiMessage(data.text, true, false);
        });

        // Legacy feed_text event
        window.dashBridge.on('feed_text', (data: string | { text?: string }) => {
            const txt = typeof data === 'string' ? data : data && data.text ? data.text : '';
            if (txt) {
                this.appendAiMessage(txt, true, false);
            }
        });

        // Centered inline tool execution lines (from structured tool_event)
        window.dashBridge.on('tool_event', (data: ToolEventData) => {
            if (!data) return;
            const phase = data.phase || (data.status === 'completed' ? 'finished' : 'running');
            const raw = data.raw || '';
            let name = data.tool || data.name || '';
            let args = data.args || '';
            let elapsed = data.elapsed || '';
            let result = data.result || '';

            if (raw) {
                if (raw.includes("Executing '")) {
                    const match = raw.match(/Executing '([^']+)'(.*)/);
                    if (match) {
                        name = match[1];
                        args = match[2].replace(/^ args=/, '').trim();
                    }
                } else if (raw.includes("Finished '")) {
                    const match = raw.match(/Finished '([^']+)' \(([^)]+)\)(?: -> (.*))?/);
                    if (match) {
                        name = match[1];
                        elapsed = match[2];
                        result = match[3] || '';
                    }
                } else if (raw.includes('failed')) {
                    const match = raw.match(/Tool '([^']+)' failed/);
                    if (match) {
                        name = match[1];
                    }
                } else {
                    const genericMatch = raw.match(/^([a-zA-Z0-9_]+)(?:\s*\((.*)\)|\s+args=(.*))?$/);
                    if (genericMatch) {
                        name = genericMatch[1];
                        args = (genericMatch[2] || genericMatch[3] || '').trim();
                    }
                }
            }

            // Normalize tool name: strip stray parens or parameter fragments
            if (name) {
                const normMatch = name.match(/^['"]?([a-zA-Z0-9_]+)/);
                if (normMatch) {
                    const extracted = normMatch[1];
                    if (name.length > extracted.length && !args) {
                        args = name.substring(extracted.length).replace(/^[('"\s]+/, '').replace(/[)'"\s]+$/, '');
                    }
                    name = extracted;
                }
            }

            this.appendToolLine(name || 'system_tool', phase, args, elapsed, result);
        });

        // Doubt clarifier event: "AI is Questioning"
        window.dashBridge.on('doubt_clarify', (data: DoubtClarifyData) => {
            if (data) {
                this.showDoubtQuestionCard(data);
            }
        });

        // Action Confirmation Card
        window.dashBridge.on('confirm', (data: ConfirmationData) => {
            if (data && data.id) {
                this.showConfirmationCard(
                    data.id,
                    data.title || 'Action Confirmation',
                    data.description || ''
                );
            }
        });

        window.dashBridge.on('hide_confirm', () => {
            document.querySelectorAll('.chat-confirm-card').forEach(c => c.remove());
        });
    }

    // ── User Message Transcription ──────────────────────────────────────────
    public appendUserMessage(text: string, timeStr?: string): void {
        if (!text || !this.container) return;
        const clean = text.trim();
        if (!clean) return;

        // Strict deduplication guard (2.5 second window for exact match)
        const now = Date.now();
        if (clean === this.lastUserText && now - this.lastUserTime < 2500) {
            return;
        }
        this.lastUserText = clean;
        this.lastUserTime = now;

        this.finalizeAiStream();

        const msgDiv = document.createElement('div');
        msgDiv.className = 'chat-msg user';

        const time = timeStr || formatTime();
        msgDiv.innerHTML = `
            <div class="chat-msg-header">
                <span class="chat-time">${time}</span>
                <span class="chat-sender">Operator</span>
                <span class="chat-avatar">OP</span>
            </div>
            <div class="chat-bubble">${escapeHtml(clean)}</div>
        `;

        this.container.appendChild(msgDiv);
        this.scrollToBottom();
    }

    // ── AI Message Transcription (with Streaming Support) ─────────────────
    public completeAllRunningTools(): void {
        this.toolCalls.forEach((lineDiv, toolName) => {
            if (lineDiv && lineDiv.isConnected) {
                const pill = lineDiv.querySelector('.chat-tool-pill');
                if (pill && pill.classList.contains('running')) {
                    pill.className = 'chat-tool-pill completed';
                    pill.innerHTML = `
                        <span class="tool-icon">⚡</span>
                        <span class="tool-badge">TOOL</span>
                        <span class="tool-name">${escapeHtml(toolName)}</span>
                        <span class="tool-status-tag completed">✓ COMPLETED</span>
                    `;
                }
            }
        });
        this.toolCalls.clear();
    }

    public appendAiMessage(
        text: string,
        isChunk = false,
        isFinal = false,
        timeStr: string | null = null
    ): void {
        if (!text || !this.container) return;
        const clean = text.trim();

        // Any ongoing tool call automatically transitions to completed when AI responds
        this.completeAllRunningTools();

        if (isFinal) {
            // Strict deduplication guard for final AI response
            const now = Date.now();
            if (clean === this.lastAiText && now - this.lastAiTime < 2500) {
                return;
            }
            this.lastAiText = clean;
            this.lastAiTime = now;
        }

        const time = timeStr || formatTime();

        if (isChunk) {
            // If there's an ongoing streaming bubble, append chunk directly
            if (this.activeAiMsg && this.activeAiMsg.isConnected) {
                const bubble = this.activeAiMsg.querySelector('.chat-bubble');
                if (bubble) {
                    bubble.textContent += text;
                    this.scrollToBottom();
                    return;
                }
            }
        }

        // If we already have an active un-finalized bubble and this is a finalized full utterance:
        if (isFinal && this.activeAiMsg && this.activeAiMsg.isConnected) {
            const bubble = this.activeAiMsg.querySelector('.chat-bubble');
            if (bubble) {
                bubble.textContent = clean;
                this.activeAiMsg.classList.remove('streaming');
                this.activeAiMsg.classList.add('finalized');
                this.activeAiMsg = null;
                this.scrollToBottom();
                return;
            }
        }

        // Create new AI bubble
        const msgDiv = document.createElement('div');
        msgDiv.className = `chat-msg ai ${isFinal ? 'finalized' : 'streaming'}`;

        msgDiv.innerHTML = `
            <div class="chat-msg-header">
                <span class="chat-avatar">AI</span>
                <span class="chat-sender">AYU Neural Core</span>
                <span class="chat-time">${time}</span>
            </div>
            <div class="chat-bubble">${escapeHtml(isFinal ? clean : text)}</div>
        `;

        this.container.appendChild(msgDiv);
        if (!isFinal) {
            this.activeAiMsg = msgDiv;
        } else {
            this.activeAiMsg = null;
        }
        this.scrollToBottom();
    }

    public finalizeAiStream(): void {
        if (this.activeAiMsg) {
            this.activeAiMsg.classList.remove('streaming');
            this.activeAiMsg.classList.add('finalized');
            this.activeAiMsg = null;
        }
    }

    // ── Centered Inline Tool Execution Line ──────────────────────────────
    public appendToolLine(
        toolName: string,
        phase = 'running',
        args = '',
        elapsed = '',
        _result = ''
    ): void {
        if (!this.container || !toolName) return;

        const isDone = phase === 'finished' || phase === 'completed';
        const isFailed = phase === 'failed' || phase === 'error';
        const statusClass = isDone ? 'completed' : isFailed ? 'failed' : 'running';

        let cleanArgs = args ? String(args).trim() : '';
        if (cleanArgs.length > 70) {
            cleanArgs = cleanArgs.substring(0, 67) + '...';
        }

        // Check if an existing line for this tool can be updated in-place
        let existingLine: HTMLElement | null | undefined = this.toolCalls.get(toolName);
        if (existingLine && !existingLine.isConnected) {
            existingLine = null;
            this.toolCalls.delete(toolName);
        }

        if (existingLine) {
            if (!isDone && !isFailed) {
                // If already running, update arguments if newer details arrived, avoid duplicate DOM elements
                if (cleanArgs) {
                    const argsSpan = existingLine.querySelector('.tool-args');
                    if (argsSpan) {
                        argsSpan.textContent = cleanArgs;
                        argsSpan.setAttribute('title', args);
                    }
                }
                return;
            }

            // Update in-place to completed or failed state
            const pill = existingLine.querySelector('.chat-tool-pill');
            if (pill) {
                pill.className = `chat-tool-pill ${statusClass}`;
                pill.innerHTML = `
                    <span class="tool-icon">${isDone ? '⚡' : '⚠️'}</span>
                    <span class="tool-badge">TOOL</span>
                    <span class="tool-name">${escapeHtml(toolName)}</span>
                    ${elapsed ? `<span class="tool-elapsed">${escapeHtml(elapsed)}</span>` : ''}
                    <span class="tool-status-tag ${statusClass}">${isDone ? '✓ COMPLETED' : 'FAILED'}</span>
                `;
                this.toolCalls.delete(toolName);
                this.scrollToBottom();
                return;
            }
        }

        // Standalone completed pill if it completed immediately
        if (isDone || isFailed) {
            const lineDiv = document.createElement('div');
            lineDiv.className = 'chat-tool-line';
            lineDiv.innerHTML = `
                <div class="chat-tool-pill ${statusClass}">
                    <span class="tool-icon">${isDone ? '⚡' : '⚠️'}</span>
                    <span class="tool-badge">TOOL</span>
                    <span class="tool-name">${escapeHtml(toolName)}</span>
                    ${elapsed ? `<span class="tool-elapsed">${escapeHtml(elapsed)}</span>` : ''}
                    <span class="tool-status-tag ${statusClass}">${isDone ? '✓ COMPLETED' : 'FAILED'}</span>
                </div>
            `;
            this.container.appendChild(lineDiv);
            this.scrollToBottom();
            return;
        }

        // Create new running pill
        const lineDiv = document.createElement('div');
        lineDiv.className = 'chat-tool-line';
        lineDiv.innerHTML = `
            <div class="chat-tool-pill running">
                <span class="tool-icon">⚙️</span>
                <span class="tool-badge">TOOL</span>
                <span class="tool-name">${escapeHtml(toolName)}</span>
                ${cleanArgs ? `<span class="tool-args" title="${escapeHtml(args)}">${escapeHtml(cleanArgs)}</span>` : ''}
                <span class="tool-status-tag running"><span class="tool-spinner"></span> EXECUTING</span>
            </div>
        `;

        this.container.appendChild(lineDiv);
        this.toolCalls.set(toolName, lineDiv);
        this.scrollToBottom();

        // 5-second safety watchdog so pills never stick in executing state
        setTimeout(() => {
            const el = this.toolCalls.get(toolName);
            if (el && el.isConnected) {
                const pill = el.querySelector('.chat-tool-pill');
                if (pill && pill.classList.contains('running')) {
                    pill.className = 'chat-tool-pill completed';
                    pill.innerHTML = `
                        <span class="tool-icon">⚡</span>
                        <span class="tool-badge">TOOL</span>
                        <span class="tool-name">${escapeHtml(toolName)}</span>
                        <span class="tool-status-tag completed">✓ COMPLETED</span>
                    `;
                }
            }
            this.toolCalls.delete(toolName);
        }, 5000);
    }

    // ── Doubt Clarifier Question Field ────────────────────────────────────
    public showDoubtQuestionCard(data: DoubtClarifyData): void {
        if (!this.container || !data) return;

        const doubtId = data.id || `doubt_${Date.now()}`;
        const question = data.question || 'Which target item should be selected?';
        const origTarget = data.original_target || '';
        const suggTarget = data.suggested_target || '';
        const entityType = (data.entity_type || 'TARGET').toUpperCase();
        const candidates = Array.isArray(data.candidates) ? data.candidates : [];

        // Prevent duplicate cards for same doubt
        if (document.getElementById(`doubt-card-${doubtId}`)) {
            return;
        }

        const card = document.createElement('div');
        card.className = 'chat-doubt-card';
        card.id = `doubt-card-${doubtId}`;

        // Build candidate quick-choice chips
        let candidateChipsHtml = '';
        if (candidates.length > 0) {
            const chips = candidates
                .map(([cand, score]) => {
                    const cleanName = String(cand).split(/[/\\]/).pop() || String(cand);
                    const pct = score ? `${Math.round(score * 100)}%` : '';
                    return `
                        <button type="button" class="doubt-chip" data-choice="${escapeHtml(cand)}">
                            <span>📂 ${escapeHtml(cleanName)}</span>
                            ${pct ? `<span class="score">${pct}</span>` : ''}
                        </button>
                    `;
                })
                .join('');

            candidateChipsHtml = `
                <div class="doubt-candidates-wrap">
                    <span class="doubt-candidates-label">Available Suggestions:</span>
                    <div class="doubt-candidates-row">${chips}</div>
                </div>
            `;
        }

        card.innerHTML = `
            <div class="doubt-header">
                <div class="doubt-icon-badge">
                    <span class="doubt-pulse"></span>
                    ❓
                </div>
                <div class="doubt-meta">
                    <div class="doubt-title">
                        AI IS QUESTIONING <span class="doubt-badge-pill">DISAMBIGUATION</span>
                    </div>
                    <div class="doubt-subtitle">Clarification Needed // ${escapeHtml(entityType)}</div>
                </div>
            </div>

            <div class="doubt-question-box">
                "${escapeHtml(question)}"
            </div>

            ${candidateChipsHtml}

            <div class="doubt-input-row">
                <input 
                    type="text" 
                    class="doubt-input" 
                    placeholder="Type clarification..." 
                    value="${escapeHtml(suggTarget)}"
                />
                <button type="button" class="doubt-submit-btn">
                    <span>Clarify</span>
                    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.5">
                        <polyline points="9 18 15 12 9 6"></polyline>
                    </svg>
                </button>
            </div>
        `;

        const inputEl = card.querySelector<HTMLInputElement>('.doubt-input');
        const submitBtn = card.querySelector<HTMLButtonElement>('.doubt-submit-btn');

        const submitAnswer = (choice?: string): void => {
            const finalAnswer = (choice || (inputEl ? inputEl.value : '')).trim();
            if (!finalAnswer) return;

            this.submitDoubtClarification(
                doubtId,
                origTarget || suggTarget,
                finalAnswer,
                entityType,
                card
            );
        };

        if (submitBtn) submitBtn.addEventListener('click', () => submitAnswer());
        if (inputEl) {
            inputEl.addEventListener('keydown', (e: KeyboardEvent) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    submitAnswer();
                }
            });
        }

        card.querySelectorAll<HTMLButtonElement>('.doubt-chip').forEach(chip => {
            chip.addEventListener('click', () => {
                const choice = chip.getAttribute('data-choice');
                if (choice && inputEl) {
                    inputEl.value = choice;
                    submitAnswer(choice);
                }
            });
        });

        this.container.appendChild(card);
        this.doubtCards.set(doubtId, card);
        this.scrollToBottom();

        // Auto-focus input
        setTimeout(() => {
            if (inputEl) {
                inputEl.focus();
                inputEl.select();
            }
        }, 100);
    }

    public async submitDoubtClarification(
        doubtId: string,
        alias: string,
        answer: string,
        entityType: string,
        cardEl: HTMLElement | null
    ): Promise<void> {
        // Append operator response to transcript
        this.appendUserMessage(`Regarding '${alias}', I confirmed: '${answer}'.`);

        // Replace card content with confirmed vaccinated badge
        if (cardEl) {
            cardEl.className = 'chat-doubt-card doubt-resolved';
            cardEl.innerHTML = `
                <div class="doubt-resolved-banner">
                    <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.5">
                        <polyline points="20 6 9 17 4 12"></polyline>
                    </svg>
                    <span>Clarified & Vaccinated: <strong>${escapeHtml(answer)}</strong> for alias '${escapeHtml(alias)}'.</span>
                </div>
            `;
        }

        // Post answer to backend to update learning.db / MistakeVault permanently
        try {
            await fetch('/api/doubt_answer', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    id: doubtId,
                    alias,
                    answer,
                    entity_type: entityType
                })
            });
        } catch (err) {
            console.warn('[ChatManager] Error submitting doubt answer to backend:', err);
        }

        // Trigger AI acknowledgment
        setTimeout(() => {
            this.appendAiMessage(
                `Understood! I've permanently vaccinated '${answer}' for '${alias}' into my learning database and proceeded with your request.`,
                false,
                true
            );
        }, 400);
    }

    // ── Action Confirmation Card ──────────────────────────────────────────
    public showConfirmationCard(id: string, title: string, description: string): void {
        if (!this.container) return;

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
                if (window.dashBridge && window.dashBridge.respondConfirm) {
                    window.dashBridge.respondConfirm(id, true);
                }
                card.remove();
            });
        }

        const rejectBtn = card.querySelector<HTMLButtonElement>('.reject');
        if (rejectBtn) {
            rejectBtn.addEventListener('click', () => {
                if (window.dashBridge && window.dashBridge.respondConfirm) {
                    window.dashBridge.respondConfirm(id, false);
                }
                card.remove();
            });
        }

        this.container.appendChild(card);
        this.scrollToBottom();
    }

    // ── Input Message Transmission ───────────────────────────────────────
    public async handleSendMessage(customText?: string): Promise<void> {
        const text = (customText || (this.input ? this.input.value : '')).trim();
        if (!text) return;

        this.appendUserMessage(text);
        if (this.input) this.input.value = '';

        // Transition orchestrator / orb state to thinking
        if (window.situationalOrchestrator) {
            window.situationalOrchestrator.setSituation('thinking');
        }

        // Transmit via bridge
        if (window.dashBridge && window.dashBridge.sendPrompt) {
            const res = await window.dashBridge.sendPrompt(text);
            if (!res || res.status !== 'ok') {
                // Fallback simulated reply if offline
                setTimeout(() => {
                    this._handleOfflineAiResponse(text);
                }, 400);
            }
        } else {
            setTimeout(() => {
                this._handleOfflineAiResponse(text);
            }, 300);
        }
    }

    private _handleOfflineAiResponse(inputText: string): void {
        const lower = inputText.toLowerCase();
        let reply = 'Transmission received and computed by neural visualizer.';

        if (lower.includes('ocean') || lower.includes('kamai')) {
            reply = 'Calibrating orbital harmonics to Ocean/Kamai matrix. Blue coherent frequency engaged.';
        } else if (lower.includes('jarvis') || lower.includes('ember')) {
            reply = 'Restoring Jarvis Ember profile. All shell, caps, and orbital arcs initialized.';
        } else if (lower.includes('minimal') || lower.includes('ice')) {
            reply = 'Streamlining visuals to Minimal Ice configuration. Subdued orbital ribbons.';
        } else if (lower.includes('think')) {
            reply = 'Neural Core entered extended inference mode. Damping rotational flux.';
        } else if (lower.includes('speak')) {
            reply = 'Audio modulator activated. Simulating voice wave pulses on core.';
        } else if (lower.includes('idle')) {
            reply = 'Orb state set to idle standby.';
        } else if (lower.includes('reset')) {
            reply = 'Default configurations, seed, and visual matrix restored.';
        } else {
            reply = `Instruction registered: "${inputText}". Orb kinematics stable. WebGL 2 neural core active.`;
        }

        if (window.situationalOrchestrator) {
            window.situationalOrchestrator.setSituation('speaking');
            setTimeout(() => {
                if (window.situationalOrchestrator) {
                    window.situationalOrchestrator.setSituation('idle');
                }
            }, 1200);
        }

        this.appendAiMessage(reply, false, true);
    }

    // ── Test Doubt Clarifier ──────────────────────────────────────────────
    public triggerTestDoubt(): void {
        this.showDoubtQuestionCard({
            id: `doubt_demo_${Date.now()}`,
            question: "Did you mean 'A.Y.U.bkp' or 'A.Y.U'?",
            original_target: 'ayu',
            suggested_target: 'A.Y.U.bkp',
            entity_type: 'DIRECTORY',
            candidates: [
                ['A.Y.U.bkp', 0.96],
                ['A.Y.U', 0.91]
            ]
        });
    }

    public scrollToBottom(): void {
        if (this.container) {
            this.container.scrollTop = this.container.scrollHeight;
        }
    }
}

// Attach to global window
const manager = new ChatManager();
if (typeof window !== 'undefined') {
    window.chatManager = manager;

    // Export helpers for script.js backwards compatibility
    window._appendLiveTranscript = (speaker: string, text: string) => {
        if (speaker === 'user') {
            manager.appendUserMessage(text);
        } else {
            manager.appendAiMessage(text, false, true);
        }
    };
    window._showToolConfirmationCard = (id: string, title: string, desc: string) => {
        manager.showConfirmationCard(id, title, desc);
    };
}

if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', () => manager.init());
    } else {
        manager.init();
    }
}

export default manager;
