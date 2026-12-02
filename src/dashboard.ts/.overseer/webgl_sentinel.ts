/**
 * A.Y.U. WebGL 2 Sentinel & Flight Recorder
 * z:\A.Y.U.bkp\src\dashboard.ts\.overseer\webgl_sentinel.ts
 *
 * Capabilities:
 * 1. Hooks HTMLCanvasElement.prototype.getContext to intercept WebGL2 initialization.
 * 2. Unmasks physical GPU vendor, driver renderer, and extension limits.
 * 3. Catches and logs webglcontextlost / webglcontextrestored with root cause rationale.
 * 4. Wraps shader compilation & program linking with precise line-number error extraction.
 * 5. Maintains ring buffer of last 50 GL commands before any crash.
 * 6. Dispatches heartbeat telemetry and crash beacons to Python Overseer backend.
 */

export interface WebGLGpuInfo {
    vendor: string;
    renderer: string;
    unmasked_vendor: string;
    unmasked_renderer: string;
    gl_version: string;
    shading_language_version: string;
    max_texture_size: number;
    max_renderbuffer_size: number;
    max_vertex_attribs: number;
    max_vertex_uniform_vectors: number;
    max_fragment_uniform_vectors: number;
    extensions: string[];
}

export interface BreadcrumbItem {
    time: string;
    timestamp: number;
    category: 'ui' | 'api' | 'bridge' | 'gl' | 'system' | 'error';
    action: string;
    target?: string;
    value?: string;
    durationMs?: number;
    status?: number;
}

export interface WebGLTelemetry {
    timestamp: number;
    context_state: 'active' | 'lost' | 'uninitialized';
    gpu: Partial<WebGLGpuInfo>;
    fps: number;
    frameCount: number;
    drawCalls: number;
    lastGlErrors: string[];
    recentOperations: string[];
    breadcrumbs?: BreadcrumbItem[];
    lastUserInteraction?: BreadcrumbItem | null;
    preset?: string;
    palette?: string;
}

export class WebGLSentinel {
    private static instance: WebGLSentinel;
    public glContext: WebGL2RenderingContext | null = null;
    public canvas: HTMLCanvasElement | null = null;
    public gpuInfo: Partial<WebGLGpuInfo> = {};
    public contextState: 'active' | 'lost' | 'uninitialized' = 'uninitialized';
    public recentOperations: string[] = [];
    public breadcrumbs: BreadcrumbItem[] = [];
    public lastErrors: string[] = [];
    public frameCount = 0;
    public drawCallCount = 0;
    public fps = 60;
    private lastFpsTime = performance.now();
    private framesThisSecond = 0;
    private maxRingSize = 50;
    private maxBreadcrumbs = 80;
    private bridgeIntercepted = false;

    public static getInstance(): WebGLSentinel {
        if (!WebGLSentinel.instance) {
            WebGLSentinel.instance = new WebGLSentinel();
        }
        return WebGLSentinel.instance;
    }

    constructor() {
        this.installContextInterceptor();
        this.installGlobalErrorHandlers();
        this.installInteractionRecorders();
        this.startHeartbeat();
    }

    public recordBreadcrumb(item: Omit<BreadcrumbItem, 'time' | 'timestamp'>): void {
        const now = Date.now();
        const timeStr = new Date(now).toISOString().substring(11, 23);
        const record: BreadcrumbItem = {
            ...item,
            time: timeStr,
            timestamp: now
        };
        this.breadcrumbs.push(record);
        if (this.breadcrumbs.length > this.maxBreadcrumbs) {
            this.breadcrumbs.shift();
        }
    }

    public getLastUserInteraction(): BreadcrumbItem | null {
        for (let i = this.breadcrumbs.length - 1; i >= 0; i--) {
            const b = this.breadcrumbs[i];
            if (b.category === 'ui' || b.category === 'api') {
                return b;
            }
        }
        return null;
    }

    private logOp(op: string): void {
        const time = `[${new Date().toISOString().substring(11, 23)}]`;
        this.recentOperations.push(`${time} ${op}`);
        if (this.recentOperations.length > this.maxRingSize) {
            this.recentOperations.shift();
        }
        this.recordBreadcrumb({
            category: 'gl',
            action: op.length > 50 ? op.substring(0, 47) + '...' : op
        });
    }

    /**
     * Intercepts HTMLCanvasElement getContext calls to bind to WebGL2 context
     */
    private installContextInterceptor(): void {
        if (typeof window === 'undefined' || typeof HTMLCanvasElement === 'undefined') return;

        const origGetContext = HTMLCanvasElement.prototype.getContext;
        const self = this;

        HTMLCanvasElement.prototype.getContext = function (
            this: HTMLCanvasElement,
            contextId: string,
            ...args: any[]
        ): any {
            const ctx = origGetContext.apply(this, [contextId, ...args] as any);

            if ((contextId === 'webgl2' || contextId === 'webgl') && ctx) {
                self.canvas = this;
                self.glContext = ctx as WebGL2RenderingContext;
                self.contextState = 'active';
                self.logOp(`Context created: ${contextId}`);
                self.inspectGpu(self.glContext);
                self.wrapGlContext(self.glContext);
                self.bindCanvasEvents(this);
            }

            return ctx;
        };

        console.info('[WebGLSentinel] HTMLCanvasElement.prototype.getContext intercepted.');
    }

    private inspectGpu(gl: WebGLRenderingContext | WebGL2RenderingContext): void {
        try {
            const debugExt = gl.getExtension('WEBGL_debug_renderer_info');
            const unmaskedVendor = debugExt
                ? gl.getParameter(debugExt.UNMASKED_VENDOR_WEBGL)
                : gl.getParameter(gl.VENDOR);
            const unmaskedRenderer = debugExt
                ? gl.getParameter(debugExt.UNMASKED_RENDERER_WEBGL)
                : gl.getParameter(gl.RENDERER);

            this.gpuInfo = {
                vendor: gl.getParameter(gl.VENDOR) || 'Unknown',
                renderer: gl.getParameter(gl.RENDERER) || 'Unknown',
                unmasked_vendor: unmaskedVendor || 'Unknown',
                unmasked_renderer: unmaskedRenderer || 'Unknown',
                gl_version: gl.getParameter(gl.VERSION) || 'Unknown',
                shading_language_version: gl.getParameter(gl.SHADING_LANGUAGE_VERSION) || 'Unknown',
                max_texture_size: gl.getParameter(gl.MAX_TEXTURE_SIZE) || 0,
                max_renderbuffer_size: gl.getParameter(gl.MAX_RENDERBUFFER_SIZE) || 0,
                max_vertex_attribs: gl.getParameter(gl.MAX_VERTEX_ATTRIBS) || 0,
                max_vertex_uniform_vectors: gl.getParameter(gl.MAX_VERTEX_UNIFORM_VECTORS) || 0,
                max_fragment_uniform_vectors: gl.getParameter(gl.MAX_FRAGMENT_UNIFORM_VECTORS) || 0,
                extensions: gl.getSupportedExtensions() || []
            };

            console.info('[WebGLSentinel] Physical GPU Detected:', {
                vendor: this.gpuInfo.unmasked_vendor,
                renderer: this.gpuInfo.unmasked_renderer,
                version: this.gpuInfo.gl_version
            });
        } catch (e) {
            console.warn('[WebGLSentinel] GPU parameter inspection notice:', e);
        }
    }

    private wrapGlContext(gl: WebGL2RenderingContext): void {
        const self = this;

        // Wrap shader compilation
        const origCompileShader = gl.compileShader;
        gl.compileShader = function (shader: WebGLShader): void {
            origCompileShader.apply(this, [shader]);
            const success = gl.getShaderParameter(shader, gl.COMPILE_STATUS);
            if (!success) {
                const infoLog = gl.getShaderInfoLog(shader) || '';
                const err = `Shader Compilation Failed:\n${infoLog}`;
                self.lastErrors.push(err);
                self.logOp(err);
                console.error('[WebGLSentinel FATAL]', err);
                self.reportError('SHADER_COMPILE_ERROR', { infoLog });
            }
        };

        // Wrap program linking
        const origLinkProgram = gl.linkProgram;
        gl.linkProgram = function (program: WebGLProgram): void {
            origLinkProgram.apply(this, [program]);
            const success = gl.getProgramParameter(program, gl.LINK_STATUS);
            if (!success) {
                const infoLog = gl.getProgramInfoLog(program) || '';
                const err = `Program Linking Failed:\n${infoLog}`;
                self.lastErrors.push(err);
                self.logOp(err);
                console.error('[WebGLSentinel FATAL]', err);
                self.reportError('PROGRAM_LINK_ERROR', { infoLog });
            }
        };

        // Wrap draw calls to count and log
        const origDrawArrays = gl.drawArrays;
        gl.drawArrays = function (mode: GLenum, first: GLint, count: GLsizei): void {
            self.drawCallCount++;
            origDrawArrays.apply(this, [mode, first, count]);
        };

        const origDrawArraysInstanced = (gl as any).drawArraysInstanced;
        if (typeof origDrawArraysInstanced === 'function') {
            (gl as any).drawArraysInstanced = function (
                mode: GLenum,
                first: GLint,
                count: GLsizei,
                instanceCount: GLsizei
            ): void {
                self.drawCallCount++;
                origDrawArraysInstanced.apply(this, [mode, first, count, instanceCount]);
            };
        }

        const origDrawElements = gl.drawElements;
        gl.drawElements = function (
            mode: GLenum,
            count: GLsizei,
            type: GLenum,
            offset: GLintptr
        ): void {
            self.drawCallCount++;
            origDrawElements.apply(this, [mode, count, type, offset]);
        };
    }

    private bindCanvasEvents(canvas: HTMLCanvasElement): void {
        canvas.addEventListener('webglcontextlost', (e: Event) => {
            e.preventDefault();
            this.contextState = 'lost';
            const reason = 'webglcontextlost event triggered on HTMLCanvasElement.';
            this.logOp(`[FATAL] Context Lost: ${reason}`);
            console.error('[WebGLSentinel CRITICAL]', reason);

            this.showVisualCrashBanner('WebGL 2 Context Lost (GPU Device Reset / TDR)');
            this.reportCrash('WEBGL_CONTEXT_LOST', {
                reason,
                recentOperations: this.recentOperations
            });
        });

        canvas.addEventListener('webglcontextrestored', () => {
            this.contextState = 'active';
            this.logOp('Context Restored successfully.');
            console.info('[WebGLSentinel] Context Restored.');
            this.removeVisualCrashBanner();
        });
    }

    private installGlobalErrorHandlers(): void {
        if (typeof window === 'undefined') return;

        window.addEventListener('error', (event: ErrorEvent) => {
            const msg = `Uncaught Exception: ${event.message} at ${event.filename}:${event.lineno}:${event.colno}`;
            this.logOp(msg);
            this.reportCrash('UNCAUGHT_JS_EXCEPTION', {
                message: event.message,
                filename: event.filename,
                lineno: event.lineno,
                colno: event.colno,
                stack: event.error?.stack || ''
            });
        });

        window.addEventListener('unhandledrejection', (event: PromiseRejectionEvent) => {
            const reason = String(event.reason);
            this.logOp(`Unhandled Promise Rejection: ${reason}`);
            this.reportCrash('UNHANDLED_PROMISE_REJECTION', { reason });
        });
    }

    private startHeartbeat(): void {
        if (typeof window === 'undefined') return;

        // FPS counter tick
        const tickFps = () => {
            this.frameCount++;
            this.framesThisSecond++;
            const now = performance.now();
            if (now - this.lastFpsTime >= 1000) {
                this.fps = this.framesThisSecond;
                this.framesThisSecond = 0;
                this.lastFpsTime = now;
            }
            requestAnimationFrame(tickFps);
        };
        requestAnimationFrame(tickFps);

        // Telemetry beacon every 2.5 seconds
        setInterval(() => {
            if (this.glContext) {
                this.sendTelemetry();
                this.drawCallCount = 0;
            }
        }, 2500);
    }

    private installInteractionRecorders(): void {
        if (typeof window === 'undefined' || typeof document === 'undefined') return;

        // 1. User Clicks (Buttons, Selects, Links, Chips, Tabs)
        document.addEventListener('click', (e: MouseEvent) => {
            try {
                const target = e.target as HTMLElement | null;
                if (!target) return;

                const clickable = target.closest('button, select, a, input, [role="button"], .chat-chip, .doubt-chip, .mode-tab, .dropdown-item') as HTMLElement | null;
                const el = clickable || target;
                const tag = el.tagName.toLowerCase();
                const id = el.id ? `#${el.id}` : '';
                const cls = el.className && typeof el.className === 'string'
                    ? '.' + el.className.split(/\s+/).filter(Boolean).slice(0, 2).join('.')
                    : '';
                const label = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || (el as HTMLInputElement).value || '').trim();
                const cleanLabel = label.length > 40 ? label.substring(0, 37) + '...' : label;

                this.recordBreadcrumb({
                    category: 'ui',
                    action: 'click',
                    target: `${tag}${id}${cls}`,
                    value: cleanLabel || undefined
                });
            } catch (_) {}
        }, true);

        // 2. User Input / Dropdown Changes (#sel-mic, #sel-spk, etc.)
        document.addEventListener('change', (e: Event) => {
            try {
                const target = e.target as HTMLInputElement | HTMLSelectElement | null;
                if (!target) return;

                const tag = target.tagName.toLowerCase();
                const id = target.id ? `#${target.id}` : '';
                let val = target.value;
                if (target instanceof HTMLSelectElement && target.selectedOptions.length > 0) {
                    val = target.selectedOptions[0].text;
                }
                const cleanVal = String(val).length > 50 ? String(val).substring(0, 47) + '...' : String(val);

                this.recordBreadcrumb({
                    category: 'ui',
                    action: 'change',
                    target: `${tag}${id}`,
                    value: cleanVal
                });
            } catch (_) {}
        }, true);

        // 3. Key Presses (Enter, Escape, Shortcuts)
        window.addEventListener('keydown', (e: KeyboardEvent) => {
            try {
                if (['Enter', 'Escape', 'Tab', 'Space'].includes(e.key) || e.ctrlKey || e.altKey) {
                    const combo = `${e.ctrlKey ? 'Ctrl+' : ''}${e.altKey ? 'Alt+' : ''}${e.key}`;
                    const targetEl = (e.target as HTMLElement | null)?.id ? `#${(e.target as HTMLElement).id}` : (e.target as HTMLElement | null)?.tagName.toLowerCase();
                    this.recordBreadcrumb({
                        category: 'ui',
                        action: 'keydown',
                        target: targetEl || 'window',
                        value: combo
                    });
                }
            } catch (_) {}
        }, true);

        // 4. Hook window.fetch for Outgoing API Requests & Responses
        if (typeof window.fetch === 'function') {
            const origFetch = window.fetch.bind(window);
            const self = this;

            window.fetch = async function (input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
                const url = typeof input === 'string' ? input : (input instanceof Request ? input.url : String(input));
                const method = (init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();

                // Suppress noisy internal sentinel telemetry logging
                const isTelemetry = url.includes('/api/overseer/telemetry');
                const startTime = performance.now();

                if (!isTelemetry) {
                    self.recordBreadcrumb({
                        category: 'api',
                        action: `fetch_start ${method}`,
                        target: url.length > 60 ? url.substring(0, 57) + '...' : url
                    });
                }

                try {
                    const response = await origFetch(input, init);
                    const duration = Math.round(performance.now() - startTime);

                    if (!isTelemetry) {
                        self.recordBreadcrumb({
                            category: response.ok ? 'api' : 'error',
                            action: `fetch_${response.ok ? 'success' : 'failed'} ${method}`,
                            target: url.length > 60 ? url.substring(0, 57) + '...' : url,
                            status: response.status,
                            durationMs: duration
                        });
                    }
                    return response;
                } catch (err: any) {
                    const duration = Math.round(performance.now() - startTime);
                    if (!isTelemetry) {
                        self.recordBreadcrumb({
                            category: 'error',
                            action: `fetch_exception ${method}`,
                            target: url.length > 60 ? url.substring(0, 57) + '...' : url,
                            value: err?.message || String(err),
                            durationMs: duration
                        });
                    }
                    throw err;
                }
            };
        }

        // 5. Hook window.dashBridge if already available or once defined
        this.hookDashBridge();
        setInterval(() => this.hookDashBridge(), 1000);
    }

    private hookDashBridge(): void {
        if (this.bridgeIntercepted || typeof window === 'undefined' || !(window as any).dashBridge) return;
        const bridge = (window as any).dashBridge;
        if (typeof bridge.emit !== 'function') return;

        const origEmit = bridge.emit.bind(bridge);
        const self = this;
        bridge.emit = function (event: string, data?: any): void {
            try {
                if (event !== 'level' && event !== 'viseme') {
                    let summary = '';
                    if (data && typeof data === 'object') {
                        summary = Object.keys(data).slice(0, 3).join(', ');
                    } else if (data) {
                        summary = String(data).substring(0, 30);
                    }
                    self.recordBreadcrumb({
                        category: 'bridge',
                        action: `bridge_emit`,
                        target: event,
                        value: summary || undefined
                    });
                }
            } catch (_) {}
            return origEmit(event, data);
        };
        this.bridgeIntercepted = true;
    }

    public getTelemetryPayload(): WebGLTelemetry {
        return {
            timestamp: Date.now(),
            context_state: this.contextState,
            gpu: this.gpuInfo,
            fps: this.fps,
            frameCount: this.frameCount,
            drawCalls: this.drawCallCount,
            lastGlErrors: [...this.lastErrors],
            recentOperations: [...this.recentOperations],
            breadcrumbs: [...this.breadcrumbs],
            lastUserInteraction: this.getLastUserInteraction(),
            preset: (window as any).orbState?.preset || 'unknown',
            palette: (window as any).orbState?.palette || 'unknown'
        };
    }

    private async sendTelemetry(): Promise<void> {
        try {
            const payload = this.getTelemetryPayload();
            await fetch('/api/overseer/telemetry', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
        } catch (_) {}
    }

    public reportError(type: string, data: Record<string, any>): void {
        try {
            fetch('/api/overseer/error', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    type,
                    data,
                    telemetry: this.getTelemetryPayload()
                })
            }).catch(() => {});
        } catch (_) {}
    }

    public reportCrash(type: string, data: Record<string, any>): void {
        const payload = JSON.stringify({
            type,
            data,
            telemetry: this.getTelemetryPayload()
        });

        if (navigator.sendBeacon) {
            navigator.sendBeacon('/api/overseer/crash', payload);
        } else {
            fetch('/api/overseer/crash', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: payload
            }).catch(() => {});
        }
    }

    private showVisualCrashBanner(message: string): void {
        if (typeof document === 'undefined') return;
        let banner = document.getElementById('overseer-crash-banner');
        if (!banner) {
            banner = document.createElement('div');
            banner.id = 'overseer-crash-banner';
            banner.style.cssText = `
                position: fixed;
                top: 20px;
                left: 50%;
                transform: translateX(-50%);
                z-index: 999999;
                background: rgba(220, 20, 60, 0.95);
                color: #ffffff;
                padding: 12px 24px;
                border-radius: 8px;
                font-family: monospace;
                font-size: 13px;
                box-shadow: 0 4px 20px rgba(0,0,0,0.5);
                border: 1px solid rgba(255,255,255,0.3);
                display: flex;
                align-items: center;
                gap: 12px;
            `;
            document.body.appendChild(banner);
        }
        banner.innerHTML = `<span>⚠️ [OVERSEER]</span> <strong>${message}</strong>`;
    }

    private removeVisualCrashBanner(): void {
        if (typeof document === 'undefined') return;
        const banner = document.getElementById('overseer-crash-banner');
        if (banner) banner.remove();
    }
}

// Auto-instantiate singleton sentinel on import
export const sentinel = WebGLSentinel.getInstance();
if (typeof window !== 'undefined') {
    (window as any).webglSentinel = sentinel;
}

export default sentinel;

