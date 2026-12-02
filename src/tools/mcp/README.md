# Installed MCP Tools

This directory contains Model Context Protocol (MCP) servers installed for the project:

## 1. Windows MCP (`tools/mcp/windows-mcp`)
- **Repository**: [CursorTouch/Windows-MCP](https://github.com/cursortouch/windows-mcp)
- **Description**: Windows desktop automation MCP server exposing 21 tools for UI automation, screenshots, input events, process management, PowerShell execution, and filesystem operations.
- **Environment**: Python 3.14+ managed via `uv`.
- **Run command**:
  ```powershell
  cd tools/mcp/windows-mcp
  uv run windows-mcp serve
  ```

---

## 2. WhatsApp MCP (`tools/mcp/whatsapp-mcp`)
- **Repository**: [lharries/whatsapp-mcp](https://github.com/lharries/whatsapp-mcp)
- **Description**: MCP server connecting directly to WhatsApp Web multidevice API to read/search messages, manage chats, search contacts, and send messages/media.
- **Components**:
  1. **Go WhatsApp Bridge** (`tools/mcp/whatsapp-mcp/whatsapp-bridge`):
     - Compiled binary: `whatsapp-client.exe` (built with pure-Go SQLite for native Windows compatibility without requiring external CGO/MinGW compilers).
     - To start the bridge and authenticate (first time displays QR code to scan with WhatsApp mobile app):
       ```powershell
       cd tools/mcp/whatsapp-mcp/whatsapp-bridge
       .\whatsapp-client.exe
       ```
  2. **Python MCP Server** (`tools/mcp/whatsapp-mcp/whatsapp-mcp-server`):
     - Run command:
       ```powershell
       cd tools/mcp/whatsapp-mcp/whatsapp-mcp-server
       uv run main.py
       ```

---

## Antigravity MCP Configuration (`~/.gemini/config/mcp_config.json`)

Both servers are registered in `C:\Users\theay\.gemini\config\mcp_config.json`:

```json
{
  "mcpServers": {
    "windows-mcp": {
      "command": "C:\\Users\\theay\\.local\\bin\\uv.exe",
      "args": [
        "--directory",
        "Z:\\A.Y.U.bkp\\tools\\mcp\\windows-mcp",
        "run",
        "windows-mcp",
        "serve"
      ]
    },
    "whatsapp": {
      "command": "C:\\Users\\theay\\.local\\bin\\uv.exe",
      "args": [
        "--directory",
        "Z:\\A.Y.U.bkp\\tools\\mcp\\whatsapp-mcp\\whatsapp-mcp-server",
        "run",
        "python",
        "main.py"
      ]
    }
  }
}
```

---

## 3. Dynamic Universal MCP Bridge & Manager

AYU connects dynamically to all MCP servers via a configuration-driven architecture:
- **`tools/mcp/mcp_config.json`**: Central JSON file defining servers, launch parameters, environments, and tool prefixes.
- **`tools/mcp/code_sandbox.py`**: Sandboxed code execution (`bash__run_script`, `python__run_script`) capturing stdout, stderr, and execution logs.
- **`tools/mcp/bridge/`**:
  - `GenericMCPBridge`: Official MCP Python SDK stdio client managing asynchronous sessions and tool discovery.
  - `MCPBridgeManager`: Aggregates all tools into a single schema (`gemini`, `openai`, `anthropic`, `raw`) with double-underscore namespaces (`<server>__<tool>`) and routes calls with structured error feedback for self-correction.
- **`tools/mcp/mcp_manager.py`**: Facade singleton managing registry injection into AYU (`tools.registry.tooldef`) and caching (`cached_declarations.json`).


