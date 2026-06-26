"""Configuration module for service settings.

This module provides environment-based configuration management with Pydantic
validation for the Morning Meeting service.

Usage:
    from config import Settings

    settings = Settings.load()
    settings.validate()
"""

from .settings import Settings

__all__ = ["Settings"]
