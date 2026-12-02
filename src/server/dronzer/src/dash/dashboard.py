"""
HTML5 Cyberpunk Terminal Dashboard for DRONZER Server.
Provides interactive command dispatch, real-time WebSocket logs, target server configuration,
and per-device media file browsing.
"""

def get_dashboard_html() -> str:
    """Returns the complete HTML string for the web dashboard."""
    return r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>DRONZER | Remote Device Gateway & WebSocket Terminal</title>
    <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;800&family=Orbitron:wght@600;900&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg: #090a0f;
            --panel: #11141d;
            --border: #1f2738;
            --red: #ff334b;
            --red-glow: rgba(255, 51, 75, 0.3);
            --green: #00ff88;
            --green-glow: rgba(0, 255, 136, 0.3);
            --cyan: #00f0ff;
            --cyan-glow: rgba(0, 240, 255, 0.25);
            --yellow: #ffd000;
            --text: #d7e0ea;
            --muted: #627289;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            background-color: var(--bg);
            color: var(--text);
            font-family: 'JetBrains Mono', monospace;
            padding: 20px;
            overflow-x: hidden;
        }
        header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 2px solid var(--border);
            padding-bottom: 16px;
            margin-bottom: 20px;
        }
        .logo-wrap { display: flex; align-items: center; gap: 14px; }
        .logo {
            font-family: 'Orbitron', sans-serif;
            font-size: 26px;
            font-weight: 900;
            color: var(--red);
            text-shadow: 0 0 12px var(--red-glow);
            letter-spacing: 2px;
        }
        .badge {
            background: #171d29;
            border: 1px solid var(--border);
            color: var(--cyan);
            padding: 4px 10px;
            border-radius: 4px;
            font-size: 11px;
            text-transform: uppercase;
        }
        .status-pill {
            display: flex;
            align-items: center;
            gap: 8px;
            background: #101923;
            border: 1px solid var(--green);
            color: var(--green);
            padding: 6px 14px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: 600;
            box-shadow: 0 0 10px var(--green-glow);
        }
        .pulse-dot {
            width: 8px; height: 8px; border-radius: 50%; background: var(--green);
            box-shadow: 0 0 8px var(--green);
            animation: pulse 1.8s infinite;
        }
        @keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.3; } }

        .top-grid {
            display: grid;
            grid-template-columns: 2fr 1fr;
            gap: 20px;
            margin-bottom: 20px;
        }
        .card {
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 16px;
        }
        .card-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 12px;
            border-bottom: 1px solid var(--border);
            padding-bottom: 8px;
            font-size: 13px;
            color: var(--cyan);
            text-transform: uppercase;
            font-weight: 600;
        }
        .config-box { display: flex; gap: 10px; margin-bottom: 10px; }
        .config-box input {
            flex: 1;
            background: #090c13;
            border: 1px solid var(--border);
            color: #fff;
            padding: 10px 14px;
            font-family: inherit;
            font-size: 13px;
            border-radius: 4px;
        }
        .btn {
            background: #141b27;
            border: 1px solid var(--cyan);
            color: var(--cyan);
            padding: 10px 18px;
            font-family: inherit;
            font-size: 12px;
            font-weight: 600;
            border-radius: 4px;
            cursor: pointer;
            transition: all 0.2s;
            text-transform: uppercase;
        }
        .btn:hover {
            background: var(--cyan);
            color: #000;
            box-shadow: 0 0 15px var(--cyan-glow);
        }
        .btn-fire {
            background: linear-gradient(135deg, #ff2247, #d9002a);
            border: 1px solid #ff5975;
            color: #fff;
            font-weight: 800;
            box-shadow: 0 0 15px var(--red-glow);
            letter-spacing: 1px;
        }
        .btn-fire:hover {
            background: #ff3b5c;
            box-shadow: 0 0 25px var(--red-glow);
            color: #fff;
        }
        .btn-green {
            border-color: var(--green);
            color: var(--green);
        }
        .btn-green:hover { background: var(--green); color: #000; }

        .terminal-box {
            background: #050609;
            border: 1px solid var(--border);
            border-radius: 6px;
            height: 340px;
            overflow-y: auto;
            padding: 14px;
            font-size: 12px;
            line-height: 1.6;
        }
        .log-entry { margin-bottom: 6px; word-break: break-all; }
        .log-time { color: var(--muted); margin-right: 8px; }
        .log-tag-http { color: var(--yellow); font-weight: 600; }
        .log-tag-ws { color: var(--green); font-weight: 600; }
        .log-tag-cmd { color: var(--cyan); font-weight: 600; }
        .log-tag-err { color: var(--red); font-weight: 600; }

        .cat-title {
            color: var(--yellow);
            font-size: 13px;
            text-transform: uppercase;
            letter-spacing: 1px;
            margin: 18px 0 10px 0;
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .cmd-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
            gap: 10px;
        }
        .cmd-card {
            background: #0e121a;
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 10px 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            transition: all 0.2s;
        }
        .cmd-card:hover {
            border-color: var(--cyan);
            transform: translateY(-1px);
        }
        .cmd-name { font-weight: 700; color: #fff; font-size: 13px; }
        .cmd-desc { font-size: 11px; color: var(--muted); margin-top: 2px; }
        .btn-mini {
            background: #151c28;
            border: 1px solid var(--border);
            color: var(--text);
            padding: 5px 10px;
            font-size: 10px;
            border-radius: 4px;
            cursor: pointer;
            transition: 0.15s;
        }
        .btn-mini:hover {
            border-color: var(--green);
            color: var(--green);
            background: #0c1816;
        }
    </style>
</head>
<body>

    <header>
        <div class="logo-wrap">
            <div class="logo">⚡ DRONZER</div>
            <div class="badge">WebSocket Gateway & SQLite Persistence</div>
            <div class="badge" id="cmd-count">48 Commands Active</div>
        </div>
        <div style="display: flex; gap: 14px; align-items: center;">
            <div class="status-pill" id="ws-status">
                <span class="pulse-dot" id="ws-dot"></span>
                <span id="ws-text">WebSocket: Connecting...</span>
            </div>
            <a href="/docs" target="_blank" class="btn" style="text-decoration: none; padding: 6px 12px; font-size: 11px;">Swagger API</a>
        </div>
    </header>

    <div class="top-grid">
        <div class="card">
            <div class="card-header">
                <span>🎯 Target Destination Configuration (HTTP Output Forwarding)</span>
                <span id="http-stats" style="color: var(--muted); font-size: 11px;">Receipts: 0</span>
            </div>
            <div class="config-box">
                <input type="text" id="target-url" placeholder="http://127.0.0.1:8000/api/mock/target-server">
                <button class="btn btn-green" onclick="saveTargetUrl()">Save Destination</button>
            </div>
            <div style="display: flex; gap: 10px; margin-top: 10px;">
                <button class="btn btn-fire" style="flex: 2;" onclick="dispatchAllCommands()">
                    🚀 SEND ALL 48 COMMAND OUTPUTS VIA HTTP TO TARGET SERVER
                </button>
                <button class="btn" style="flex: 1;" onclick="clearLogs()">Clear Terminal</button>
            </div>
        </div>

        <div class="card">
            <div class="card-header">
                <span>📱 Registered Devices & Local Storage</span>
                <span id="device-count" style="color: var(--green);">0 Units Online</span>
            </div>
            <div id="device-list" style="font-size: 12px; color: var(--muted); height: 75px; overflow-y: auto;">
                Listening on WebSocket: /ws/device/{device_id}...
            </div>
            <div style="margin-top: 8px;">
                <label style="font-size: 10px; color: var(--muted); text-transform: uppercase;">Target Device:</label>
                <select id="device-selector" onchange="refreshLoot()" style="width: 100%; background: #090c13; border: 1px solid var(--border); color: var(--cyan); padding: 6px; font-size: 11px; border-radius: 4px;">
                    <option value="">(Auto: First Connected Live Device)</option>
                </select>
            </div>
        </div>
    </div>

    <!-- Live Output & Stored Loot Grid -->
    <div class="top-grid" style="margin-bottom: 20px;">
        <div class="card">
            <div class="card-header">
                <span>✨ Live Command Output (Newest Result)</span>
                <span id="output-meta" style="color: var(--cyan); font-size: 11px;">Awaiting command...</span>
            </div>
            <div id="live-output-box" style="height: 190px; overflow-y: auto; background: #06080d; border: 1px solid var(--border); border-radius: 4px; padding: 10px; font-size: 11px; white-space: pre-wrap; font-family: 'JetBrains Mono', monospace; color: #a8ffcb;">No command executed yet. Run any command below to view fresh new output.</div>
            <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 8px;">
                <span id="output-file-link" style="font-size: 10px; color: var(--muted);">Loot File: None</span>
                <button class="btn-mini" onclick="copyLiveOutput()">📋 Copy Output</button>
            </div>
        </div>

        <div class="card">
            <div class="card-header">
                <span>📁 Stored Loot Files & Older Outputs</span>
                <span id="loot-meta" style="color: var(--green); font-size: 11px;">0 Files</span>
            </div>
            <div id="loot-tree" style="height: 190px; overflow-y: auto; background: #06080d; border: 1px solid var(--border); border-radius: 4px; padding: 8px; font-size: 11px; font-family: 'JetBrains Mono', monospace;">
                Select a device above to browse latest outputs and archived older outputs.
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 8px;">
                <span style="font-size: 10px; color: var(--muted);">Preserves older outputs based on device names</span>
                <button class="btn-mini" onclick="refreshLoot()">🔄 Refresh Loot</button>
            </div>
        </div>
    </div>

    <div class="card" style="margin-bottom: 20px;">
        <div class="card-header">
            <span>🖥️ Real-time Gateway Output & SQLite Persistence Feed</span>
            <span style="color: var(--muted); font-size: 11px;">Live WebSocket Stream</span>
        </div>
        <div class="terminal-box" id="terminal">
            <div class="log-entry"><span class="log-time">[System]</span> Terminal initialized. Awaiting commands or WebSocket events...</div>
        </div>
    </div>

    <div class="card">
        <div class="card-header">
            <span>🎮 Available DRONZER Commands</span>
            <span style="color: var(--cyan); font-size: 11px;">Click 'Send to Server' to generate output & forward HTTP request</span>
        </div>
        <div id="commands-container">Loading all commands...</div>
    </div>

    <script>
        const wsProto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsUrl = `${wsProto}//${window.location.host}/ws/operator`;
        let ws;

        function log(tag, msg, type = 'cmd') {
            const term = document.getElementById('terminal');
            const time = new Date().toLocaleTimeString();
            const div = document.createElement('div');
            div.className = 'log-entry';
            let tagClass = 'log-tag-cmd';
            if (type === 'http') tagClass = 'log-tag-http';
            if (type === 'ws') tagClass = 'log-tag-ws';
            if (type === 'err') tagClass = 'log-tag-err';
            div.innerHTML = `<span class="log-time">[${time}]</span> <span class="${tagClass}">[${tag}]</span> ${msg}`;
            term.appendChild(div);
            term.scrollTop = term.scrollHeight;
        }

        function escapeHtml(str) {
            if (!str) return '';
            return String(str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#039;');
        }

        function displayNewOutput(deviceId, command, content, mediaPath) {
            const time = new Date().toLocaleTimeString();
            document.getElementById('output-meta').innerText = `[${deviceId || 'Device'}] !${command} • ${time}`;
            const box = document.getElementById('live-output-box');
            box.innerText = content || '(Empty output received)';
            const linkSpan = document.getElementById('output-file-link');
            if (mediaPath) {
                const clean = mediaPath.replace(/^\/+/, '');
                linkSpan.innerHTML = `Loot File: <a href="/${clean}?_t=${Date.now()}" target="_blank" style="color:var(--cyan);text-decoration:none;">📄 ${clean}</a>`;
            } else {
                linkSpan.innerText = 'Loot File: Persisted in SQLite';
            }
        }

        function copyLiveOutput() {
            const text = document.getElementById('live-output-box').innerText;
            navigator.clipboard.writeText(text).then(() => {
                alert('Output copied to clipboard!');
            }).catch(() => {
                prompt('Copy output text:', text);
            });
        }

        async function refreshLoot() {
            const selector = document.getElementById('device-selector');
            const devId = selector.value;
            const targetDev = devId && devId !== 'all' ? devId : (window.firstConnectedDevice || 'Infinix__f7404b');
            const tree = document.getElementById('loot-tree');
            if (!targetDev) {
                tree.innerHTML = '<i>No device selected. Connect a device to view loot.</i>';
                return;
            }

            try {
                const res = await fetch(`/api/devices/${encodeURIComponent(targetDev)}/loot?_t=${Date.now()}`);
                if (!res.ok) {
                    tree.innerHTML = `<i>No loot records found for device ${targetDev}.</i>`;
                    return;
                }
                const data = await res.json();
                document.getElementById('loot-meta').innerText = `${data.total_files || 0} Files in /loot/${data.device_folder}`;
                const cats = data.categories || {};
                const catKeys = Object.keys(cats);

                if (catKeys.length === 0) {
                    tree.innerHTML = `<i>No files in loot directory for <b>${targetDev}</b> yet.</i>`;
                    return;
                }

                let html = '';
                for (const k of catKeys) {
                    const c = cats[k];
                    html += `<div style="margin-bottom:8px; border-bottom:1px solid #151a24; padding-bottom:6px;">`;
                    html += `<div style="font-weight:700; color:var(--cyan); margin-bottom:3px;">📂 ${k.toUpperCase()} (${c.total_count} files)</div>`;

                    if (c.latest) {
                        html += `<div style="padding-left:10px; color:var(--green); margin-bottom:2px;">`;
                        html += `🟢 <b>[LATEST]</b> <a href="${c.latest.url}?_t=${Date.now()}" target="_blank" style="color:var(--green); text-decoration:none;">${c.latest.name}</a> <span style="color:var(--muted); font-size:10px;">(${c.latest.size_bytes}B)</span>`;
                        html += `</div>`;
                    }

                    if (c.older_outputs && c.older_outputs.length > 0) {
                        html += `<details style="padding-left:10px; color:var(--muted); font-size:10px; margin-top:2px;">`;
                        html += `<summary style="cursor:pointer; color:var(--yellow);">🕒 Older Stored Outputs (${c.older_outputs.length} archived)</summary>`;
                        html += `<div style="padding-left:8px; margin-top:2px;">`;
                        for (const ofile of c.older_outputs) {
                            html += `<div style="margin:2px 0;">📜 <a href="${ofile.url}?_t=${Date.now()}" target="_blank" style="color:#d7e0ea; text-decoration:none;">${ofile.name}</a> <span style="color:#627289;">(${ofile.size_bytes}B • ${ofile.modified_at ? ofile.modified_at.substring(11,19) : ''})</span></div>`;
                        }
                        html += `</div></details>`;
                    }
                    html += `</div>`;
                }

                if (data.root_files && data.root_files.length > 0) {
                    html += `<div style="margin-top:6px;"><div style="font-weight:700; color:var(--muted);">Root Files:</div>`;
                    for (const rf of data.root_files) {
                        html += `<div style="padding-left:10px;">📄 <a href="${rf.url}?_t=${Date.now()}" target="_blank" style="color:var(--cyan); text-decoration:none;">${rf.name}</a> <span style="color:var(--muted); font-size:10px;">(${rf.size_bytes}B)</span></div>`;
                    }
                    html += `</div>`;
                }

                tree.innerHTML = html;
            } catch (e) {
                tree.innerHTML = `<span style="color:var(--red);">Error loading loot: ${e}</span>`;
            }
        }

        function clearLogs() {
            document.getElementById('terminal').innerHTML = '';
        }

        function initWebSocket() {
            ws = new WebSocket(wsUrl);
            ws.onopen = () => {
                document.getElementById('ws-text').innerText = 'WebSocket: Connected';
                document.getElementById('ws-status').style.borderColor = 'var(--green)';
                document.getElementById('ws-dot').style.background = 'var(--green)';
                log('WS', 'Connected to Gateway WebSocket as operator.', 'ws');
            };
            ws.onmessage = (event) => {
                try {
                    const data = JSON.parse(event.data);
                    if (data.event === 'command_dispatched') {
                        const r = data.receipt || {};
                        const statusColor = r.success ? 'var(--green)' : 'var(--red)';
                        log('HTTP DISPATCH', `Command <b>!${data.command}</b> -> Target Server: <b>${r.target_url || ''}</b> [HTTP ${r.http_status || 200}, ${r.elapsed_ms || 0}ms]`, r.success ? 'http' : 'err');

                        const out = data.output_text || data.output || (data.payload && data.payload.output) || '';
                        if (out) {
                            const outStr = typeof out === 'string' ? out : JSON.stringify(out, null, 2);
                            log('NEW OUTPUT', `<b>[${data.device_id}] !${data.command}:</b><pre style="margin-top:4px;max-height:180px;overflow-y:auto;background:#05070c;padding:6px;border:1px solid #1c2333;border-radius:4px;color:#a8ffcb;">${escapeHtml(outStr)}</pre>`, 'cmd');
                            displayNewOutput(data.device_id, data.command, outStr, data.media_path);
                            refreshLoot();
                        }
                    } else if (data.event === 'batch_item_sent') {
                        const r = data.receipt;
                        log('BATCH ITEM', `Forwarded <b>!${r.command}</b> -> ${r.target_url} [HTTP ${r.http_status}]`, 'http');
                    } else if (data.event === 'device_connected') {
                        log('DEVICE', `Device registered: ${data.device_id}`, 'ws');
                        fetchDevices();
                    } else if (data.event === 'device_disconnected') {
                        log('DEVICE', `Device disconnected: ${data.device_id}`, 'err');
                        fetchDevices();
                    } else if (data.event === 'device_output') {
                        const out = data.output || '';
                        const outStr = typeof out === 'string' ? out : JSON.stringify(out, null, 2);
                        log('NEW OUTPUT', `<b>[${data.device_id}] !${data.command}:</b><pre style="margin-top:4px;max-height:180px;overflow-y:auto;background:#05070c;padding:6px;border:1px solid #1c2333;border-radius:4px;color:#a8ffcb;">${escapeHtml(outStr)}</pre>`, 'cmd');
                        displayNewOutput(data.device_id, data.command, outStr, data.media_path);
                        refreshLoot();
                    } else {
                        log('EVENT', JSON.stringify(data), 'cmd');
                    }
                } catch (e) {
                    log('RAW', event.data, 'cmd');
                }
            };
            ws.onclose = () => {
                document.getElementById('ws-text').innerText = 'WebSocket: Disconnected (Retrying...)';
                document.getElementById('ws-status').style.borderColor = 'var(--red)';
                document.getElementById('ws-dot').style.background = 'var(--red)';
                setTimeout(initWebSocket, 2500);
            };
        }

        async function fetchConfig() {
            try {
                const res = await fetch('/api/config/target-server');
                const conf = await res.json();
                document.getElementById('target-url').value = conf.target_url;
            } catch (e) {
                console.error(e);
            }
        }

        async function saveTargetUrl() {
            const url = document.getElementById('target-url').value.trim();
            if (!url) return;
            try {
                const res = await fetch('/api/config/target-server', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ target_url: url })
                });
                const data = await res.json();
                log('CONFIG', `Target destination updated to: <b>${url}</b>`, 'ws');
            } catch (e) {
                log('ERROR', `Failed to update target destination: ${e}`, 'err');
            }
        }

        async function fetchDevices() {
            try {
                const res = await fetch('/api/devices');
                const data = await res.json();
                document.getElementById('device-count').innerText = `${data.connected_count} Active (${data.total_registered} in DB)`;
                const list = document.getElementById('device-list');
                const selector = document.getElementById('device-selector');

                if (data.devices.length === 0) {
                    list.innerHTML = '<i>No devices registered yet. Connect DRONZER Android app to ws://...</i>';
                } else {
                    list.innerHTML = data.devices.map(d => {
                        const statusDot = d.status === 'online' ? '🟢' : '⚪';
                        return `<div>${statusDot} <b>${d.device_id}</b> [${d.model || 'Unknown'}] <a href="/api/devices/${d.device_id}/logs" target="_blank" style="color:var(--cyan);text-decoration:none;font-size:10px;">[Logs]</a> <a href="/api/devices/${d.device_id}/media" target="_blank" style="color:var(--yellow);text-decoration:none;font-size:10px;">[Media]</a></div>`;
                    }).join('');
                }

                // Update dropdown options
                const currentVal = selector.value;
                selector.innerHTML = '<option value="">(Auto: First Connected Live Device)</option><option value="all">⚡ ALL (Broadcast to All Online Devices)</option>';
                (data.active_ids || []).forEach(id => {
                    const opt = document.createElement('option');
                    opt.value = id;
                    opt.textContent = `🟢 ${id} (Online)`;
                    if (id === currentVal) opt.selected = true;
                    selector.appendChild(opt);
                });

                if (data.active_ids && data.active_ids.length > 0) {
                    window.firstConnectedDevice = data.active_ids[0];
                } else if (data.devices && data.devices.length > 0) {
                    window.firstConnectedDevice = data.devices[0].device_id;
                }
                refreshLoot();
            } catch (e) {
                console.error(e);
            }
        }

        async function dispatchSingle(cmdName) {
            const devId = document.getElementById('device-selector').value || null;
            const targetLabel = devId ? `device '${devId}'` : 'first connected device';
            log('EXECUTE', `Initiating live dispatch for '!${cmdName}' to ${targetLabel}...`, 'cmd');
            try {
                const res = await fetch('/api/commands/execute', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ command: cmdName, device_id: devId })
                });
                const data = await res.json();
                if (!res.ok) {
                    log('ERROR', `Dispatch failed: ${data.detail || 'Device unreachable'}`, 'err');
                    return;
                }
                const r = data.receipt || {};
                log('RESULT', `Dispatched '!${cmdName}' -> Target Server HTTP Status: <b>${r.http_status || 200}</b> (${r.elapsed_ms || 0}ms)`, r.success ? 'http' : 'err');

                const out = data.output_text || data.output || (r && (r.output_text || r.output)) || '';
                if (out) {
                    const activeDev = (r && r.device_id) || data.device_id || devId || window.firstConnectedDevice || 'Device';
                    const outStr = typeof out === 'string' ? out : JSON.stringify(out, null, 2);
                    log('NEW OUTPUT', `<b>[${activeDev}] !${cmdName}:</b><pre style="margin-top:4px;max-height:180px;overflow-y:auto;background:#05070c;padding:6px;border:1px solid #1c2333;border-radius:4px;color:#a8ffcb;">${escapeHtml(outStr)}</pre>`, 'cmd');
                    displayNewOutput(activeDev, cmdName, outStr, data.media_path || (r && r.media_path));
                    refreshLoot();
                }
            } catch (e) {
                log('ERROR', `Execution error: ${e}`, 'err');
            }
        }

        async function dispatchAllCommands() {
            const devId = document.getElementById('device-selector').value || null;
            if (!confirm("Confirm dispatching ALL 48 DRONZER command outputs to the live connected device?")) return;
            log('BATCH', 'Dispatching ALL available commands to live device over WebSocket...', 'http');
            try {
                const res = await fetch('/api/commands/dispatch-all', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ device_id: devId, include_destructive: false, delay_between_commands_seconds: 0.25 })
                });
                const data = await res.json();
                if (!res.ok) {
                    log('ERROR', `Batch dispatch aborted: ${data.detail || 'No devices online'}`, 'err');
                    return;
                }
                log('BATCH SUMMARY', `Completed! Total: <b>${data.total_commands_dispatched}</b>, Successful HTTP POSTs: <b>${data.success_count}</b>, Failed: <b>${data.failure_count}</b>`, 'ws');
            } catch (e) {
                log('ERROR', `Batch dispatch error: ${e}`, 'err');
            }
        }

        async function fetchCommands() {
            try {
                const res = await fetch('/api/commands');
                const data = await res.json();
                const container = document.getElementById('commands-container');
                container.innerHTML = '';

                for (const [category, cmds] of Object.entries(data.commands_by_category)) {
                    const catDiv = document.createElement('div');
                    catDiv.className = 'cat-title';
                    catDiv.innerText = `📁 ${category} (${cmds.length} commands)`;
                    container.appendChild(catDiv);

                    const grid = document.createElement('div');
                    grid.className = 'cmd-grid';

                    cmds.forEach(cmd => {
                        const card = document.createElement('div');
                        card.className = 'cmd-card';
                        card.innerHTML = `
                            <div>
                                <div class="cmd-name">${cmd.syntax}</div>
                                <div class="cmd-desc">${cmd.description}</div>
                            </div>
                            <button class="btn-mini" onclick="dispatchSingle('${cmd.name}')">Send to Server</button>
                        `;
                        grid.appendChild(card);
                    });

                    container.appendChild(grid);
                }
            } catch (e) {
                console.error(e);
            }
        }

        window.onload = () => {
            initWebSocket();
            fetchConfig();
            fetchDevices();
            fetchCommands();
        };
    </script>
</body>
</html>"""

