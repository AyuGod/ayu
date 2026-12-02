/**
 * src/dashboard.ts/chat/index.ts
 * ═══════════════════════════════════════════════════════════════════════════════
 * Chat Subsystem Module Exports for A.Y.U. Neural Dashboard.
 * ═══════════════════════════════════════════════════════════════════════════════
 */

export { ChatManager, default as chatManager, escapeHtml, formatTime } from './chat';
export type { ToolEventData, DoubtClarifyData, TranscriptData, ConfirmationData } from './chat';
export { DashboardChatManager } from './chat_manager';
export type { TranscriptItem, ToolEventPayload, DoubtClarifyPayload, EmitSink } from './chat_manager';
