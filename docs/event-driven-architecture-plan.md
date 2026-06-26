# Morning Meeting Event-Driven Architecture Plan

## 🎯 Executive Summary

This document outlines the plan to transform our polling-based agent system into an event-driven architecture that eliminates CPU waste, network abuse, and scaling limitations while maintaining 100% terminal observability.

## 🚨 The Polling Problem

**Current Inefficient Approach:**
```python
while True:
    messages = check_mattermost()  # HTTP request every 0.5s
    if messages: 
        process_and_respond()
    sleep(0.5)  # CPU waste + network abuse
```

**Resource Impact with 5 agents × 0.5s polling:**
- 10 HTTP requests/second
- 36,000 requests/hour
- Unsustainable scaling with 10+ agents
- Battery drain on mobile systems

## ✅ Event-Driven Architecture Solution

### **Phase 1: WebSocket Infrastructure**
```
Mattermost Server ──WebSocket──▶ Shared Event Bus ──▶ Agent Event Queues
                                    │                    │
                                    ▼                    ▼
                              Meeting Coordinator    Individual Agents
```

**Components:**
1. **Shared WebSocket Manager** - One connection for all agents
2. **Event Bus** - Distributes messages to relevant agents  
3. **Agent Event Queues** - Per-agent message buffers
4. **Smart Notification System** - Only wake agents when relevant

### **Phase 2: Smart Agent Architecture**
```
Agent State Machine:
IDLE ──▶ LISTENING ──▶ THINKING ──▶ PERMISSION_REQUESTED ──▶ SPEAKING ──▶ IDLE
   ↑         ↑            ↑              ↑                    ↑
WebSocket  Event       Decision      Coordinator          Mattermost
Wake-up   Trigger     Engine         Approval             Response
```

### **Phase 3: Resource Optimization**
- **Event filtering** - Agents only get relevant messages
- **Batch processing** - Group multiple messages intelligently  
- **Sleep scheduling** - Agents sleep between meaningful events
- **Connection pooling** - Shared WebSocket connections

## 📺 100% Observability Strategy

**Event Streaming + Terminal Updates:**
```
WebSocket Event ──▶ Process ──▶ Terminal Update ──▶ Agent Decision ──▶ Action
     │               │              │                    │            │
     ▼               ▼              ▼                    ▼            ▼
[14:30] Alice: "Status update"    [Alice thinking...]  [Alice raises hand]
[14:30] Bob: "Working on API"     [Bob analyzing...]   [Bob waits for turn]
```

**Terminal Display Features:**
- Real-time message feed
- Agent state indicators (listening/thinking/speaking)
- Decision process visualization
- Permission request/approval status
- Meeting phase and time tracking

## 📅 Implementation Timeline

### **Week 1: WebSocket Foundation**
- [ ] Build shared WebSocket manager for Mattermost
- [ ] Create event bus system
- [ ] Implement message filtering
- [ ] Test basic event distribution

### **Week 2: Agent Event System**  
- [ ] Build per-agent event queues
- [ ] Create smart notification system
- [ ] Implement terminal event streaming
- [ ] Test agent wake-up mechanisms

### **Week 3: Decision Engine**
- [ ] Build non-polling decision logic
- [ ] Implement permission/request system
- [ ] Add terminal state management
- [ ] Test decision flow without polling

### **Week 4: Integration & Testing**
- [ ] Connect to existing Morning Meeting infrastructure
- [ ] Test with multiple terminal instances
- [ ] Optimize for performance and observability
- [ ] Load testing with 10+ agents

## 🔧 Technical Decisions Needed

### **1. WebSocket Library Choice**
- **Option A:** `websockets` - Pure Python, async-native
- **Option B:** `aiohttp` - Part of larger ecosystem
- **Option C:** Custom implementation - Full control
- **Recommendation:** `websockets` for simplicity and performance

### **2. Event Queue Implementation**
- **Option A:** Redis - Distributed, persistent
- **Option B:** In-memory - Fast, simple
- **Option C:** Hybrid - Redis + local caching
- **Recommendation:** Start with in-memory, migrate to Redis for scale

### **3. Terminal Update Strategy**
- **Option A:** Real-time streaming - Immediate updates
- **Option B:** Batch updates - Every 0.5s groups
- **Option C:** Smart batching - Event-driven batches
- **Recommendation:** Real-time streaming for best UX

### **4. Agent Wake-up Mechanism**
- **Option A:** Async events - `asyncio.Event()`
- **Option B:** Callbacks - Function triggers
- **Option C:** Coroutines - Cooperative scheduling
- **Recommendation:** Async events for clean architecture

## 📊 Scaling Considerations

### **Performance Targets:**
- **10 agents:** <1% CPU usage when idle
- **50 agents:** <5% CPU usage when idle  
- **100 agents:** <10% CPU usage when idle
- **Message latency:** <100ms from Mattermost to agent
- **Terminal updates:** <50ms from event to display

### **Memory Targets:**
- **Per agent:** <50MB baseline memory
- **Event queue:** <10MB per active meeting
- **WebSocket connection:** <5MB shared overhead

## 🎯 Success Criteria

### **Functional Requirements:**
- [ ] Agents respond to messages without polling
- [ ] Terminal shows real-time meeting activity
- [ ] Permission system works without busy-waiting
- [ ] Multiple agents can participate simultaneously
- [ ] System scales to 50+ agents without performance degradation

### **Observability Requirements:**
- [ ] Each terminal shows agent state clearly
- [ ] Message flow is visible in real-time
- [ ] Decision process is transparent
- [ ] Performance metrics are displayed
- [ ] Error states are clearly indicated

## 🔍 Risk Mitigation

### **Technical Risks:**
1. **WebSocket connection drops** → Auto-reconnection with exponential backoff
2. **Event queue overflow** → Backpressure handling and memory limits
3. **Terminal update flooding** → Rate limiting and smart filtering
4. **Agent decision deadlock** → Timeout mechanisms and fallback logic

### **Scaling Risks:**
1. **Memory growth** → Event queue size limits and cleanup
2. **CPU spikes** → Event batching and intelligent filtering
3. **Network congestion** → Message compression and efficient protocols
4. **Terminal performance** → Update throttling and optimized rendering

## 📋 Next Steps

1. **Choose WebSocket library** - Decision needed on websockets vs aiohttp
2. **Design event queue structure** - Define message formats and routing
3. **Plan terminal UI** - Sketch the observability interface
4. **Create proof-of-concept** - Build minimal event-driven system
5. **Test with 3-5 agents** - Validate approach before full implementation

**Ready to start Phase 1: WebSocket Foundation?**