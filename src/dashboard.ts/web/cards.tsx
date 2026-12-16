import React from 'react';

export type OrbitalCardKind = 'log' | 'image' | 'telemetry' | 'dev_agent';

export interface OrbitalCard {
  id: string;
  kind: OrbitalCardKind;
  title: string;
  subtitle?: string;
  source?: string;
  pinned?: boolean;
  content: {
    lines?: string[];
    url?: string;
    caption?: string;
    metadata?: Record<string, string>;
    format?: 'json' | 'markdown' | 'kv';
    body?: string | Record<string, unknown>;
  };
  updatedAt?: number;
}

export interface MiniWindowState {
  cardId: string;
  x: number;
  y: number;
  w: number;
  h: number;
  z: number;
  animPhase: 'flying-out' | 'open' | 'flying-back';
  handoffOpacity: number;
  logFilter: string;
  imageZoom: boolean;
}

export interface CardThemeColors {
  uiAccent: string;
  holoAccent: string;
}

interface OrbitalCardWindowsProps {
  miniWindows: MiniWindowState[];
  orbitalCards: OrbitalCard[];
  theme: CardThemeColors;
  onBringToFront: (cardId: string) => void;
  onMove: (cardId: string, x: number, y: number) => void;
  onDismiss: (cardId: string) => void;
  onSetLogFilter: (cardId: string, level: string) => void;
  onToggleImageZoom: (cardId: string) => void;
}

export const OrbitalCardWindows: React.FC<OrbitalCardWindowsProps> = ({
  miniWindows,
  orbitalCards,
  theme,
  onBringToFront,
  onMove,
  onDismiss,
  onSetLogFilter,
  onToggleImageZoom,
}) => {
  return (
    <>
      {miniWindows.map((win) => {
        const card = orbitalCards.find((c) => c.id === win.cardId);
        if (!card) return null;

        const opacity = win.animPhase === 'open' ? 1 : win.handoffOpacity;
        const interactive = opacity > 0.45 && win.animPhase !== 'flying-back';

        const startDrag = (ev: React.PointerEvent<HTMLDivElement>) => {
          if ((ev.target as HTMLElement).closest('button')) return;
          ev.stopPropagation();
          const startX = ev.clientX;
          const startY = ev.clientY;
          const origX = win.x;
          const origY = win.y;
          onBringToFront(win.cardId);

          const onPointerMove = (me: PointerEvent) => {
            const nx = Math.max(8, Math.min(window.innerWidth - win.w - 8, origX + (me.clientX - startX)));
            const ny = Math.max(8, Math.min(window.innerHeight - 60, origY + (me.clientY - startY)));
            onMove(win.cardId, nx, ny);
          };
          const onPointerUp = () => {
            window.removeEventListener('pointermove', onPointerMove);
            window.removeEventListener('pointerup', onPointerUp);
          };
          window.addEventListener('pointermove', onPointerMove);
          window.addEventListener('pointerup', onPointerUp);
        };

        const lines = card.content.lines || [];
        const filteredLines =
          win.logFilter === 'ALL'
            ? lines
            : lines.filter((l) => l.toUpperCase().includes(win.logFilter));

        return (
          <div
            key={win.cardId}
            onPointerDown={() => onBringToFront(win.cardId)}
            className="ayu-mini-win"
            style={
              {
                width: win.w,
                height: win.h,
                zIndex: win.z,
                transform: `translate3d(${win.x}px, ${win.y}px, 0)`,
                opacity,
                pointerEvents: interactive ? 'auto' : 'none',
                borderColor: `${theme.uiAccent}99`,
                boxShadow: `0 22px 64px rgba(0,0,0,0.85), inset 0 0 28px ${theme.uiAccent}26, 0 0 36px ${theme.uiAccent}38`,
                '--card-accent': theme.uiAccent,
                '--card-holo': theme.holoAccent,
              } as React.CSSProperties
            }
          >
            {/* Louver Machined Corner Slit Accents */}
            <span className="ayu-louver-slit top-left" />
            <span className="ayu-louver-slit top-right" />
            <span className="ayu-louver-slit bottom-left" />
            <span className="ayu-louver-slit bottom-right" />

            <div className="ayu-mini-win-header" onPointerDown={startDrag}>
              <div className="ayu-mini-win-title-wrap">
                <span
                  className="ayu-mini-win-badge"
                  style={{ backgroundColor: theme.uiAccent }}
                >
                  {card.kind.toUpperCase()}
                </span>
                <span className="ayu-mini-win-title">{card.title}</span>
                {card.subtitle && <span className="ayu-mini-win-sub">{card.subtitle}</span>}
              </div>
              <div className="ayu-mini-win-actions">
                <button
                  type="button"
                  title="Return to Orbit"
                  onClick={() => onDismiss(win.cardId)}
                  className="ayu-mini-win-btn"
                >
                  ↺ Orbit
                </button>
                <button
                  type="button"
                  title="Close"
                  onClick={() => onDismiss(win.cardId)}
                  className="ayu-mini-win-btn ayu-mini-win-close"
                >
                  ✕
                </button>
              </div>
            </div>

            <div className="ayu-mini-win-body">
              {card.kind === 'dev_agent' && (() => {
                const meta = card.content.metadata || {};
                const status = String(meta.status || 'RUNNING').toUpperCase();
                const statusCls = status === 'COMPLETED' ? 'completed' : status === 'FAILED' ? 'failed' : 'running';
                return (
                  <div className="ayu-dev-panel">
                    <div className="ayu-dev-meta-strip">
                      <span className={`ayu-dev-status-pill ${statusCls}`}>
                        <span className="ayu-dev-dot" />
                        {status}
                      </span>
                      {meta.turn && <span className="ayu-dev-chip">Turn {meta.turn}</span>}
                      {meta.active_tool && <span className="ayu-dev-chip tool">⚙ {meta.active_tool}</span>}
                    </div>
                    {meta.goal && <div className="ayu-dev-goal">{meta.goal}</div>}
                    <div className="ayu-mini-log-wrap">
                      <div className="ayu-mini-log-bar">
                        {['ALL', 'TOOL', 'INFO', 'ERR'].map((lvl) => (
                          <button
                            key={lvl}
                            type="button"
                            onClick={() => onSetLogFilter(win.cardId, lvl)}
                            className={`ayu-mini-filter-btn ${win.logFilter === lvl ? 'active' : ''}`}
                          >
                            {lvl}
                          </button>
                        ))}
                      </div>
                      <div className="ayu-mini-log-lines">
                        {filteredLines.length === 0 ? (
                          <div className="ayu-mini-empty">Waiting for DevAgent steps...</div>
                        ) : (
                          filteredLines.map((ln, idx) => {
                            const up = ln.toUpperCase();
                            const cls = up.includes('ERR') || up.includes('FAIL')
                              ? 'err'
                              : up.includes('WARN')
                                ? 'warn'
                                : up.includes('TOOL')
                                  ? 'tool'
                                  : '';
                            return (
                              <div key={idx} className={`ayu-mini-log-line ${cls}`}>
                                {ln}
                              </div>
                            );
                          })
                        )}
                      </div>
                    </div>
                  </div>
                );
              })()}

              {card.kind === 'log' && (
                <div className="ayu-mini-log-wrap">
                  <div className="ayu-mini-log-bar">
                    {['ALL', 'ERR', 'WARN', 'INFO', 'TOOL'].map((lvl) => (
                      <button
                        key={lvl}
                        type="button"
                        onClick={() => onSetLogFilter(win.cardId, lvl)}
                        className={`ayu-mini-filter-btn ${win.logFilter === lvl ? 'active' : ''}`}
                      >
                        {lvl}
                      </button>
                    ))}
                  </div>
                  <div className="ayu-mini-log-lines">
                    {filteredLines.length === 0 ? (
                      <div className="ayu-mini-empty">No matching log lines.</div>
                    ) : (
                      filteredLines.map((ln, idx) => {
                        const up = ln.toUpperCase();
                        const cls = up.includes('ERR')
                          ? 'err'
                          : up.includes('WARN')
                            ? 'warn'
                            : up.includes('TOOL')
                              ? 'tool'
                              : '';
                        return (
                          <div key={idx} className={`ayu-mini-log-line ${cls}`}>
                            {ln}
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>
              )}

              {card.kind === 'image' && (
                <div className="ayu-mini-img-wrap">
                  {card.content.url ? (
                    <img
                      src={card.content.url}
                      alt={card.title}
                      onClick={() => onToggleImageZoom(win.cardId)}
                      className={`ayu-mini-img ${win.imageZoom ? 'zoomed' : ''}`}
                    />
                  ) : (
                    <div className="ayu-mini-empty">No image URL available.</div>
                  )}
                  {card.content.caption && (
                    <div className="ayu-mini-img-caption">{card.content.caption}</div>
                  )}
                </div>
              )}

              {card.kind === 'telemetry' && (
                <div className="ayu-mini-telemetry">
                  {card.content.body && typeof card.content.body === 'object' ? (
                    <div className="ayu-mini-kv-grid">
                      {Object.entries(card.content.body).map(([k, v]) => (
                        <div key={k} className="ayu-mini-kv-row">
                          <span className="ayu-mini-kv-key">{k}</span>
                          <span className="ayu-mini-kv-val">{String(v)}</span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <pre className="ayu-mini-pre">{String(card.content.body || '')}</pre>
                  )}
                </div>
              )}
            </div>
          </div>
        );
      })}
    </>
  );
};

