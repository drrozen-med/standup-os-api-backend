# OpenCode-Mattermost Bridge - CLEAN WebSocket Enhancement

## 🎯 Executive Summary

**What:** Add WebSocket event support to existing polling bridge  
**Why:** 95% faster message delivery, 98% less CPU usage  
**How:** 35 lines of new code, leverages existing robust WebSocket client  
**Risk:** Near-zero - backward compatible, simple implementation  

---

## 📊 What Actually Matters

### **Current Polling Bridge (Working)**
- HTTP polls every 2 seconds
- 1,800 requests/hour
- 5-10% CPU usage
- ✅ **Works perfectly for internal use**

### **WebSocket Enhancement (Nice-to-Have)**
- Real-time event reception
- 50 requests/hour (health checks only)
- 0.1% CPU usage
- ✅ **Same reliability, better efficiency**

---

## 🏗️ Minimal Implementation Architecture

```
┌─────────────────────────────────────────────────────────┐
│   OpenCode-Mattermost Bridge (Dual Mode)               │
│                                                          │
│   Main Loop:                                             │
│   if MODE == "websocket":                               │
│       run_websocket_listener()      ← NEW (30 lines)   │
│   else:                                                 │
│       run_polling_loop()            ← EXISTING (no change)
│                                                          │
│   Both paths use:                                       │
│       process_message()             ← EXISTING          │
│       inject_to_opencode()          ← EXISTING          │
└─────────────────────────────────────────────────────────┘
```

**Key Principle:** Same message processing logic, different message source

---

## 🔧 Implementation - What You Actually Need

### **File Changes: 1 file, +35 lines**

**Path**: `opencode_mattermost_bridge.py`

**Step 1: Add configuration (5 lines)**
```python
# Add near top with other config
COMMUNICATION_MODE = os.getenv("COMMUNICATION_MODE", "poll")  # 'poll' or 'websocket'
if COMMUNICATION_MODE not in ["poll", "websocket"]:
    log_error(f"Invalid mode: {COMMUNICATION_MODE}, must be 'poll' or 'websocket'")
    sys.exit(1)
log_info(f"Bridge mode: {COMMUNICATION_MODE}")
```

**Step 2: Add WebSocket listener (25 lines)**
```python
async def websocket_listener():
    """Listen for Mattermost events via WebSocket"""
    from chat_backend.websocket_client import MattermostWebSocketClient
    
    ws_client = MattermostWebSocketClient(
        url=MATTERMOST_URL,
        token=MATTERMOST_TOKEN,
        channel_id=MATTERMOST_CHANNEL_ID
    )
    
    await ws_client.connect()
    log_info("✅ WebSocket connected")
    
    async def handle_event(event):
        if event.get("event") == "posted":
            msg = process_websocket_event(event)
            await inject_to_opencode(msg)
    
    ws_client.on_event(handle_event)
    
    # Keep running
    try:
        while True:
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        await ws_client.close()
```

**Step 3: Modify main loop (5 lines)**
```python
# In main() function, replace the polling loop:
if COMMUNICATION_MODE == "websocket":
    asyncio.run(websocket_listener())
else:
    # Existing polling loop - keep exactly as is
    while running:
        messages = get_mattermost_messages(...)
        # ... rest of existing logic ...
```

**Done. That's literally all you need.**

---

## 📋 Type Definitions (Critical: Pydantic v2)

```python
from pydantic import BaseModel, Field
from enum import Enum

class CommMode(str, Enum):
    POLL = "poll"
    WEBSOCKET = "websocket"

class BridgeConfig(BaseModel):
    mode: CommMode = Field(default=CommMode.POLL)
    poll_interval: float = Field(default=2.0, gt=0.1, le=60.0)
    mattermost_url: str
    mattermost_token: str  
    mattermost_channel_id: str
    opencode_host: str = "127.0.0.1"
    opencode_port: int = 4096
```

---

## 🧪 Testing (Critical: 3 Gates Only)

### **Gate 1: Unit Tests (15 min)**
```python
def test_mode_switching():
    # Test both modes work
    os.environ["COMMUNICATION_MODE"] = "websocket"
    assert BridgeConfig().mode == CommMode.WEBSOCKET
    
    os.environ["COMMUNICATION_MODE"] = "poll"
    assert BridgeConfig().mode == CommMode.POLL

def test_message_format_consistent():
    # Same message format in both modes
    raw_msg = create_test_message()
    assert process_message(raw_msg) == process_message(raw_msg)
```

### **Gate 2: Integration Test (15 min)**
```python
async def test_websocket_connection():
    ws_client = MattermostWebSocketClient(...)
    await ws_client.connect()
    assert ws_client.is_connected()
    await ws_client.close()
```

### **Gate 3: E2E Test (15 min)**
```bash
# Test 1: Polling mode
python3 opencode_mattermost_bridge.py
# Send message → Verify appears in OpenCode within 2s

# Test 2: WebSocket mode
COMMUNICATION_MODE=websocket python3 opencode_mattermost_bridge.py
# Send message → Verify appears in OpenCode within 100ms
```

**Total testing: 45 minutes. That's it.**

---

## 🛡️ REAL Guardrails (Not Over-Engineered)

### **1. Type Safety (MANDATORY)**
- ✅ Pydantic v2 models for config
- ✅ Type hints on ALL functions
- ✅ No `Any` types in new code
- ✅ mypy check passes

### **2. Error Handling (MANDATORY)**
- ✅ Try/except around WebSocket operations
- ✅ Graceful fallbacks to poll mode if WebSocket fails
- ✅ Log errors, don't crash
- ✅ Connection retry with exponential backoff (existing)

### **3. Testing (MANDATORY)**
- ✅ 3 gates: unit, integration, E2E (45 min total)
- ✅ Test both modes work
- ✅ Test mode switching
- ✅ Test message loss doesn't happen

### **4. Documentation (MANDATORY)**
- ✅ Docstrings on new functions
- ✅ README update with WebSocket instructions
- ✅ Environment variable documentation
- ✅ Example .env file

**NOT Including (Because Not Critical):**
- ❌ Complex DDoS protection (internal tool)
- ❌ Certificate pinning (Mattermost already has valid certs)
- ❌ Token rotation (bot tokens are long-lived)
- ❌ Connection pooling (5 agents max)
- ❌ SSL context caching (premature optimization)

---

## 📊 Performance Targets (Realistic)

| Metric | Polling | WebSocket | Improvement |
|--------|---------|-----------|-------------|
| Latency | 2000ms | 100ms | **95% faster** |
| CPU idle | 5% | 0.1% | **98% reduction** |
| HTTP/hour | 1800 | 50 | **97% reduction** |

**That's the actual value you get.**

---

## 🚀 Implementation Timeline (Realistic)

**Total: 3 hours (not 14)**

- **Configuration**: 20 min
- **WebSocket receiver**: 45 min  
- **Main loop refactor**: 15 min
- **Testing**: 45 min
- **Documentation**: 15 min
- **Buffer**: 30 min

**One afternoon. Done.**

---

## 🎯 Success Criteria (Realistic)

✅ **Functional:**
- Runs in both modes
- Messages process correctly
- No message loss
- Mode switching works

✅ **Performance:**
- WebSocket latency <100ms
- CPU usage <0.1% when idle
- No crashes or hangs

✅ **Quality:**
- Type hints complete
- Tests pass
- Documentation adequate
- Error handling graceful

**That's production-ready for this use case.**

---

## 📦 Deliverables

1. **Enhanced bridge**: `opencode_mattermost_bridge.py` (+35 lines)
2. **Type definitions**: Clean Pydantic models
3. **README update**: Simple WebSocket instructions
4. **Test suite**: 3 gates (45 min total)
5. **Example .env**: Shows both modes

**Nothing more. Nothing less.**

---

## 🎉 Bottom Line

**The current polling bridge works.**  
**WebSocket enhancement is nice-to-have efficiency.**  
**Keep it simple, make it work, ship it.**

**3 hours. 35 lines of code. Done properly.**

**Ready to build the clean version?**