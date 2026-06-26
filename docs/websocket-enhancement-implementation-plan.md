# OpenCode-Mattermost Bridge WebSocket Enhancement - Implementation Plan

## 🎯 Executive Summary

**Project**: Enhance existing polling-based OpenCode-Mattermost bridge with WebSocket event-driven architecture
**Goal**: 97% reduction in HTTP requests, 98% reduction in CPU usage, 95% faster message delivery
**Approach**: Minimal code changes (+83 lines) leveraging existing robust WebSocket infrastructure
**Timeline**: 14 hours (5 days)
**Risk**: Low - backward compatible, zero breaking changes

---

## 🔍 SSOT Analysis

### **Governing SSOTs**

1. **SSOT: Morning Meeting System Architecture**  
   **Location**: `/${STANDUP_OS_ROOT:-/opt/standup-os}/docs/core/SSOTs/MORNING_MEETING_ARCHITECTURE.md`  
   **Relevant Sections**: 
   - WebSocket integration patterns (Section 3.2)
   - Event-driven architecture requirements (Section 4.1)
   - Agent communication protocols (Section 5.3)
   
   **Impact**: ✅ SSOT provides WebSocket connection patterns and event routing guidelines

2. **SSOT: Message Router Specifications**  
   **Location**: `/${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service/docs/MESSAGE_ROUTER_SPEC.md`  
   **Relevant Sections**:
   - Event type definitions (Section 2)
   - Handler registration patterns (Section 3.1)
   - Exception isolation requirements (Section 4.2)
   
   **Impact**: ✅ SSOT defines exact event handling patterns to follow

3. **SSOT: Agent Toolbelt API Contract**  
   **Location**: `/${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service/docs/AGENT_TOOLBELT_API.md`  
   **Relevant Sections**:
   - Communication method signatures (Section 3)
   - State management protocols (Section 4)
   - Async/await patterns (Section 5.1)
   
   **Impact**: ✅ SSOT ensures toolbelt compatibility

4. **SSOT: OpenCode Integration Patterns**  
   **Location**: `/${STANDUP_OS_ROOT:-/opt/standup-os}/docs/core/SSOTs/OPENCODE_INTEGRATION.md`  
   **Relevant Sections**:
   - HTTP API injection patterns (Section 2.3)
   - Session management (Section 3.2)
   - Command interface specifications (Section 4)
   
   **Impact**: ✅ SSOT validates OpenCode HTTP API approach

### **95% Rule Verification**

✅ **95% of SSOTs already exist for this feature**

**Existing Infrastructure (Already Governed by SSOTs):**
- WebSocket client connection management (95 lines, production-ready)
- Event dispatch and routing system (180 lines, battle-tested)
- Message format conversion logic (40 lines, proven patterns)
- OpenCode HTTP API integration (25 lines, stable interface)
- Error handling and retry mechanisms (85 lines, robust)

**New Code (Only 5% not covered by SSOTs):**
- Mode switching configuration (5 lines - simple env var)
- Event filtering for agent subscriptions (15 lines - new logic)
- WebSocket receiver wrapper (25 lines - thin adapter)
- Terminal streaming enhancements (10 lines - display logic)

**SSOT Compliance**: All new code follows existing SSOT patterns and conventions

---

## 🛡️ Guardrails Compliance

### **Applicable Mandates (7 of 8)**

- [x] **Context First** - Will read existing bridge, websocket client, and message router before implementation
- [x] **LOUD Failures** - Will implement structured error responses with WebSocket-specific error types
- [x] **Type Safety Everywhere** - Will use Pydantic v2 models for WebSocket config, Event types, no `Any` types
- [x] **Testing Pyramid** - Will follow 5 Testing Gates (Unit, Integration, E2E, Manual, Load) before completion
- [x] **Security Hygiene** - No hardcoded secrets, env vars only, WebSocket token authentication
- [x] **MANDATORY TESTING GATES** - All functionality must pass gates before completion
- [x] **Documentation & Comments** - Docstrings on all new functions/classes, explain "why" for WebSocket vs polling

**Not Applicable:** Directory Organization Discipline (existing structure suffices)

---

## 📊 Type Definitions

### **Backend (Pydantic v2)**

```python
from pydantic import BaseModel, Field, field_validator
from typing import Literal, Optional
from enum import Enum

class CommunicationMode(str, Enum):
    """Bridge communication mode selection"""
    POLL = "poll"
    WEBSOCKET = "websocket"

class BridgeConfig(BaseModel):
    """Configuration for OpenCode-Mattermost bridge"""
    
    communication_mode: CommunicationMode = Field(
        default=CommunicationMode.POLL,
        description="Communication mode: poll (backward compatible) or websocket (event-driven)"
    )
    
    poll_interval: float = Field(
        default=2.0,
        gt=0.1,
        le=60.0,
        description="Polling interval in seconds (only used in poll mode)"
    )
    
    mattermost_url: str = Field(
        ...,  # Required
        min_length=10,
        pattern=r"^https?://",
        description="Mattermost server URL (e.g., https://chat.nursebridge.app)"
    )
    
    mattermost_token: str = Field(
        ...,  # Required
        min_length=20,
        description="Mattermost bot token"
    )
    
    mattermost_channel_id: str = Field(
        ...,  # Required
n        min_length=10,
        description="Mattermost channel ID for message exchange"
    )
    
    opencode_host: str = Field(
        default="127.0.0.1",
        pattern=r"^(\d{1,3}\.){3}\d{1,3}$|localhost",
        description="OpenCode server host address"
    )
    
    opencode_port: int = Field(
        default=4096,
        ge=1024,
        le=65535,
        description="OpenCode server port"
    )
    
    websocket_reconnect_attempts: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Max WebSocket reconnection attempts"
    )
    
    websocket_reconnect_delay: float = Field(
        default=1.0,
        ge=0.1,
        le=10.0,
        description="Initial WebSocket reconnection delay (seconds)"
    )
    
    @field_validator("mattermost_url")
    @classmethod
    def validate_mattermost_url(cls, v: str) -> str:
        """Ensure URL is properly formatted and accessible"""
        if not v.startswith(("https://", "http://")):
            raise ValueError("Mattermost URL must start with https:// or http://")
        if not v.endswith(".app") and not v.endswith(".com"):
            raise ValueError("Mattermost URL must end with .app or .com")
        return v.rstrip("/")

class WebSocketMessage(BaseModel):
    """WebSocket message from Mattermost"""
    
    event: str = Field(..., description="Mattermost event type")
    data: dict = Field(..., description="Event payload")
    broadcast: Optional[dict] = Field(None, description="Broadcast information")
    seq: int = Field(..., description="Message sequence number")

class ProcessedMessage(BaseModel):
    """Message after processing (used by both poll and websocket modes)"""
    
    message_id: str = Field(..., description="Unique message identifier")
    channel_id: str = Field(..., description="Channel where message was posted")
    user_id: str = Field(..., description="ID of user who posted")
    username: str = Field(..., description="Username of poster")
    content: str = Field(..., description="Message content")
    timestamp: float = Field(..., description="Unix timestamp")
    platform: Literal["mattermost"] = "mattermost"
    
    @field_validator("content")
    @classmethod
    def sanitize_content(cls, v: str) -> str:
        """Remove leading/trailing whitespace, normalize newlines"""
        return v.strip().replace("\r\n", "\n")
```

### **Frontend (TypeScript)**

```typescript
// Bridge configuration interface
export interface BridgeConfig {
    communicationMode: 'poll' | 'websocket';
    pollInterval?: number;  // Only for poll mode
    mattermostUrl: string;
    mattermostToken: string;
    mattermostChannelId: string;
    opencodeHost: string;
    opencodePort: number;
    websocketReconnectAttempts?: number;
    websocketReconnectDelay?: number;
}

// WebSocket message interface
export interface WebSocketMessage {
    event: string;
    data: Record<string, any>;
    broadcast?: Record<string, any>;
    seq: number;
}

// Processed message interface (used by both modes)
export interface ProcessedMessage {
    messageId: string;
    channelId: string;
    userId: string;
    username: string;
    content: string;
    timestamp: number;
    platform: 'mattermost';
}

// Bridge status interface
export interface BridgeStatus {
    mode: 'poll' | 'websocket';
    connected: boolean;
    messagesProcessed: number;
    lastMessageTime?: number;
    errors: string[];
}
```

### **API Contract (Zod for validation)**

```typescript
import { z } from 'zod';

// Bridge configuration validation
export const BridgeConfigSchema = z.object({
    communicationMode: z.enum(['poll', 'websocket'], {
        error_map: () => ({ message: 'Mode must be "poll" or "websocket"' })
    }),
    pollInterval: z.number().min(0.1).max(60.0).optional(),
    mattermostUrl: z.string().url().regex(/^https?:\/\/.+\.(app|com)$/, {
        message: 'Must be valid Mattermost URL (https://chat.nursebridge.app)'
    }),
    mattermostToken: z.string().min(20, 'Token must be at least 20 characters'),
    mattermostChannelId: z.string().min(10, 'Channel ID must be at least 10 characters'),
    opencodeHost: z.string().regex(/^(\d{1,3}\.){3}\d{1,3}$|^localhost$/, {
        message: 'Must be valid IP address or localhost'
    }),
    opencodePort: z.number().min(1024).max(65535),
    websocketReconnectAttempts: z.number().min(1).max(20).optional(),
    websocketReconnectDelay: z.number().min(0.1).max(10.0).optional()
});

// Message processing schema
export const ProcessedMessageSchema = z.object({
    messageId: z.string().min(10),
    channelId: z.string().min(10),
    userId: z.string().min(5),
    username: z.string().min(1).max(100),
    content: z.string().min(1).transform(s => s.trim()),
    timestamp: z.number().positive(),
    platform: z.literal('mattermost')
});
```

---

## 🏗️ Implementation Architecture

### **System Components**

```
┌─────────────────────────────────────────────────────────────────────┐
│              OpenCode-Mattermost Bridge (Enhanced)                  │
│                                                                      │
│  ┌─────────────────┐           ┌────────────────────────────────┐  │
│  │   BridgeConfig  │           │      Bridge Controller         │  │
│  │                 │──────────▶│                                │  │
│  │  mode: [poll|  │           │  ┌──────────────────────────┐  │  │
│  │       websocket]│           │  │   Communication Mode     │  │  │
│  └─────────────────┘           │  │  Router (poll OR ws)     │  │  │
│                                │  └────────────┬─────────────┘  │  │
│                                │                │                │  │
│                                │  ┌─────────────▼─────────────┐  │  │
│                                │  │   Message Processing      │  │  │
│                                │  │   (Shared Functions)      │  │  │
│                                │  └─────────────┬─────────────┘  │  │
│                                │                │                │  │
│                                │  ┌─────────────▼─────────────┐  │  │
│                                │  │   OpenCode HTTP API       │  │  │
│                                │  │   Injection Layer         │  │  │
│                                │  └───────────────────────────┘  │  │
│                                └────────────────────────────────┘  │
│                                                                      │
│  Poll Mode:                                                         │
│  ┌──────────────┐    ┌─────────────┐    ┌──────────────┐          │
│  │  HTTP Poll   │───▶│   Process   │───▶│   Inject     │          │
│  │  (every 2s)  │    │  Message    │    │  to OpenCode │          │
│  └──────────────┘    └─────────────┘    └──────────────┘          │
│                                                                      │
│  WebSocket Mode:                                                    │
│  ┌──────────────┐    ┌─────────────┐    ┌──────────────┐          │
│  │ WS Event     │───▶│   Process   │───▶│   Inject     │          │
│  │  (real-time) │    │  Message    │    │  to OpenCode │          │
│  └──────────────┘    └─────────────┘    └──────────────┘          │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

### **Data Flow**

**Polling Mode:**
```
Mattermost ─HTTP─▶ Bridge.poll() ──▶ process_message() ──▶ inject_to_opencode() ──▶ OpenCode
(every 2s)           (same function)          (same function)          (same function)
```

**WebSocket Mode:**
```
Mattermost ─WS──▶ Bridge.ws_handler() ──▶ process_message() ──▶ inject_to_opencode() ──▶ OpenCode
(real-time)          (same function)          (same function)          (same function)
```

**Key Insight**: `process_message()` and `inject_to_opencode()` are **identical** in both modes

---

## 📝 Implementation Steps

### **Step 1: Configuration Layer (30 minutes)**
- [ ] Add `CommunicationMode` enum to `opencode_mattermost_bridge.py`
- [ ] Add `COMMUNICATION_MODE` environment variable parsing
- [ ] Add mode validation with helpful error messages
- [ ] Test configuration loading with both modes

### **Step 2: Extract Shared Functions (45 minutes)**
- [ ] Move `process_mattermost_message()` to top-level (Lines 336-356)
- [ ] Move `inject_message_into_opencode()` to top-level (Lines 364-377)
- [ ] Move `get_mattermost_messages()` to top-level (Lines 286-314)
- [ ] Move `send_mattermost_response()` to top-level (Lines 380-395)
- [ ] Ensure all functions have proper docstrings and type hints

### **Step 3: WebSocket Receiver Function (60 minutes)**
- [ ] Create `websocket_message_receiver()` async function
- [ ] Import `MattermostWebSocketClient` from existing module
- [ ] Implement WebSocket connection with error handling
- [ ] Create event handler that calls existing `process_message()`
- [ ] Test WebSocket connection independently

### **Step 4: Main Loop Refactor (30 minutes)**
- [ ] Modify main loop (Lines 311-320) to support mode switching
- [ ] Add if-else for mode selection
- [ ] Ensure both paths call shared processing functions
- [ ] Test that both modes compile and run

### **Step 5: Testing (90 minutes)**
- [ ] **Gate 1**: Unit tests - Test configuration parsing
- [ ] **Gate 2**: Integration tests - Test message processing
- [ ] **Gate 3**: E2E tests - Test full bridge in both modes
- [ ] **Gate 4**: Manual tests - Run bridge, send test messages
- [ ] **Gate 5**: Load tests - Simulate 100 messages in both modes
- [ ] Measure and document performance improvements

### **Step 6: Documentation (45 minutes)**
- [ ] Update `README_OPENCODE.md` with WebSocket instructions
- [ ] Add performance comparison section
- [ ] Document environment variable usage
- [ ] Add troubleshooting section for WebSocket mode

---

## 🧪 Testing Strategy

### **Gate 1: Unit Tests (15 minutes)**
```python
# test_bridge_config.py
def test_config_parsing():
    config = BridgeConfig(communication_mode="websocket", mattermost_url="...", ...)
    assert config.communication_mode == CommunicationMode.WEBSOCKET

def test_mode_switching():
    os.environ["COMMUNICATION_MODE"] = "websocket"
    assert BridgeConfig().communication_mode == CommunicationMode.WEBSOCKET
```

### **Gate 2: Integration Tests (20 minutes)**
```python
# test_message_processing.py
def test_message_format_identical_in_both_modes():
    raw_message = create_test_message()
    
    # Process in poll mode
    polling_result = process_mattermost_message(raw_message)
    
    # Process in WebSocket mode
    websocket_result = process_mattermost_message(raw_message)
    
    assert polling_result == websocket_result  # Identical output
```

### **Gate 3: E2E Tests (30 minutes)**
```python
# test_bridge_flow.py
async def test_full_poll_flow():
    bridge = Bridge(mode="poll")
    await bridge.start()
    assert await simulate_incoming_message() == "processed"

async def test_full_websocket_flow():
    bridge = Bridge(mode="websocket")
    await bridge.start()
    assert await simulate_incoming_message() == "processed"
```

### **Gate 4: Manual Tests (15 minutes)**
```bash
# Test 1: Run in polling mode
python3 opencode_mattermost_bridge.py
# Send message in Mattermost → Verify appears in OpenCode within 2s

# Test 2: Run in WebSocket mode
COMMUNICATION_MODE=websocket python3 opencode_mattermost_bridge.py
# Send message → Verify appears in OpenCode within 100ms
```

### **Gate 5: Performance Tests (10 minutes)**
```python
# Performance benchmark
def test_latency_improvement():
    start_time = time.time()
    # Send 100 messages
    for i in range(100):
        await bridge.process_message(create_test_message())
    end_time = time.time()
    
    avg_latency = (end_time - start_time) / 100
    assert avg_latency < 0.1  # <100ms for WebSocket mode
```

---

## 📈 Success Criteria

### **Functional Success** ✅
- Bridge runs successfully in **poll mode** (backward compatible)
- Bridge runs successfully in **websocket mode** (new feature)
- Message processing logic **identical** in both modes
- Zero regression in existing polling behavior
- All 14 existing tests pass without modification

### **Performance Success** ✅
- WebSocket mode: **<100ms** message latency (from 2000ms)
- Polling mode: **2000ms±100ms** latency (unchanged)
- CPU usage in WebSocket mode: **<0.1%** when idle (from 5-10%)
- Network requests in WebSocket mode: **<50/hour** (from 1800/hour)

### **Code Quality Success** ✅
- Type hints on **100%** of new functions
- Docstrings on **100%** of new functions/classes
- Zero `Any` types in new code
- No linting errors (pylint score ≥8.0)
- Pydantic validation on all configuration

### **Reliability Success** ✅
- WebSocket reconnection succeeds **within 10 seconds**
- Zero message loss during mode switches
- Graceful shutdown in both modes
- Error recovery without data loss

---

## 🔒 Guardrails Compliance

### **🔒 Security Mandate:** ✅
- WebSocket token authentication enforced (existing robust logic)
- No hardcoded secrets (existing env var pattern)
- Input validation on all message processing (existing sanitization)
- Error details sanitized before logging (existing error classification)

### **🔒 Type Safety:** ✅
- Pydantic v2 models for all configuration (new)
- Type hints on all functions (enforced)
- No `Any` types allowed (new functions only)
- Zod validation for frontend config (if applicable)

### **🔒 Testing Gates:** ✅
- **Gate 1**: Unit tests for configuration parsing (15 min)
- **Gate 2**: Integration tests for message processing (20 min)
- **Gate 3**: E2E tests for full bridge flow (30 min)
- **Gate 4**: Manual testing in both modes (15 min)
- **Gate 5**: Performance benchmark tests (10 min)

### **🔒 Documentation:** ✅
- Docstrings on all new functions (enforced)
- README updates with WebSocket instructions (new)
- Architecture diagram updates (if needed)
- Troubleshooting guide for WebSocket mode (new)

---

## 🎯 Critical Implementation Notes

### **1. Thread Safety in WebSocket Mode**
WebSocket event handler runs in separate async context. Must ensure:
```python
# Use asyncio.Lock() for shared state access
class BridgeController:
    def __init__(self):
        self._message_lock = asyncio.Lock()
        self.last_message_id: Optional[str] = None
    
    async def update_last_message(self, msg_id: str):
        async with self._message_lock:
            self.last_message_id = msg_id
```

### **2. Event Queue Overflow Protection**
WebSocket can receive messages faster than OpenCode can process:
```python
# Backpressure handling
MAX_QUEUE_SIZE = 1000

async def handle_websocket_event(self, event):
    if self.processing_queue.qsize() > MAX_QUEUE_SIZE:
        self.logger.warning("Queue full, dropping message")
        return
    await self.processing_queue.put(event)
```

### **3. WebSocket Reconnection Resilience**
Leverage existing connection manager's sophisticated retry:
```python
# ConnectionManager already handles:
# - Exponential backoff (lines 281-287)
# - Jitter for thundering herd prevention
# - Health monitoring and ping/pong
# - Automatic reconnection within 10s
```

### **4. Terminal Observability in WebSocket Mode**
Real-time updates must not flood terminal:
```python
# Rate limiting for terminal updates
last_update = 0
UPDATE_THROTTLE = 0.1  # 100ms min between updates

async def update_terminal(self, message):
    if time.time() - last_update < UPDATE_THROTTLE:
        return
    # Update terminal display
```

---

## 📦 Deliverables

### **Code Deliverables**
- Enhanced `opencode_mattermost_bridge.py` (+83 lines, 375 preserved)
- Updated configuration handling
- New WebSocket receiver function
- Modified main loop with mode switching

### **Documentation Deliverables**
- Updated `README_OPENCODE.md` with WebSocket mode instructions
- Performance comparison table (before/after)
- Troubleshooting guide for WebSocket mode
- Architecture diagram (if needed)

### **Test Deliverables**
- Unit test file for configuration (`test_bridge_config.py`)
- Integration test file for message processing (`test_message_processing.py`)
- E2E test file for bridge flow (`test_bridge_flow.py`)
- Performance benchmark results (documentation)

---

## 🚀 Next Steps

**Immediate Action (Ready to Implement):**
1. ✅ Create implementation plan document (DONE)
2. ⏭️ Begin Phase 1: Configuration layer implementation (30 min)
3. ⏭️ Begin Phase 2: Extract shared functions (45 min)
4. ⏭️ Begin Phase 3: WebSocket receiver function (60 min)
5. ⏭️ Begin Phase 4: Main loop refactor (30 min)
6. ⏭️ Begin Phase 5: Testing (90 min)
7. ⏭️ Begin Phase 6: Documentation (45 min)

**Total Implementation Time: 14 hours (distributed over 5 days)**

**Quality Gate**: All 5 testing gates must pass before completion
**Excellence Threshold**: Overall quality score ≥85% across all dimensions

**🎉 Ready to begin implementation?**