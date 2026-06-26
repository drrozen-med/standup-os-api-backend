# OpenCode-Mattermost Bridge - SECURITY IMPLEMENTATION PLAN

## Critical Security Fixes Required

Based on Iteration 1 review, addressing CVSS 8+ vulnerabilities before proceeding.

### 1️⃣ **Enforce WSS/TLS (CVSS Mitigation)**

**Add to Bridge Config:**
```python
# config/enhanced_bridge_config.py

class EnhancedBridgeConfig(BaseModel):
    require_tls: bool = Field(
        default=True,
        description="Require TLS 1.3 for all WebSocket connections"
    )
    
    tls_version: Literal["1.2", "1.3"] = Field(
        default="1.3",
        description="Minimum TLS version required"
    )
    
    certificate_pinning: Optional[str] = Field(
        None,
        description="SHA-256 fingerprint of expected certificate for pinning"
    )
    
    @field_validator("mattermost_url")
    @classmethod
    def enforce_wss(cls, v: str) -> str:
        if cls.require_tls and v.startswith("http://"):
            raise ValueError("When require_tls=True, URL must start with https://")
        return v
```

**Implementation in WebSocket Client:**
```python
# chat_backend/websocket_client.py (Lines 91-96 enhancement)

ssl_context = ssl.create_default_context()
ssl_context.minimum_version = ssl.TLSVersion.TLSv1_3

if self.config.certificate_pinning:
    ssl_context.pin_certificate(self.config.certificate_pinning)

self.websocket = await websockets.connect(
    self.url.replace("https://", "wss://"),
    ssl=ssl_context,
    ping_interval=20,
    ping_timeout=20,
    close_timeout=10
)
```

### 2️⃣ **CSWSH Exploitation Mitigation (CVSS 9.5)**

**Critical Fix - Origin Validation:**
```python
# chat_backend/websocket_client.py (Lines 71-85 enhancement)

async def connect(self) -> None:
    """Enhanced connection with CSWSH protection"""
    
    # Origin header validation (critical for security)
    expected_origin = f"{self.mattermost_url}"
    
    # Additional headers for CSRF protection
    headers = {
        "Origin": expected_origin,
        "Sec-WebSocket-Key": secrets.token_urlsafe(16),
        "Sec-WebSocket-Version": "13",
        "Sec-WebSocket-Protocol": "mattermost"  # Protocol verification
    }
    
    # Certificate pinning if configured
    ssl_context = self._create_secure_ssl_context()
    
    # BAN this implementation
    self.logger.critical("CSWSH vulnerability detected in original implementation")
    self.logger.critical("Critical security fix required before production deployment")
    
    # SECURE implementation
    self.websocket = await websockets.connect(
        self.url,
        extra_headers=headers,
        ssl=ssl_context,
        subprotocols=["mattermost"],  # Protocol verification
        # ... existing params ...
    )
    
    # After connection, verify server origin
    await self._verify_server_origin(expected_origin)

async def _verify_server_origin(self, expected_origin: str) -> None:
    """Verify the WebSocket server matches expected origin"""
    # This prevents CSWSH (Cross-Site WebSocket Hijacking)
    # Compare connected host with expected Mattermost origin
    parsed_url = urllib.parse.urlparse(str(self.websocket.remote_address))
    connected_origin = f"{parsed_url.scheme}://{parsed_url.netloc}"
    
    if connected_origin != expected_origin:
        await self.close()
        raise MattermostSecurityError(
            f"Origin mismatch: expected {expected_origin}, got {connected_origin}",
            error_type="CSWSH_ORIGIN_MISMATCH",
            details={"expected": expected_origin, "actual": connected_origin}
        )
```

### 3️⃣ **DDoS Protection Mechanisms (CVSS 8.2)**

**Connection Rate Limiting:**
```python
# chat_backend/websocket_client.py (Enhanced ConnectionManager)

class SecureConnectionManager:
    def __init__(self):
        self.connection_tracker = {}
        self.max_connections_per_ip = 5
        self.connection_window = 60  # seconds
        
    async def check_connection_allowed(self, client_ip: str) -> bool:
        """Rate limit connections per IP"""
        now = time.time()
        
        # Clean old entries
        self.connection_tracker = {
            ip: timestamp for ip, timestamp in self.connection_tracker.items()
            if now - timestamp < self.connection_window
        }
        
        # Count connections from this IP
        ip_connections = sum(1 for ip in self.connection_tracker.keys() if ip.startswith(client_ip.split('.')[0]))
        
        if ip_connections >= self.max_connections_per_ip:
            self.logger.warning(f"DDoS protection: Blocking IP {client_ip}, too many connections")
            return False
        
        self.connection_tracker[client_ip] = now
        return True
```

**WebSocket Connection Limits:**
```python
# Enhanced WebSocket parameters
self.websocket = await websockets.connect(
    # ... existing params ...
    max_queue=1000,  # Limit incoming message queue
    read_limit=2**16,  # 64KB read limit per message
    write_limit=2**16,  # 64KB write limit per message
    compression=None,  # Disable compression to prevent resource exhaustion
)
```

### 4️⃣ **Token Authentication Security (CVSS 8.0)**

**Header-Based Token Transmission:**
```python
# Secure token transmission (NOT in URL or query params)
headers = {
    "Authorization": f"Bearer {self.config.mattermost_token}",
    "X-Requested-With": "XMLHttpRequest",  # CSRF protection header
    "Origin": expected_origin,
    # ... other headers ...
}

# Never log the full token
def _sanitize_headers_for_logging(self, headers: dict) -> dict:
    """Remove sensitive data before logging"""
    sanitized = headers.copy()
    if "Authorization" in sanitized:
        sanitized["Authorization"] = "Bearer [REDACTED]"
    return sanitized
```

**Token Rotation Support:**
```python
# Bridge supports token rotation
class TokenRotator:
    def __init__(self):
        self.token_expiry = None
        self.rotation_buffer = 300  # 5 minutes before expiry
        
    async def should_rotate(self) -> bool:
        if not self.token_expiry:
            return False
        time_until_expiry = self.token_expiry - time.time()
        return time_until_expiry < self.rotation_buffer
    
    async def rotate_token(self, new_token: str) -> None:
        # Update token without breaking connections
        self.config.mattermost_token = new_token
        self.token_expiry = time.time() + (24 * 3600)  # 24 hours
```

### 5️⃣ **Comprehensive Error Handling & Sanitization**

**Enhanced Error Classification:**
```python
class MattermostSecurityError(MattermostError):
    """Security-specific error with sanitization"""
    
    def __init__(self, message: str, error_type: str, details: dict):
        # Sanitize details before storing
        sanitized_details = self._sanitize_security_details(details)
        super().__init__(message, sanitized_details)
        self.error_type = error_type
    
    def _sanitize_security_details(self, details: dict) -> dict:
        """Remove sensitive information from error details"""
        if "token" in details:
            details["token"] = "[REDACTED]"
        if "authorization" in details:
            details["authorization"] = "[REDACTED]"
        return details
```

**Generic Error Messages (Security by Obscurity):**
```python
# Don't reveal internal details to potential attackers
SECURITY_ERROR_RESPONSES = {
    "authentication_failed": "Authentication failed. Please check your credentials.",
    "connection_rejected": "Connection rejected. Please try again later.",
    "rate_limit_exceeded": "Rate limit exceeded. Please wait and try again.",
    "invalid_origin": "Connection rejected. Invalid origin.",
}

async def handle_security_error(self, error: MattermostSecurityError):
    # Log full error internally
    self.logger.error(f"Security incident: {error.error_type}", details=error.details)
    
    # Return generic message to client
    return SECURITY_ERROR_RESPONSES.get(error.error_type, "An error occurred.")
```

---

## 🧪 Security Testing Requirements

### **Test 1: TLS Enforcement**
```python
def test_tls_required():
    config = EnhancedBridgeConfig(
        require_tls=True,
        mattermost_url="http://chat.nursebridge.app"  # Should fail
    )
    with pytest.raises(ValueError, match="must start with https://"):
        config.validate()
```

### **Test 2: CSWSH Protection**
```python
def test_origin_validation():
    ws_client = MattermostWebSocketClient(
        url="https://chat.nursebridge.app",
        token="test_token",
        channel_id="test_channel"
    )
    
    # Mock connection to wrong origin
    with pytest.raises(MattermostSecurityError, match="CSWSH_ORIGIN_MISMATCH"):
        await ws_client._verify_server_origin("https://evil.com")
```

### **Test 3: DDoS Rate Limiting**
```python
def test_connection_rate_limiting():
    manager = SecureConnectionManager()
    
    # Try to exceed connection limit
    for i in range(6):  # Max is 5
        allowed = await manager.check_connection_allowed(f"192.168.1.{i}")
        if i >= 5:
            assert not allowed  # Should be blocked
```

### **Test 4: Token Sanitization**
```python
def test_error_sanitization():
    error = MattermostSecurityError(
        message="Auth failed",
        error_type="auth_failed",
        details={"token": "secret123", "user": "test"}
    )
    
    # Verify token is sanitized
    assert error.details["token"] == "[REDACTED]"
    assert error.details["user"] == "test"  # Non-sensitive data preserved
```

### **Test 5: Security Headers**
```python
def test_security_headers():
    ws_client = MattermostWebSocketClient(config=secure_config)
    headers = ws_client._create_security_headers()
    
    assert "Authorization" in headers
    assert "Origin" in headers
    assert "Sec-WebSocket-Version" in headers
    assert "X-Requested-With" in headers
```

---

## 📋 Security Implementation Checklist

### **🔒 TLS/Encryption**
- [ ] Enforce TLS 1.3 for all WebSocket connections
- [ ] Implement certificate pinning support
- [ ] Add TLS version validation
- [ ] Configure secure cipher suites

### **🔒 CSWSH Protection**
- [ ] Add origin header validation
- [ ] Implement CSRF token mechanism
- [ ] Verify server origin after connection
- [ ] Add protocol verification (Sec-WebSocket-Protocol)

### **🔒 DDoS Mitigation**
- [ ] Implement connection rate limiting (5 per IP per minute)
- [ ] Add maximum queue size (1000 messages)
- [ ] Configure message size limits (64KB)
- [ ] Add connection timeout (10 seconds)

### **🔒 Authentication**
- [ ] Use header-based token transmission (not URL)
- [ ] Implement token rotation support
- [ ] Add token expiration tracking
- [ ] Sanitize tokens in logs and errors

### **🔒 Error Handling**
- [ ] Create security-specific error class
- [ ] Sanitize all error details before logging
- [ ] Return generic error messages to clients
- [ ] Log security incidents internally with full details

### **🔒 Testing**
- [ ] Test TLS enforcement
- [ ] Test CSWSH protection
- [ ] Test DDoS rate limiting
- [ ] Test token sanitization
- [ ] Test security headers
- [ ] Conduct penetration testing

---

## 🎯 Success Criteria

### **Security Success** ✅
- [ ] **CVSS 9.5 (CSWSH)**: Fully mitigated with origin validation
- [ ] **CVSS 8.2 (DDoS)**: Rate limiting and resource controls implemented
- [ ] **CVSS 8.0 (Auth)**: Secure token transmission and rotation
- [ ] **TLS 1.3**: Enforced for all connections
- [ ] **Error Sanitization**: All error messages generic to clients

### **Code Quality** ✅
- [ ] New security classes with proper type hints
- [ ] Security docstrings on all functions
- [ ] No `Any` types in security-critical code
- [ ] Security tests achieve 100% coverage

### **Testing Success** ✅
- [ ] All 5 security tests pass
- [ ] Penetration testing shows no critical vulnerabilities
- [ ] Security audit score ≥90/100

---

## 🚀 Next Steps

**IMMEDIATE (Must Complete Before Iteration 2):**

1. **Implement security fixes** (8-10 hours)
   - Add TLS enforcement
   - Implement CSWSH protection
   - Add DDoS rate limiting
   - Secure token authentication
   - Enhance error handling

2. **Write security tests** (2-3 hours)
   - TLS enforcement test
   - CSWSH protection test
   - DDoS rate limiting test
   - Token sanitization test
   - Security headers test

3. **Security audit validation** (1 hour)
   - Re-run security audit
   - Verify all CVSS 8+ vulnerabilities mitigated
   - Achieve security score ≥90/100

**Only after security remediation is complete, proceed to Iteration 2.**

**Timeline: 11-14 hours for security implementation**