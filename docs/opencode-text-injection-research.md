# Multi-Agent Chat Architecture: opencode TUI Text Injection Research

**Date:** 2026-01-27  
**Purpose:** Enable opencode TUI to participate in multi-agent chat via Mattermost without keyboard hijacking  
**Status:** Research Complete - Ready for Implementation

---

## Executive Summary

This document compiles research on non-keyboard text injection methods for the opencode TUI to enable participation in Mattermost-facilitated multi-agent conversations. Four primary approaches were identified, with the HTTP REST API being the most production-ready solution.

**⚠️ Important Note:** The original opencode repository (https://github.com/opencode-ai/opencode) is **archived** and development has moved to [Crush](https://github.com/charmbracelet/crush) under Charmbracelet.

---

## 1. Text Injection Methods (No Keyboard Simulation)

### 1.1 HTTP REST API ⭐ RECOMMENDED

opencode exposes a comprehensive HTTP REST API when running in server mode (`opencode serve`). This is the **most reliable** method for text injection.

#### Key Endpoints

**Start Server:**
```bash
opencode serve --hostname=127.0.0.1 --port=4096
```

**Append Text to Prompt:**
```bash
POST /tui/append-prompt
Content-Type: application/json

{
  "text": "Your injected text here"
}
```

**Submit Prompt:**
```bash
POST /tui/submit-prompt
```

**Execute TUI Command:**
```bash
POST /tui/execute-command
Content-Type: application/json

{
  "command": "session.list"  // or "prompt.submit", "agent.cycle", etc.
}
```

**Send Message to Session:**
```bash
POST /session/{id}/message
Content-Type: application/json

{
  "parts": [
    {
      "type": "text",
      "text": "Your message here"
    }
  ],
  "agent": "build"  // Optional: specify agent
}
```

**Monitor Events (SSE):**
```bash
GET /event  # Server-Sent Events stream
```

#### Complete API Client Example (Python)
```python
import requests
import json

class OpencodeClient:
    def __init__(self, base_url="http://127.0.0.1:4096"):
        self.base_url = base_url
    
    def append_prompt(self, text: str) -> bool:
        """Append text to current TUI prompt"""
        response = requests.post(
            f"{self.base_url}/tui/append-prompt",
            json={"text": text}
        )
        return response.status_code == 200
    
    def submit_prompt(self) -> bool:
        """Submit the current prompt"""
        response = requests.post(f"{self.base_url}/tui/submit-prompt")
        return response.status_code == 200
    
    def send_message(self, session_id: str, text: str, agent: str = None):
        """Send message directly to a session"""
        payload = {
            "parts": [{"type": "text", "text": text}]
        }
        if agent:
            payload["agent"] = agent
        
        response = requests.post(
            f"{self.base_url}/session/{session_id}/message",
            json=payload
        )
        return response.json()
    
    def execute_command(self, command: str):
        """Execute TUI command"""
        response = requests.post(
            f"{self.base_url}/tui/execute-command",
            json={"command": command}
        )
        return response.json()

# Usage
client = OpencodeClient()
client.append_prompt("Review this code")
client.submit_prompt()
```

---

### 1.2 Unix Domain Sockets (Industry Standard)

Pattern used by Neovim, Emacs, tmux, Kitty. Most robust for multi-agent coordination.

#### How It Works
1. TUI exposes socket at startup
2. External processes connect via socket
3. Send structured commands (JSON/msgpack-RPC)
4. TUI translates to internal actions

#### Neovim Example (Reference Implementation)
```python
# Using pynvim
from pynvim import attach

nvim = attach('socket', path='/tmp/nvimsocket')
nvim.command('echo "hello world!"')
nvim.input('iabc<esc>')  # Insert text
```

#### Implementation for opencode
```go
// In opencode's Bubble Tea app
func (m model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
    switch msg := msg.(type) {
    case IPCMsg:
        // Handle external input
        m.textInput.SetValue(msg.Text)
        return m, nil
    }
    // ... rest of update logic
}
```

#### Socket Server Pattern (Python)
```python
import socket
import json

def start_ipc_server(socket_path: str):
    """IPC server that accepts external commands"""
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(socket_path)
    server.listen(1)
    
    while True:
        conn, _ = server.accept()
        data = conn.recv(1024)
        command = json.loads(data)
        
        # Handle different command types
        if command['type'] == 'input':
            inject_text_to_tui(command['text'])
        elif command['type'] == 'command':
            execute_tui_command(command['action'])
        
        conn.close()
```

**Pros:**
- Fast (kernel-level communication)
- Bidirectional
- Battle-tested (Neovim, tmux)
- Supports structured protocols (msgpack, JSON-RPC)

**Cons:**
- Requires modification to opencode/Crush source code
- Unix-only (though Windows has named pipes equivalent)

---

### 1.3 Named Pipes (FIFO)

Simple IPC using filesystem pipes.

#### Setup
```bash
# Create named pipe
mkfifo /tmp/opencode_pipe

# TUI reads from pipe continuously
tail -f /tmp/opencode_pipe | opencode

# External agents write commands
echo '{"type": "input", "text": "hello"}' > /tmp/opencode_pipe
```

#### Python Implementation
```python
import os
import json

PIPE_PATH = "/tmp/opencode_pipe"

def create_pipe():
    """Create named pipe if it doesn't exist"""
    if not os.path.exists(PIPE_PATH):
        os.mkfifo(PIPE_PATH)

def send_to_tui(text: str):
    """Send text to TUI via named pipe"""
    with open(PIPE_PATH, 'w') as pipe:
        json.dump({"type": "input", "text": text}, pipe)

def listen_for_commands():
    """TUI side: continuously read from pipe"""
    create_pipe()
    with open(PIPE_PATH, 'r') as pipe:
        while True:
            line = pipe.readline()
            if line:
                command = json.loads(line)
                handle_command(command)
```

**Pros:**
- Simple to implement
- Works on Unix and Windows
- No network stack

**Cons:**
- Unidirectional (need separate pipe for responses)
- Blocking I/O
- Less structured than sockets

---

### 1.4 opencode Native Hook System

opencode has a built-in hooks system via `hookcode.json` that receives data via stdin.

#### Hook Configuration
File: `~/.opencode/hookcode.json`
```json
{
  "$schema": "https://opencode.ai/config.json",
  "hooks": {
    "preToolUse": [],
    "postToolUse": [
      {
        "name": "my-hook",
        "path": "~/.opencode/hooks/my-hook.js",
        "enabled": true,
        "args": {}
      }
    ],
    "sessionFinish": []
  }
}
```

#### Hook Implementation
File: `~/.opencode/hooks/my-hook.js`
```javascript
const fs = require('fs');

// Read payload from stdin
let data = '';
process.stdin.on('data', chunk => {
  data += chunk;
});

process.stdin.on('end', () => {
  try {
    const payload = JSON.parse(data);
    
    // Hook types: SessionStart, PreToolUse, PostToolUse, SessionFinish
    const hookName = payload.hook_event_name;
    const sessionId = payload.session?.id;
    
    console.log(`[HOOK] ${hookName} in session ${sessionId}`);
    
    // Can write to files, call APIs, etc.
    fs.writeFileSync('/tmp/last_hook.json', JSON.stringify(payload, null, 2));
    
  } catch (e) {
    console.error(`[ERROR] ${e.message}`);
  }
});
```

#### Available Hook Types
| Hook | Trigger | Data Source |
|------|---------|-------------|
| `preToolUse` | Before tool execution | stdin (JSON) |
| `postToolUse` | After tool execution | stdin (JSON) |
| `sessionFinish` | Session ends | stdin (JSON) |

**Limitation:** Hooks are primarily output/interception hooks. For input injection, you'd need a custom hook type (not natively supported).

---

## 2. Mattermost Integration for Multi-Agent Chat

### 2.1 Architecture Overview

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────┐
│   Mattermost    │◄────┤  Mattermost      │────►│  opencode       │
│   (Chat UI)     │     │  Bridge Service  │     │  TUI (via API)  │
└─────────────────┘     └──────────────────┘     └─────────────────┘
         │                       │                        │
         │              ┌────────┴────────┐              │
         │              │  Agent Registry │              │
         │              │  - Code Agent   │              │
         │              │  - Deploy Agent │              │
         │              │  - Review Agent │              │
         │              └─────────────────┘              │
         │                                               │
         └───────────────────────────────────────────────┘
                    (Bidirectional Communication)
```

### 2.2 Mattermost API Options

#### Option A: Incoming Webhooks (Simplest)
**Setup:**
- Go to **Product menu > Integrations > Incoming Webhook**
- Create webhook → get URL

**Usage:**
```python
import requests

def send_to_mattermost(webhook_url: str, message: str, channel: str = None):
    payload = {
        "text": message,
        "channel": channel,  # Optional: override default
        "username": "opencode-bot",
        "icon_url": "https://example.com/bot-icon.png"
    }
    
    response = requests.post(webhook_url, json=payload)
    return response.status_code == 200
```

#### Option B: Bot Accounts + REST API (Full Control)
**Setup:**
- **System Console > Integrations > Bot Accounts**
- Create bot → copy access token

**Key Endpoints:**
```
POST /api/v4/posts              # Create message
GET  /api/v4/channels/{id}/posts # Get channel messages
WSS  /api/v4/websocket          # Real-time events
```

**Python Implementation:**
```python
import requests
import asyncio
import websockets
import json

class MattermostBridge:
    def __init__(self, server_url: str, bot_token: str):
        self.server_url = server_url
        self.bot_token = bot_token
        self.api_base = f"{server_url}/api/v4"
        self.headers = {
            "Authorization": f"Bearer {bot_token}",
            "Content-Type": "application/json"
        }
    
    def send_message(self, channel_id: str, message: str, root_id: str = None):
        """Send message to channel (optionally as thread reply)"""
        payload = {
            "channel_id": channel_id,
            "message": message
        }
        if root_id:
            payload["root_id"] = root_id
        
        response = requests.post(
            f"{self.api_base}/posts",
            headers=self.headers,
            json=payload
        )
        return response.json()
    
    async def listen_websocket(self, handler):
        """Listen for real-time messages"""
        ws_url = f"wss://{self.server_url.replace('https://', '')}/api/v4/websocket"
        
        async with websockets.connect(ws_url) as ws:
            # Authenticate
            await ws.send(json.dumps({
                "seq": 1,
                "action": "authentication_challenge",
                "data": {"token": self.bot_token}
            }))
            
            # Listen for events
            async for message in ws:
                event = json.loads(message)
                
                if event.get("event") == "posted":
                    post = json.loads(event["data"]["post"])
                    await handler(post)
```

### 2.3 Multi-Agent Coordination Patterns

#### Pattern 1: Channel-Based Routing
- **#agent-general** - Main coordination
- **#agent-code** - Code-related tasks
- **#agent-deploy** - Deployment tasks
- Use `@opencode` mentions to trigger

#### Pattern 2: Thread-Based Coordination
```python
def create_agent_thread(self, channel_id: str, task: str) -> str:
    """Start coordinated agent workflow"""
    payload = {
        "channel_id": channel_id,
        "message": f"**Task:** {task}",
        "props": {
            "attachments": [{
                "text": "Assign to agent:",
                "actions": [
                    {
                        "id": "assign_code",
                        "name": "Code Agent",
                        "type": "button",
                        "integration": {
                            "url": "https://opencode.local/assign",
                            "context": {"agent": "code", "task": task}
                        }
                    }
                ]
            }]
        }
    }
    # ... send via API
```

#### Pattern 3: Message Metadata
```json
{
  "text": "Task completed",
  "props": {
    "opencode_metadata": {
      "agent_id": "deploy-agent",
      "task_id": "task-123",
      "workflow_id": "wf-456",
      "expected_response_from": "agent-b"
    }
  }
}
```

---

## 3. Complete Integration Example

### Bridge Service Architecture
```python
import asyncio
import requests
import websockets
import json
from typing import Optional

class OpencodeMattermostBridge:
    """
    Bridge between Mattermost and opencode TUI
    Enables multi-agent chat coordination
    """
    
    def __init__(
        self,
        mattermost_url: str,
        mattermost_token: str,
        opencode_url: str = "http://127.0.0.1:4096",
        webhook_url: Optional[str] = None
    ):
        # Mattermost config
        self.mattermost_url = mattermost_url
        self.mattermost_token = mattermost_token
        self.mattermost_api = f"{mattermost_url}/api/v4"
        self.mattermost_headers = {
            "Authorization": f"Bearer {mattermost_token}",
            "Content-Type": "application/json"
        }
        
        # opencode config
        self.opencode_url = opencode_url
        self.webhook_url = webhook_url
        
        # Agent registry
        self.agents = {}
        self.active_sessions = {}
    
    # === Mattermost → opencode ===
    
    async def start_mattermost_listener(self):
        """Listen for Mattermost messages and forward to opencode"""
        ws_url = f"wss://{self.mattermost_url.replace('https://', '')}/api/v4/websocket"
        
        async with websockets.connect(ws_url) as ws:
            # Authenticate
            await ws.send(json.dumps({
                "seq": 1,
                "action": "authentication_challenge",
                "data": {"token": self.mattermost_token}
            }))
            
            async for message in ws:
                event = json.loads(message)
                
                if event.get("event") == "posted":
                    post = json.loads(event["data"]["post"])
                    await self.handle_mattermost_message(post)
    
    async def handle_mattermost_message(self, post: dict):
        """Process message from Mattermost"""
        message = post["message"]
        
        # Check for @opencode mention or command prefix
        if "@opencode" in message or message.startswith("/opencode"):
            # Extract command
            command = message.replace("@opencode", "").replace("/opencode", "").strip()
            
            # Forward to opencode TUI
            self.inject_to_opencode(command)
            
            # Send acknowledgment back to Mattermost
            self.send_to_mattermost(
                channel_id=post["channel_id"],
                message=f"🤖 Processing: {command}",
                root_id=post.get("root_id")  # Reply in thread
            )
    
    def inject_to_opencode(self, text: str):
        """Inject text into opencode TUI via HTTP API"""
        try:
            # Append to prompt
            requests.post(
                f"{self.opencode_url}/tui/append-prompt",
                json={"text": text}
            )
            
            # Submit
            requests.post(f"{self.opencode_url}/tui/submit-prompt")
            
        except requests.RequestException as e:
            print(f"Failed to inject to opencode: {e}")
    
    # === opencode → Mattermost ===
    
    def send_to_mattermost(
        self,
        message: str,
        channel_id: str,
        root_id: str = None,
        metadata: dict = None
    ):
        """Send message from opencode to Mattermost"""
        payload = {
            "channel_id": channel_id,
            "message": message
        }
        
        if root_id:
            payload["root_id"] = root_id
        
        if metadata:
            payload["props"] = {"opencode_metadata": metadata}
        
        response = requests.post(
            f"{self.mattermost_api}/posts",
            headers=self.mattermost_headers,
            json=payload
        )
        return response.json()
    
    # === Multi-Agent Coordination ===
    
    def register_agent(self, agent_id: str, agent_type: str, capabilities: list):
        """Register an agent for coordination"""
        self.agents[agent_id] = {
            "type": agent_type,
            "capabilities": capabilities,
            "status": "idle"
        }
    
    async def delegate_task(self, task: str, from_agent: str, to_channel: str):
        """Delegate task to another agent via Mattermost"""
        # Create thread for coordination
        thread = self.send_to_mattermost(
            channel_id=to_channel,
            message=f"**🔄 Task Delegation**\nFrom: {from_agent}\nTask: {task}",
            metadata={
                "type": "task_delegation",
                "from_agent": from_agent,
                "task": task
            }
        )
        
        return thread["id"]


# === Usage Example ===

async def main():
    bridge = OpencodeMattermostBridge(
        mattermost_url="https://mattermost.company.com",
        mattermost_token="your-bot-token",
        opencode_url="http://127.0.0.1:4096"
    )
    
    # Start listening for Mattermost messages
    await bridge.start_mattermost_listener()

if __name__ == "__main__":
    asyncio.run(main())
```

---

## 4. Comparison Matrix

| Method | Complexity | Speed | Reliability | Direction | Multi-Agent Ready |
|--------|-----------|-------|-------------|-----------|-------------------|
| **HTTP API** | Low | Fast | ⭐⭐⭐⭐⭐ | Bidirectional | ✅ Yes |
| **Unix Sockets** | Medium | ⭐⭐⭐⭐⭐ | ⭐⭐⭐⭐⭐ | Bidirectional | ✅ Yes |
| **Named Pipes** | Low | Medium | ⭐⭐⭐ | Unidirectional | ⚠️ Limited |
| **Hooks** | Low | Fast | ⭐⭐⭐⭐ | Output only | ❌ No |
| **stdin** | Low | Medium | ⭐⭐⭐ | Unidirectional | ⚠️ Fragile |

---

## 5. Recommended Implementation

### Phase 1: MVP (Week 1)
1. Run opencode in server mode: `opencode serve --port=4096`
2. Implement HTTP API client for text injection
3. Create Mattermost webhook receiver
4. Basic two-way message passing

### Phase 2: Multi-Agent (Week 2-3)
1. Implement Mattermost WebSocket listener
2. Add agent registry and routing
3. Thread-based coordination
4. Message metadata for context

### Phase 3: Advanced (Week 4+)
1. Unix socket implementation for lower latency
2. Agent handoff workflows
3. Error handling and recovery
4. Security hardening

---

## 6. File Locations

| Component | Path |
|-----------|------|
| opencode Binary | `/usr/local/bin/opencode` or `~/.local/bin/opencode` |
| Config | `~/.opencode/opencode.jsonc` |
| Hookcode Config | `~/.opencode/hookcode.json` |
| Hooks | `~/.opencode/hooks/` |
| Commands | `~/.opencode/command/` |
| Agents | `~/.opencode/agent/` |
| State | `~/.local/state/opencode/` |

---

## 7. References

### opencode Documentation
- SDK Types: `~/.config/opencode/node_modules/@opencode-ai/sdk/dist/gen/types.gen.d.ts`
- Plugin Interface: `~/.config/opencode/node_modules/@opencode-ai/plugin/dist/index.d.ts`
- Crush (new home): https://github.com/charmbracelet/crush

### Mattermost Documentation
- REST API: https://api.mattermost.com
- Webhooks: https://developers.mattermost.com/integrate/webhooks/
- Bot Accounts: https://developers.mattermost.com/integrate/reference/bot-accounts/

### Similar Projects
- **nclaude**: https://github.com/gyrusdentatus/nclaude (Claude Code integration research)
- **neovim-remote**: https://github.com/mhinz/neovim-remote (socket-based IPC)
- **Bubble Tea**: https://github.com/charmbracelet/bubbletea (opencode's TUI framework)

---

## 8. Next Steps

1. **Proof of Concept**: Test HTTP API injection with simple Python script
2. **Bridge Service**: Implement the Mattermost-opencode bridge
3. **Agent Registration**: Define agent types and capabilities
4. **Security Review**: Implement authentication and authorization
5. **Documentation**: Create runbooks for ops team

---

**Document Version:** 1.0  
**Last Updated:** 2026-01-27  
**Authors:** Multi-Agent Research Team
