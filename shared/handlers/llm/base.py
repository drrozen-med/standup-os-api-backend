"""
Base interface for LLM providers.

This module defines the abstract base class and response model that all LLM providers
must implement for consistent behavior across the codebase.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Dict, Any


@dataclass
class LLMResponse:
    """Standardized response from any LLM provider."""
    success: bool
    text: str = ""
    parsed_json: Optional[Dict[str, Any]] = None
    model_used: str = ""
    latency_ms: int = 0
    token_usage: Optional[Dict[str, int]] = None
    cost_usd: Optional[float] = None  # Real cost from API (OpenRouter) or calculated
    error: Optional[str] = None
    request_id: Optional[str] = None


class LLMProvider(ABC):
    """
    Abstract base class for LLM providers.
    
    All LLM providers (Gemini, OpenRouter, etc.) must implement this interface
    to ensure consistent behavior, retries, and logging across the codebase.
    """
    
    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return the name of the provider (e.g., 'gemini', 'openrouter')."""
        pass
    
    @abstractmethod
    async def generate_async(
        self,
        prompt: str,
        *,
        max_tokens: int = 1024,
        temperature: float = 0.3,
        response_mime_type: str = "application/json",
        request_id: Optional[str] = None,
    ) -> LLMResponse:
        """
        Generate a response from the LLM.
        
        Args:
            prompt: The prompt text to send to the LLM
            max_tokens: Maximum tokens in the response
            temperature: Sampling temperature (0.0 to 1.0)
            response_mime_type: Expected response format (e.g., "application/json")
            request_id: Optional request ID for logging correlation
            
        Returns:
            LLMResponse with success status, text, parsed JSON, and metadata
        """
        pass

