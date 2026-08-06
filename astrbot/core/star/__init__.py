# 兼容导出: Provider 从 provider 模块重新导出
from astrbot.core.provider import Provider

from .base import Star
from .capability_index import MinimalCapabilityIndexShadow
from .context import Context
from .extension_points import ExtensionPointRegistry, RegistrationHandle
from .presentation import PresentationResult, TemporaryResource
from .star import StarMetadata, star_map, star_registry
from .star_manager import PluginManager
from .star_tools import StarTools

__all__ = [
    "Context",
    "ExtensionPointRegistry",
    "MinimalCapabilityIndexShadow",
    "PluginManager",
    "Provider",
    "PresentationResult",
    "RegistrationHandle",
    "Star",
    "StarMetadata",
    "StarTools",
    "TemporaryResource",
    "star_map",
    "star_registry",
]
