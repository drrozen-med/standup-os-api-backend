"""
Communication Platform Abstraction Layer

This package provides platform-agnostic interfaces for multi-platform chat backend support.
Supports Mattermost, Rocket.Chat, and Zulip through unified adapter pattern.
"""

from .platform_abstraction import (
    PlatformAdapter,
    PlatformMessage,
    PlatformAdapterManager
)

__all__ = [
    "PlatformAdapter",
    "PlatformMessage",
    "PlatformAdapterManager"
]
