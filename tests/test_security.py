from __future__ import annotations
from pathlib import Path
import pytest
from nexus.security.permissions import (
    PermissionManager,
    PermissionPolicy,
    PermissionRequest,
)
from nexus.security.vault import SecretVault


def test_gemini_key_validation() -> None:
    assert SecretVault.validate_gemini_key("AIzaSyDummyKey123456789012345")
    assert not SecretVault.validate_gemini_key("invalid_key")
    assert not SecretVault.validate_gemini_key("AIzaShort")


def test_vault_keyring_and_environment_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import nexus.security.vault as module

    storage: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(
        module.keyring,
        "set_password",
        lambda service, account, value: storage.__setitem__((service, account), value),
    )
    monkeypatch.setattr(
        module.keyring,
        "get_password",
        lambda service, account: storage.get((service, account)),
    )
    monkeypatch.setattr(
        module.keyring,
        "delete_password",
        lambda service, account: storage.pop((service, account), None),
    )
    vault = SecretVault("test")
    key = "AIzaSyDummyKey123456789012345"
    vault.set_gemini_api_key(key)
    assert vault.get_gemini_api_key() == key
    assert vault.delete_gemini_api_key()
    monkeypatch.setenv("GEMINI_API_KEY", key)
    assert vault.get_gemini_api_key() == key
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    assert vault.get_gemini_api_key() is None
    with pytest.raises(ValueError):
        vault.set_gemini_api_key("invalid")


@pytest.mark.asyncio
async def test_permission_policies(tmp_path: Path) -> None:
    manager = PermissionManager(tmp_path / "permissions.json")
    assert await manager.authorize("list_windows", "List visible windows") is True
    manager.set_policy("launch_app", PermissionPolicy.DENY)
    assert await manager.authorize("launch_app", "Launch app") is False

    async def approve(req: PermissionRequest) -> bool:
        return req.tool_name == "capture_screen"

    manager.confirmation_callback = approve
    manager.set_policy("capture_screen", PermissionPolicy.ASK)
    assert await manager.authorize("capture_screen", "Capture desktop") is True

    reloaded = PermissionManager(tmp_path / "permissions.json")
    assert reloaded.get_policy("launch_app") == PermissionPolicy.DENY
    assert await reloaded.authorize("capture_screen", "Capture desktop") is False
