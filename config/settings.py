"""
Configuration management for Morning Meeting service.

This module provides environment-based configuration settings with Pydantic
validation for the Morning Meeting service.

Usage:
    from config import Settings

    # Load settings from environment variables
    settings = Settings.load()
    settings.validate()

    # Access configuration
    ws_client = MattermostWebSocketClient(settings.MATTERMOST_URL, settings.MATTERMOST_BOT_TOKEN)
"""

import os
from typing import Optional
from pydantic import BaseModel, Field, validator
from dotenv import load_dotenv
import structlog

logger = structlog.get_logger()

# Load environment variables from .env file
load_dotenv()


class Settings(BaseModel):
    """Configuration settings for Morning Meeting service.

    Attributes:
        MATTERMOST_URL: WebSocket URL for Mattermost
        MATTERMOST_BASE_URL: Base URL for Mattermost REST API
        MATTERMOST_BOT_TOKEN: Bot authentication token
        MATTERMOST_TEST_CHANNEL: Test channel ID for integration tests
        DATABASE_URL: PostgreSQL connection string
        CONNECTION_POOL_SIZE: Max connections for HTTP client
        WEBSOCKET_TIMEOUT: WebSocket connection timeout in seconds
        DB_POOL_MIN_SIZE: Minimum database pool size
        DB_POOL_MAX_SIZE: Maximum database pool size
        MAX_RETRIES: Maximum connection retry attempts
        BASE_RETRY_DELAY: Base delay for exponential backoff (seconds)
        MAX_RETRY_DELAY: Maximum delay between retries (seconds)
        HEALTH_CHECK_INTERVAL: Connection health check interval (seconds)
    """

    # Mattermost configuration
    MATTERMOST_URL: str = Field(
        default="wss://mattermost.com/api/v4/websocket",
        description="WebSocket URL for Mattermost"
    )
    MATTERMOST_BASE_URL: str = Field(
        default="https://mattermost.com",
        description="Base URL for Mattermost REST API"
    )
    MATTERMOST_BOT_TOKEN: str = Field(
        ...,
        description="Bot token for Mattermost authentication"
    )
    MATTERMOST_TEST_CHANNEL: Optional[str] = Field(
        default=None,
        description="Test channel ID for integration tests"
    )

    # Database configuration
    DATABASE_URL: str = Field(
        ...,
        description="PostgreSQL connection string"
    )

    # Connection settings
    CONNECTION_POOL_SIZE: int = Field(
        default=10,
        description="Max connections for HTTP client"
    )
    WEBSOCKET_TIMEOUT: int = Field(
        default=30,
        description="WebSocket connection timeout in seconds"
    )
    DB_POOL_MIN_SIZE: int = Field(
        default=2,
        description="Minimum database pool size"
    )
    DB_POOL_MAX_SIZE: int = Field(
        default=10,
        description="Maximum database pool size"
    )

    # Retry settings
    MAX_RETRIES: int = Field(
        default=10,
        description="Maximum connection retry attempts"
    )
    BASE_RETRY_DELAY: float = Field(
        default=1.0,
        description="Base delay for exponential backoff (seconds)"
    )
    MAX_RETRY_DELAY: float = Field(
        default=30.0,
        description="Maximum delay between retries (seconds)"
    )

    # Health monitoring
    HEALTH_CHECK_INTERVAL: int = Field(
        default=30,
        description="Connection health check interval (seconds)"
    )

    @validator('MATTERMOST_URL', pre=True)
    def default_mattermost_url(cls, v):
        """Use default if empty string provided."""
        return v or "wss://mattermost.com/api/v4/websocket"

    @validator('MATTERMOST_BASE_URL', pre=True)
    def default_mattermost_base_url(cls, v):
        """Use default if empty string provided."""
        return v or "https://mattermost.com"

    @validator('CONNECTION_POOL_SIZE', 'WEBSOCKET_TIMEOUT', 'DB_POOL_MIN_SIZE',
               'DB_POOL_MAX_SIZE', 'MAX_RETRIES', 'HEALTH_CHECK_INTERVAL', pre=True)
    def positive_int(cls, v):
        """Validate that integer fields are positive."""
        if isinstance(v, str):
            v = int(v)
        if v is None or v <= 0:
            raise ValueError(f"Must be a positive integer, got {v}")
        return v

    @validator('BASE_RETRY_DELAY', 'MAX_RETRY_DELAY', pre=True)
    def positive_float(cls, v):
        """Validate that float fields are positive."""
        if isinstance(v, str):
            v = float(v)
        if v is None or v <= 0:
            raise ValueError(f"Must be a positive float, got {v}")
        return v

    class Config:
        env_file = ".env"
        case_sensitive = True

    @classmethod
    def load(cls) -> "Settings":
        """Load settings from environment variables.

        This method reads environment variables and creates a Settings instance.
        Default values are used for optional fields.

        Returns:
            Settings: Loaded settings instance

        Example:
            settings = Settings.load()
            settings.validate()
        """
        return cls(
            MATTERMOST_URL=os.getenv("MATTERMOST_URL", "wss://mattermost.com/api/v4/websocket"),
            MATTERMOST_BASE_URL=os.getenv("MATTERMOST_BASE_URL", "https://mattermost.com"),
            MATTERMOST_BOT_TOKEN=os.getenv("MATTERMOST_BOT_TOKEN", ""),
            MATTERMOST_TEST_CHANNEL=os.getenv("MATTERMOST_TEST_CHANNEL"),
            DATABASE_URL=os.getenv("DATABASE_URL", ""),
            CONNECTION_POOL_SIZE=int(os.getenv("CONNECTION_POOL_SIZE", "10")),
            WEBSOCKET_TIMEOUT=int(os.getenv("WEBSOCKET_TIMEOUT", "30")),
            DB_POOL_MIN_SIZE=int(os.getenv("DB_POOL_MIN_SIZE", "2")),
            DB_POOL_MAX_SIZE=int(os.getenv("DB_POOL_MAX_SIZE", "10")),
            MAX_RETRIES=int(os.getenv("MAX_RETRIES", "10")),
            BASE_RETRY_DELAY=float(os.getenv("BASE_RETRY_DELAY", "1.0")),
            MAX_RETRY_DELAY=float(os.getenv("MAX_RETRY_DELAY", "30.0")),
            HEALTH_CHECK_INTERVAL=int(os.getenv("HEALTH_CHECK_INTERVAL", "30"))
        )

    def validate(self) -> bool:
        """Validate required settings.

        Raises:
            ValueError: If required settings are missing or empty

        Returns:
            bool: True if validation passes

        Example:
            settings = Settings.load()
            if settings.validate():
                print("Settings are valid")
        """
        if not self.MATTERMOST_BOT_TOKEN:
            raise ValueError("MATTERMOST_BOT_TOKEN is required")

        if not self.DATABASE_URL:
            raise ValueError("DATABASE_URL is required")

        logger.info(
            "Settings validated",
            mattermost_url=self.MATTERMOST_URL,
            mattermost_base_url=self.MATTERMOST_BASE_URL,
            has_bot_token=bool(self.MATTERMOST_BOT_TOKEN),
            has_database_url=bool(self.DATABASE_URL),
            connection_pool_size=self.CONNECTION_POOL_SIZE,
            max_retries=self.MAX_RETRIES
        )

        return True


__all__ = ["Settings"]
