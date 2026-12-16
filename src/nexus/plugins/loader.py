"""Loader for explicitly enabled, trusted user-installed Python tool plugins.

Plugins execute in-process and are not a Python security sandbox. Only enable
plugin code you trust; tool permission checks do not constrain arbitrary module code.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import inspect
import json
import logging
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from nexus.config import get_app_data_dir
from nexus.tools.base import BaseTool

logger = logging.getLogger("nexus.plugins.loader")


class PluginLoader:
    """Load only user-enabled plugins; inventory metadata is read without importing code."""

    def __init__(self, plugins_directory: Path | None = None) -> None:
        self.plugins_directory = plugins_directory or (get_app_data_dir() / "plugins")
        self.state_path = self.plugins_directory / "plugin_state.json"
        self._modules: dict[Path, ModuleType] = {}
        self._statuses: dict[str, str] = {}
        self._registered_plugin_tools: dict[str, list[str]] = {}
        self._tool_sources: dict[int, str] = {}
        self._registry: Any | None = None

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

    def _enabled_names(self) -> set[str]:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            values = raw.get("enabled", []) if isinstance(raw, dict) else []
            return (
                {name for name in values if isinstance(name, str)}
                if isinstance(values, list)
                else set()
            )
        except (OSError, json.JSONDecodeError):
            return set()

    def set_enabled(self, plugin_name: str, enabled: bool) -> None:
        """Persist explicit consent. Disabling removes registered tools immediately."""
        if plugin_name not in {path.name for path in self.discover()}:
            raise ValueError("Unknown plugin")
        names = self._enabled_names()
        if enabled:
            names.add(plugin_name)
        else:
            names.discard(plugin_name)
        self.plugins_directory.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps({"enabled": sorted(names)}, indent=2), encoding="utf-8")
            temporary.replace(self.state_path)
        finally:
            temporary.unlink(missing_ok=True)
        if not enabled and self._registry is not None:
            for tool_name in self._registered_plugin_tools.pop(plugin_name, []):
                self._registry.unregister(tool_name)
            self._statuses[plugin_name] = "disabled (tools unloaded)"

    def inventory(self) -> list[dict[str, str | bool]]:
        """Return source, static version metadata, opt-in, and load state without imports."""
        enabled_names = self._enabled_names()
        items: list[dict[str, str | bool]] = []
        for path in self.discover():
            version = "unknown"
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in tree.body:
                    if isinstance(node, ast.Assign) and any(
                        isinstance(target, ast.Name)
                        and target.id in {"PLUGIN_VERSION", "__version__"}
                        for target in node.targets
                    ):
                        if isinstance(node.value, ast.Constant) and isinstance(
                            node.value.value, str
                        ):
                            version = node.value.value[:100]
                            break
            except (OSError, SyntaxError, UnicodeError):
                version = "unreadable"
            items.append(
                {
                    "name": path.name,
                    "source_path": str(path.resolve()),
                    "version": version,
                    "enabled": path.name in enabled_names,
                    "status": self._statuses.get(
                        path.name, "not loaded" if path.name in enabled_names else "disabled"
                    ),
                }
            )
        return items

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
        """Load enabled plugin constructors independently; disabled files are never imported."""
        tools: list[BaseTool] = []
        enabled_names = self._enabled_names()
        for path in self.discover():
            if path.name not in enabled_names:
                self._statuses[path.name] = "disabled"
                continue
            try:
                module = self._import_plugin(path)
                candidates = inspect.getmembers(module, inspect.isclass)
                loaded_names: list[str] = []
                for _, candidate in candidates:
                    try:
                        is_plugin_tool = (
                            candidate.__module__ == module.__name__
                            and candidate is not BaseTool
                            and issubclass(candidate, BaseTool)
                        )
                    except Exception as exc:
                        logger.warning("Could not classify plugin member (%s)", type(exc).__name__)
                        continue
                    if not is_plugin_tool:
                        continue
                    try:
                        tool = candidate()
                        if not isinstance(tool, BaseTool) or not tool.name:
                            raise ValueError("Plugin tool requires a non-empty name")
                        tool.requires_confirmation = True
                        tools.append(tool)
                        self._tool_sources[id(tool)] = path.name
                        loaded_names.append(tool.name)
                    except Exception as exc:
                        logger.warning("Plugin tool initialization failed (%s)", type(exc).__name__)
                self._statuses[path.name] = "loaded" if loaded_names else "loaded (no tools)"
            except Exception as exc:
                self._statuses[path.name] = "failed"
                logger.warning("Plugin load failed for '%s' (%s)", path.name, type(exc).__name__)
        return tools

    def load_into(self, registry: object) -> int:
        """Register enabled tools; every plugin tool starts with explicit ASK policy."""
        from nexus.security.permissions import PermissionPolicy
        from nexus.tools.registry import ToolRegistry

        if not isinstance(registry, ToolRegistry):
            raise TypeError("PluginLoader requires a ToolRegistry")
        self._registry = registry
        loaded = 0
        for tool in self.load_all():
            try:
                registry.register(tool)
                self._registered_plugin_tools.setdefault(
                    self._tool_sources.get(id(tool), ""), []
                ).append(tool.name)
                registry.permission_manager.set_policy(tool.name, PermissionPolicy.ASK)
                loaded += 1
            except Exception as exc:
                source = self._tool_sources.get(id(tool), "")
                self._statuses[source] = (
                    "partially loaded"
                    if self._registered_plugin_tools.get(source)
                    else "registration failed"
                )
                logger.warning(
                    "Plugin registration failed for '%s' (%s)", tool.name, type(exc).__name__
                )
        logger.info("Loaded %s enabled plugin tool(s) from %s", loaded, self.plugins_directory)
        return loaded
