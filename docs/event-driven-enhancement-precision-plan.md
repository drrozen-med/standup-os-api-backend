# Morning Meeting Event-Driven Architecture - Precision Enhancement Plan

## 🔬 Forensic Audit Summary

**Status**: Existing infrastructure provides SOLID foundation - 70% of required functionality already exists
**Gap**: Agent orchestration layer missing on top of robust WebSocket/event infrastructure
**Approach**: Enhance existing systems rather than rebuild

---

## ✅ EXISTING INFRASTRUCTURE (Keep/Reuse)

### 1. WebSocket Foundation - PRODUCTION READY
**File**: `/${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service/chat_backend/websocket_client.py`

**Reusable Components:**
- **ConnectionManager** (Lines 173-326): Sophisticated retry with exponential backoff
- **Health Monitoring** (Lines 217-304): Multi-check health system with ping validation
- **Error Classification** (Lines 223-263): Comprehensive error type detection
- **Authentication Flow** (Lines 132-179): Robust token-based auth with validation

**Key Strengths:**
```python
# Lines 281-287: Advanced retry logic with jitter
base_delay = self.base_delay  # 0.5s
jitter_factor = 0.1  # 10% jitter prevents thundering herd
delay = base_delay * (2 ** (attempt - 1))
delay_with_jitter = delay + (delay * jitter_factor * random.random())
```

### 2. Event System - WELL ARCHITECTED
**File**: `/${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service/chat_backend/message_router.py`

**Reusable Components:**
- **Message Type System** (Lines 34-48): ENUM-based message classification
- **Event Dispatch** (Lines 237-262): Exception-isolated handler execution
- **Platform Abstraction** (Lines 29-91): Unified PlatformMessage format
- **Handler Registration** (Lines 93-178): Type-specific handler management

**Platform Integration:**
```python
# Lines 215-218: Platform-agnostic event processing
if event_type != "posted":
    self.logger.debug("Ignoring non-post event", event_type=event_type)
    return  # Filters non-message events efficiently
```

### 3. Toolbelt Infrastructure - COMPREHENSIVE
**File**: `/${STANDUP_OS_ROOT:-/opt/standup-os}/services/13-morning-meeting-service/morning_meeting_toolbelt.py`

**Reusable Components:**
- **Communication Methods** (Lines 157-241): Public/private/background messaging
- **State Management** (Lines 258-332): PostgreSQL integration with retry logic
- **Specialist Integration** (Lines 335-372): Kahneman/Ariely consultant access
- **Async Architecture** (Lines 41-89): Proper async/await patterns throughout

**Type Safety:**
```python
# Lines 258-264: Strong typing with Pydantic
async def load_state(self, meeting_id: str) -> Optional[MeetingState]:
    state = await self.state_store.load_state(meeting_id)
    return state  # Returns typed MeetingState object
```

---

## ❌ MISSING COMPONENTS (Must Build)

### 1. Agent Event Subscription System
**Current Gap**: WebSocket broadcasts to ALL handlers, no per-agent filtering

**Required Enhancement**:
```python
# NEW: Per-agent event subscription
class AgentEventSubscription:
    def __init__(self, agent_id: str, event_types: List[str]):
        self.agent_id = agent_id
        self.event_types = event_types  # ["public", "private", "mention"]
        self.callback_queue = asyncio.Queue(maxsize=100)
    
    async def should_receive_event(self, event: dict) -> bool:
        # Filter logic based on agent preferences and meeting context
        return self._is_relevant_to_agent(event) and self._is_agent_turn(event)
```

### 2. Terminal Real-Time Event Display
**Current Gap**: No terminal-native event visualization

**Required Enhancement**:
```python
# NEW: Terminal event streaming
class TerminalEventStreamer:
    def __init__(self, terminal_id: str):
        self.terminal_id = terminal_id
        self.event_buffer = deque(maxlen=1000)
        self.render_lock = asyncio.Lock()
    
    async def stream_event(self, event: dict, agent_state: str):
        # Real-time terminal updates without polling
        formatted = self._format_for_terminal(event, agent_state)
        await self._update_terminal_display(formatted)
```

### 3. Agent State Coordination
**Current Gap**: No agent state machine or permission system

**Required Enhancement**:
```python
# NEW: Agent state coordination
class AgentStateCoordinator:
    def __init__(self, meeting_id: str):
        self.meeting_id = meeting_id
        self.agent_states = {}  # {agent_id: AgentState}
        self.permission_queue = asyncio.Queue()
        self.speaker_selection = DynamicQueueScheduling()
    
    async def request_speaking_permission(self, agent_id: str) -> bool:
        # Add to queue, wait for turn, return permission status
        await self.permission_queue.put(agent_id)
        return await self._wait_for_permission_grant(agent_id)
```

---

## 🔧 SPECIFIC ENHANCEMENT REQUIREMENTS

### 1. WebSocket Event Filtering (Priority: CRITICAL)

**Current Code** (Lines 250-261 in websocket_client.py):
```python
# PROBLEM: All handlers receive all events
for handler in self.message_handlers:
    try:
        await handler(event)  # Every agent gets every message
    except Exception as e:
        self.logger.error("Handler error", error=str(e))
```

**Required Enhancement**:
```python
# SOLUTION: Agent-specific event filtering
async def _dispatch_event(self, event: dict) -> None:
    # Filter events based on agent subscriptions
    relevant_handlers = [
        handler for handler in self.message_handlers 
        if self._should_agent_receive_event(handler.agent_id, event)
    ]
    
    # Execute only relevant handlers in parallel
    if relevant_handlers:
        await asyncio.gather(*[self._safe_execute_handler(h, event) for h in relevant_handlers])
```

### 2. Parallel Handler Execution (Priority: HIGH)

**Current Performance Issue** (Lines 372-383 in message_router.py):
```python
# PROBLEM: Sequential execution blocks other agents
for cb in self.message_callbacks:
    result = cb(unified)
    if asyncio.iscoroutine(result):
        await result  # ❌ Sequential, blocks other agents
```

**Required Enhancement**:
```python
# SOLUTION: Parallel execution with exception isolation
results = await asyncio.gather(
    *[self._safe_execute_callback(cb, unified) for cb in self.message_callbacks],
    return_exceptions=True
)
# Process results, handle exceptions gracefully
```

### 3. Terminal Event Streaming (Priority: HIGH)

**Required Implementation**:
```python
# NEW: Terminal-native event display
class TerminalMeetingDisplay:
    def __init__(self, meeting_id: str, terminal_id: str):
        self.meeting_id = meeting_id
        self.terminal_id = terminal_id
        self.display_buffer = deque(maxlen=50)
        self.agent_status = {}  # {agent_id: current_state}
        
    async def update_display(self, event: dict, agent_states: dict):
        # Format: [HH:MM:SS] AgentName: [STATE] Message
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted_lines = self._format_event_lines(event, agent_states, timestamp)
        
        # Atomic terminal update without flickering
        async with self.display_lock:
            await self._atomic_terminal_update(formatted_lines)
```

### 4. Agent Wake-up Mechanism (Priority: CRITICAL)

**Required Implementation**:
```python
# NEW: Event-driven agent wake-up
class AgentEventWakeUp:
    def __init__(self, agent_id: str):
        self.agent_id = agent_id
        self.wake_up_event = asyncio.Event()
        self.sleep_until = None
        
    async def wait_for_relevant_event(self, timeout: float = 30.0) -> Optional[dict]:
        """Wait for event relevant to this agent without polling"""
        try:
            await asyncio.wait_for(self.wake_up_event.wait(), timeout=timeout)
            self.wake_up_event.clear()
            return self.last_relevant_event
        except asyncio.TimeoutError:
            return None  # Agent can continue sleeping
    
    def wake_up_for_event(self, event: dict) -> None:
        """Wake up agent for specific event"""
        if self._is_event_relevant_to_agent(event):
            self.last_relevant_event = event
            self.wake_up_event.set()  # Wake up the agent
```

---

## 📊 PERFORMANCE TARGETS

### **Resource Efficiency**
- **CPU Usage**: <1% when agents idle (vs 100% with polling)
- **Network Requests**: <100 requests/hour for 5 agents (vs 36,000 with polling)
- **Memory per Agent**: <50MB baseline (vs 200MB with polling)
- **Message Latency**: <100ms from Mattermost to agent decision

### **Scaling Targets**
- **10 Agents**: <2% CPU total usage when idle
- **50 Agents**: <5% CPU total usage when idle
- **100 Agents**: <10% CPU total usage when idle
- **Terminal Updates**: <50ms from event to display

### **Reliability Targets**
- **WebSocket Uptime**: 99.9% connection stability
- **Event Delivery**: 99.5% successful event routing
- **Agent Wake-up**: 99% successful event-driven wake-ups
- **Error Recovery**: Automatic recovery within 30 seconds

---

## 🛡️ Guardrails & Safety Mechanisms

### **1. Resource Limits**
```python
# Memory protection
MAX_EVENT_QUEUE_SIZE = 1000  # Per agent
MAX_TERMINAL_BUFFER = 500    # Display history
MAX_WEBSOCKET_MESSAGE_SIZE = 10 * 1024 * 1024  # 10MB

# CPU protection
MAX_PARALLEL_HANDLERS = 10   # Prevent thread explosion
MAX_TERMINAL_UPDATES_PER_SEC = 10  # Prevent display flooding
```

### **2. Error Isolation**
```python
# Handler exception isolation
async def _safe_execute_handler(self, handler, event):
    try:
        return await handler(event)
    except Exception as e:
        self.logger.error("Handler failed safely", handler=handler.__name__, error=str(e))
        return None  # Don't crash other handlers
```

### **3. Backpressure Handling**
```python
# Queue overflow protection
if self.event_queue.qsize() > MAX_EVENT_QUEUE_SIZE * 0.8:
    self.logger.warning("Event queue approaching capacity", current_size=self.event_queue.qsize())
    await self._implement_backpressure()
```

### **4. Health Monitoring**
```python
# Continuous health checks
class SystemHealthMonitor:
    async def check_system_health(self) -> dict:
        return {
            "websocket_connected": self.websocket.is_connected(),
            "event_queue_depth": self.event_queue.qsize(),
            "terminal_responsive": await self._test_terminal_response(),
            "memory_usage": psutil.virtual_memory().percent,
            "cpu_usage": psutil.cpu_percent(interval=1)
        }
```

---

## 🧪 Testing Strategy

### **Unit Testing Requirements**
```python
# Test event filtering accuracy
def test_event_filtering_accuracy():
    agent_alice = AgentEventSubscription("alice", ["public", "mention"])
    event_public = {"type": "public", "content": "Hello team"}
    event_private = {"type": "private", "content": "Secret message"}
    
    assert agent_alice.should_receive_event(event_public) is True
    assert agent_alice.should_receive_event(event_private) is False

# Test parallel execution safety
def test_parallel_handler_execution():
    handlers = [failing_handler, slow_handler, successful_handler]
    results = await execute_handlers_parallel(handlers, test_event)
    
    assert results[0] is None  # Failed handler returns None
    assert results[1] is not None  # Slow handler succeeds
    assert results[2] is not None  # Successful handler succeeds
```

### **Integration Testing**
```python
# Test full event flow
async def test_full_event_flow():
    # 1. Mattermost sends message
    # 2. WebSocket receives message
    # 3. Event gets filtered for relevant agents
    # 4. Agents receive wake-up calls
    # 5. Terminal updates display
    # 6. Agents process and respond
    
    start_time = time.time()
    # ... full flow test ...
    end_time = time.time()
    
    assert (end_time - start_time) < 0.1  # <100ms full flow
```

### **Load Testing**
```python
# Test with 50+ agents
async def test_high_agent_load():
    agents = [create_test_agent(f"agent_{i}") for i in range(50)]
    
    # Simulate 1000 messages over 1 hour
    messages = generate_test_messages(1000)
    
    cpu_usage_before = psutil.cpu_percent()
    await simulate_message_load(messages, agents)
    cpu_usage_after = psutil.cpu_percent()
    
    assert cpu_usage_after < 5.0  # <5% CPU with 50 idle agents
```

---

## 📋 Implementation Checklist

### **Week 1: WebSocket Enhancement**
- [ ] Implement agent-specific event filtering in `_dispatch_event`
- [ ] Add parallel handler execution with `asyncio.gather`
- [ ] Build connection pooling for multiple WebSocket endpoints
- [ ] Add message batching for outbound messages
- [ ] Test with 5 agents, measure performance improvements

### **Week 2: Agent Event System**
- [ ] Build `AgentEventSubscription` class with filtering logic
- [ ] Implement `AgentEventWakeUp` with `asyncio.Event()` pattern
- [ ] Create event queue management with backpressure handling
- [ ] Add health monitoring with resource usage tracking
- [ ] Test agent wake-up efficiency vs polling

### **Week 3: Terminal Integration**
- [ ] Build `TerminalEventStreamer` with atomic updates
- [ ] Implement `TerminalMeetingDisplay` with real-time formatting
- [ ] Add terminal event streaming without flickering
- [ ] Create terminal state management for agent status
- [ ] Test terminal performance with rapid updates

### **Week 4: Integration & Testing**
- [ ] Connect enhanced WebSocket to existing Morning Meeting system
- [ ] Test with multiple OpenCode terminal instances
- [ ] Load test with 10+ agents simultaneously
- [ ] Measure performance vs original polling system
- [ ] Document final performance metrics

---

## 🎯 Success Criteria

### **Functional Success:**
- [ ] Agents respond to messages without any polling loops
- [ ] Terminal displays real-time meeting activity without lag
- [ ] Permission system works with event-driven coordination
- [ ] Multiple agents can participate simultaneously without conflicts
- [ ] System maintains 99%+ uptime with automatic recovery

### **Performance Success:**
- [ ] CPU usage <1% when agents are idle (vs 100% with polling)
- [ ] Network requests <100/hour for 5 agents (vs 36,000 with polling)
- [ ] Message latency <100ms from Mattermost to agent response
- [ ] Terminal updates <50ms from event to display
- [ ] Memory usage <50MB per idle agent (vs 200MB with polling)

### **Observability Success:**
- [ ] Each terminal shows clear agent state and activity
- [ ] Message flow is visible in real-time without overwhelming output
- [ ] Decision process is transparent and understandable
- [ ] Performance metrics are continuously visible
- [ ] Error states are clearly indicated with recovery suggestions

**Ready to implement the event-driven enhancement on top of our solid foundation?**