/**
 * src/dashboard.ts/chat/chat_manager.ts
 * ═══════════════════════════════════════════════════════════════════════════════
 * A.Y.U. Neural Chat Panel Backend Coordinator (TypeScript).
 * Coordinates speech & text transcription, centered tool invocation tracking,
 * and integration with the DoubtClarifier experiential learning engine.
 * ═══════════════════════════════════════════════════════════════════════════════
 */

export interface TranscriptItem {
    type: 'message';
    speaker: string;
    text: string;
    timestamp: number;
    final: boolean;
}

export interface ToolEventPayload {
    type: 'tool_event';
    tool: string;
    phase: string;
    args: string;
    elapsed: string;
    result: string;
    timestamp: number;
    [key: string]: any;
}

export interface DoubtClarifyPayload {
    id: string;
    question: string;
    original_target: string;
    suggested_target: string;
    candidates: Array<[string, number]>;
    entity_type: string;
    timestamp: number;
}

export type EmitSink = (event: string, data: Record<string, any>) => void;

export class DashboardChatManager {
    private _sink: EmitSink;
    private _history: Array<Record<string, any>>;

    constructor(emitSink?: EmitSink) {
        this._sink = emitSink || (() => {});
        this._history = [];
    }

    public setSink(sink: EmitSink): void {
        this._sink = sink;
    }

    // Python-compatible alias
    public set_sink(sink: EmitSink): void {
        this.setSink(sink);
    }

    /**
     * Records a user or AI transcript utterance.
     */
    public recordMessage(speaker: string, text: string, isFinal = true): TranscriptItem {
        const item: TranscriptItem = {
            type: 'message',
            speaker: speaker.toLowerCase(),
            text,
            timestamp: Date.now() / 1000,
            final: isFinal
        };
        this._history.push(item);
        this._sink('transcript', item);
        return item;
    }

    // Python-compatible alias
    public record_message(speaker: string, text: string, isFinal = true): TranscriptItem {
        return this.recordMessage(speaker, text, isFinal);
    }

    /**
     * Emits a centered inline tool execution event.
     */
    public recordToolCall(
        name: string,
        phase = 'running',
        args = '',
        elapsed = '',
        result = ''
    ): ToolEventPayload {
        const payload: ToolEventPayload = {
            type: 'tool_event',
            tool: name,
            phase,
            args,
            elapsed,
            result,
            timestamp: Date.now() / 1000
        };
        this._sink('tool_event', payload);
        return payload;
    }

    // Python-compatible alias
    public record_tool_call(
        name: string,
        phase = 'running',
        args = '',
        elapsed = '',
        result = ''
    ): ToolEventPayload {
        return this.recordToolCall(name, phase, args, elapsed, result);
    }

    /**
     * Emits an AI questioning doubt event for the chat panel.
     */
    public triggerDoubtClarification(
        question: string,
        originalTarget = '',
        suggestedTarget = '',
        candidates: Array<[string, number]> = [],
        entityType = 'DIRECTORY',
        doubtId?: string
    ): DoubtClarifyPayload {
        const dId = doubtId || `doubt_${Date.now()}`;
        const payload: DoubtClarifyPayload = {
            id: dId,
            question,
            original_target: originalTarget,
            suggested_target: suggestedTarget,
            candidates,
            entity_type: entityType,
            timestamp: Date.now() / 1000
        };
        this._sink('doubt_clarify', payload);
        return payload;
    }

    // Python-compatible alias
    public trigger_doubt_clarification(
        question: string,
        originalTarget = '',
        suggestedTarget = '',
        candidates: Array<[string, number]> = [],
        entityType = 'DIRECTORY',
        doubtId?: string
    ): DoubtClarifyPayload {
        return this.triggerDoubtClarification(
            question,
            originalTarget,
            suggestedTarget,
            candidates,
            entityType,
            doubtId
        );
    }

    /**
     * Vaccinates user's clarification answer into learning engine permanently.
     */
    public async resolveDoubt(
        rawAlias: string,
        confirmedTarget: string,
        entityType = 'DIRECTORY'
    ): Promise<string> {
        try {
            if (typeof fetch !== 'undefined') {
                await fetch('/api/doubt_answer', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        alias: rawAlias,
                        answer: confirmedTarget,
                        entity_type: entityType
                    })
                });
            }
            return confirmedTarget;
        } catch (e) {
            console.warn('[DashboardChatManager] Could not record resolved doubt:', e);
            return confirmedTarget;
        }
    }

    // Python-compatible alias
    public resolve_doubt(
        rawAlias: string,
        confirmedTarget: string,
        entityType = 'DIRECTORY'
    ): Promise<string> {
        return this.resolveDoubt(rawAlias, confirmedTarget, entityType);
    }

    public getHistory(): Array<Record<string, any>> {
        return [...this._history];
    }
}

export default DashboardChatManager;
