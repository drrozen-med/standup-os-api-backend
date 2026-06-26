"""
Configuration module for LLM services.
Handles environment variable loading and API key management.
"""

import os
import logging
from pathlib import Path
from typing import Optional, Dict, Any
from dotenv import load_dotenv

logger = logging.getLogger(__name__)


class LLMConfig:
    """
    Configuration class for the legacy OpenRouter-based LLM services.

    New providers (Moonshot, Z.AI, MiniMax, Gemini, Ollama) load their own
    env vars directly in their constructors — they do NOT depend on this class.
    Env var reference for all providers:

        OpenRouter : OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_LLM_MODEL
        Gemini     : GOOGLE_AI_STUDIO_API_KEY, GEMINI_MODEL
        Moonshot   : MOONSHOT_API_KEY, MOONSHOT_MODEL, MOONSHOT_BASE_URL
        Z.AI       : ZAI_API_KEY, ZAI_MODEL, ZAI_BASE_URL
        MiniMax    : MINIMAX_API_KEY, MINIMAX_MODEL, MINIMAX_BASE_URL
        Ollama     : OLLAMA_BASE_URL, OLLAMA_MODEL
    """

    def __init__(self):
        self._api_key: Optional[str] = None
        self._model: str = "google/gemini-2.5-flash"
        self._max_html_length: int = 8000
        self._loaded = False

    def load_environment(self) -> bool:
        """
        Load environment variables from various possible locations.
        Returns True if successfully loaded API key.
        """
        if self._loaded:
            return bool(self._api_key)

        # Try multiple possible paths for the .env file
        possible_paths = [
            # From current working directory
            Path.cwd() / ".env.scrapers",
            Path.cwd() / "credentials" / "env_files" / ".env.scrapers",
            # From script location (going up directories)
            Path(__file__).parents[4] / "credentials" / "env_files" / ".env.scrapers",
            Path(__file__).parents[3] / "credentials" / "env_files" / ".env.scrapers",
            # Absolute path
            Path("/Users/urirozen/projects/${STANDUP_OS_ROOT}/credentials/env_files/.env.scrapers"),
        ]

        env_loaded = False
        for env_path in possible_paths:
            if env_path.exists():
                try:
                    result = load_dotenv(env_path, override=True)
                    if result:
                        logger.info(f"Successfully loaded environment from: {env_path}")
                        env_loaded = True
                        break
                    else:
                        logger.debug(f"dotenv returned False for: {env_path}")
                except Exception as e:
                    logger.warning(f"Error loading {env_path}: {e}")
            else:
                logger.debug(f"Environment file not found at: {env_path}")

        if not env_loaded:
            logger.warning("Could not load environment file from any expected location")

        self._api_key = os.getenv("OPENROUTER_API_KEY")
        self._model = os.getenv("OPENROUTER_LLM_MODEL", self._model)

        if self._api_key:
            # Set it in environment for LangChain
            os.environ["OPENROUTER_API_KEY"] = self._api_key
            logger.info(f"OpenRouter API key loaded (length: {len(self._api_key)})")
        else:
            logger.error("OPENROUTER_API_KEY not found in environment variables")

        self._loaded = True
        return bool(self._api_key)

    @property
    def api_key(self) -> Optional[str]:
        """Get the OpenRouter API key."""
        if not self._loaded:
            self.load_environment()
        return self._api_key

    @property
    def model(self) -> str:
        """Get the default model name."""
        if not self._loaded:
            self.load_environment()
        return self._model

    @property
    def max_html_length(self) -> int:
        """Get the maximum HTML content length for processing."""
        return self._max_html_length

    def get_config(self) -> Dict[str, Any]:
        """Get all configuration as a dictionary."""
        return {
            "api_key_loaded": bool(self.api_key),
            "model": self.model,
            "max_html_length": self.max_html_length,
        }


# Global configuration instance
llm_config = LLMConfig()
