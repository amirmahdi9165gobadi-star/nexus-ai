"""Exception-isolated loader for trusted user-installed Python tool plugins."""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import logging
import sys
from pathlib import Path
from types import ModuleType

from nexus.config import get_app_data_dir
from nexus.tools.base import BaseTool

logger = logging.getLogger("nexus.plugins.loader")


class PluginLoader:
    """Discover ``*.py`` plugins and isolate failures to the offending file/tool.

    Plugins execute in-process and are not a Python security sandbox. Only install
    plugin code you trust; tools still pass through the regular permission manager.
    """

    def __init__(self, plugins_directory: Path | None = None) -> None:
        self.plugins_directory = plugins_directory or (get_app_data_dir() / "plugins")
        self._modules: dict[Path, ModuleType] = {}

    def discover(self) -> list[Path]:
        try:
            self.plugins_directory.mkdir(parents=True, exist_ok=True)
            return sorted(
                path
                for path in self.plugins_directory.glob("*.py")
                if path.is_file() and not path.is_symlink() and not path.name.startswith("_")
            )
        except OSError as exc:
            logger.warning("Plugin directory is unavailable (%s)", type(exc).__name__)
            return []

    def _import_plugin(self, path: Path) -> ModuleType:
        resolved = path.resolve(strict=True)
        if resolved in self._modules:
            return self._modules[resolved]
        module_name = (
            "nexus_user_plugin_" + hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:20]
        )
        spec = importlib.util.spec_from_file_location(module_name, resolved)
        if spec is None or spec.loader is None:
            raise ImportError("Plugin module could not be initialized")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        self._modules[resolved] = module
        return module

    def load_all(self) -> list[BaseTool]:
        """Load constructors independently so one bad module or class is skipped."""
        tools: list[BaseTool] = []
        for path in self.discover():
            try:
                module = self._import_plugin(path)
            except Exception as exc:
                logger.exception(
                    "Plugin import failed for '%s' (%s)", path.name, type(exc).__name__
                )
                continue
            try:
                candidates = inspect.getmembers(module, inspect.isclass)
            except Exception as exc:
                logger.exception(
                    "Plugin inspection failed for '%s' (%s)", path.name, type(exc).__name__
                )
                continue
            for _, candidate in candidates:
                try:
                    is_plugin_tool = (
                        candidate.__module__ == module.__name__
                        and candidate is not BaseTool
                        and issubclass(candidate, BaseTool)
                    )
                except Exception as exc:
                    logger.warning(
                        "Could not classify plugin member from '%s' (%s)",
                        path.name,
                        type(exc).__name__,
                    )
                    continue
                if not is_plugin_tool:
                    continue
                try:
                    tool = candidate()
                    if not isinstance(tool, BaseTool) or not tool.name:
                        raise ValueError("Plugin tool requires a non-empty name")
                    # Plugins never inherit an implicit auto-allow policy.
                    tool.requires_confirmation = True
                    tools.append(tool)
                except Exception as exc:
                    logger.exception(
                        "Plugin tool initialization failed for '%s' in '%s' (%s)",
                        candidate.__name__,
                        path.name,
                        type(exc).__name__,
                    )
        return tools

    def load_into(self, registry: object) -> int:
        """Register each valid plugin independently and retain ASK as its default policy."""
        from nexus.security.permissions import PermissionPolicy
        from nexus.tools.registry import ToolRegistry

        if not isinstance(registry, ToolRegistry):
            raise TypeError("PluginLoader requires a ToolRegistry")
        loaded = 0
        for tool in self.load_all():
            try:
                registry.register(tool)
                if tool.name not in registry.permission_manager.policies:
                    registry.permission_manager.set_policy(tool.name, PermissionPolicy.ASK)
                loaded += 1
            except Exception as exc:
                logger.exception(
                    "Plugin registration failed for '%s' (%s)", tool.name, type(exc).__name__
                )
        logger.info("Loaded %s plugin tool(s) from %s", loaded, self.plugins_directory)
        return loaded
