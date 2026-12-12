from __future__ import annotations

import importlib
import sys

import pytest
from fastapi.testclient import TestClient

from nexus.backend.server import create_app


PACKAGE_EXPORTS = {
    "nexus.ai": {
        "AIOrchestrator",
        "BaseAIProvider",
        "GeminiProvider",
        "ProviderAuthError",
        "ProviderError",
        "ProviderInvalidRequestError",
        "ProviderRateLimitError",
        "ProviderRouter",
        "ProviderTimeoutError",
        "ProviderUnavailableError",
    },
    "nexus.integrations": {"SpeechToTextEngine", "TextToSpeechEngine"},
    "nexus.security": {"PermissionManager", "PermissionPolicy", "PermissionRequest", "SecretVault"},
    "nexus.tools": {"BaseTool", "ToolResult", "ToolRegistry"},
    "nexus.ui": {"NexusMainWindow", "PermissionBridge", "ApiKeyDialog", "PermissionConfirmDialog"},
}


@pytest.mark.parametrize(
    ("package_name", "export_name"),
    [(package, name) for package, exports in PACKAGE_EXPORTS.items() for name in sorted(exports)],
)
def test_package_initializer_exports_resolve(package_name: str, export_name: str) -> None:
    package = importlib.import_module(package_name)
    assert set(package.__all__) == PACKAGE_EXPORTS[package_name]
    try:
        assert getattr(package, export_name) is not None
    except (ImportError, OSError) as exc:
        # Native audio/Qt runtimes are platform packages. Windows CI resolves these
        # exports; Linux-only test runners may not ship the system multimedia libs.
        if sys.platform != "win32" and package_name in {"nexus.integrations", "nexus.ui"}:
            pytest.skip(f"optional native runtime is unavailable: {exc}")
        raise


def test_root_version_matches_project_configuration() -> None:
    from nexus import __version__
    from nexus.config import config
    import tomllib
    from pathlib import Path

    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    assert __version__ == config.version
    assert __version__ == project["project"]["version"]


class _HealthyOrchestrator:
    async def process_message(
        self, message: str, session_id: str | None = None
    ) -> dict[str, object]:
        return {"reply": message, "tools_used": []}


def test_startup_smoke_health_endpoint_returns_200() -> None:
    response = TestClient(create_app(_HealthyOrchestrator())).get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
