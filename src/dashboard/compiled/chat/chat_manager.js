/**
 * src/dashboard.ts/chat/chat_manager.ts
 * ═══════════════════════════════════════════════════════════════════════════════
 * A.Y.U. Neural Chat Panel Backend Coordinator (TypeScript).
 * Coordinates speech & text transcription, centered tool invocation tracking,
 * and integration with the DoubtClarifier experiential learning engine.
 * ═══════════════════════════════════════════════════════════════════════════════
 */
export class DashboardChatManager {
    _sink;
    _history;
    constructor(emitSink) {
        this._sink = emitSink || (() => { });
        this._history = [];
    }
    setSink(sink) {
        this._sink = sink;
    }
    // Python-compatible alias
    set_sink(sink) {
        this.setSink(sink);
    }
    /**
     * Records a user or AI transcript utterance.
     */
    recordMessage(speaker, text, isFinal = true) {
        const item = {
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
    record_message(speaker, text, isFinal = true) {
        return this.recordMessage(speaker, text, isFinal);
    }
    /**
     * Emits a centered inline tool execution event.
     */
    recordToolCall(name, phase = 'running', args = '', elapsed = '', result = '') {
        const payload = {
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
    record_tool_call(name, phase = 'running', args = '', elapsed = '', result = '') {
        return this.recordToolCall(name, phase, args, elapsed, result);
    }
    /**
     * Emits an AI questioning doubt event for the chat panel.
     */
    triggerDoubtClarification(question, originalTarget = '', suggestedTarget = '', candidates = [], entityType = 'DIRECTORY', doubtId) {
        const dId = doubtId || `doubt_${Date.now()}`;
        const payload = {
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
    trigger_doubt_clarification(question, originalTarget = '', suggestedTarget = '', candidates = [], entityType = 'DIRECTORY', doubtId) {
        return this.triggerDoubtClarification(question, originalTarget, suggestedTarget, candidates, entityType, doubtId);
    }
    /**
     * Vaccinates user's clarification answer into learning engine permanently.
     */
    async resolveDoubt(rawAlias, confirmedTarget, entityType = 'DIRECTORY') {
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
        }
        catch (e) {
            console.warn('[DashboardChatManager] Could not record resolved doubt:', e);
            return confirmedTarget;
        }
    }
    // Python-compatible alias
    resolve_doubt(rawAlias, confirmedTarget, entityType = 'DIRECTORY') {
        return this.resolveDoubt(rawAlias, confirmedTarget, entityType);
    }
    getHistory() {
        return [...this._history];
    }
}
export default DashboardChatManager;
//# sourceMappingURL=chat_manager.js.map