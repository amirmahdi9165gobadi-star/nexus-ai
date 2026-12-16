from __future__ import annotations
from pathlib import Path
import pytest
from nexus.security.permissions import (
    ALWAYS_CONFIRM_TOOLS,
    PermissionManager,
    PermissionPolicy,
    PermissionRequest,
)
from nexus.security.vault import SecretVault
from nexus.memory.store import MemoryStore
from nexus.tools.registry import ToolRegistry


def test_gemini_key_validation() -> None:
    assert SecretVault.validate_gemini_key("AIza" + "S" * 32)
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
    key = "AIza" + "S" * 32
    vault.set_gemini_api_key(key)
    assert vault.get_gemini_api_key() == key
    local_token = vault.get_or_create_local_api_token()
    assert len(local_token) >= 32
    assert vault.get_or_create_local_api_token() == local_token
    assert vault.delete_gemini_api_key()
    monkeypatch.setenv("GEMINI_API_KEY", key)
    assert vault.get_gemini_api_key() == key
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    assert vault.get_gemini_api_key() is None
    vault.set_provider_api_key("openai_compat", "mock-provider-key")
    assert vault.get_provider_api_key("openai_compat") == "mock-provider-key"
    assert ("test", "provider_api_key_openai_compat") in storage
    assert vault.delete_provider_api_key("openai_compat")
    assert vault.get_provider_api_key("openai_compat") is None
    with pytest.raises(ValueError):
        vault.set_gemini_api_key("invalid")


def test_malformed_permission_file_discards_partial_overrides(tmp_path: Path) -> None:
    path = tmp_path / "permissions.json"
    path.write_text(
        '{"interact_with_window":"allow","get_active_window_text":"allow",'
        '"open_url":"not-a-policy"}',
        encoding="utf-8",
    )
    manager = PermissionManager(path)
    assert manager.get_policy("interact_with_window") is PermissionPolicy.ASK
    assert manager.get_policy("capture_screen") is PermissionPolicy.ASK


def test_failed_permission_write_keeps_previous_policy(tmp_path: Path, monkeypatch) -> None:
    manager = PermissionManager(tmp_path / "permissions.json")
    previous = manager.get_policy("set_volume")
    monkeypatch.setattr(manager, "_save", lambda: (_ for _ in ()).throw(OSError("disk error")))
    with pytest.raises(OSError):
        manager.set_policy("set_volume", PermissionPolicy.ALLOW)
    assert manager.get_policy("set_volume") is previous


def test_every_builtin_tool_has_an_explicit_permission_policy(tmp_path: Path) -> None:
    permissions = PermissionManager(tmp_path / "permissions.json")
    memory = MemoryStore(tmp_path / "memory.sqlite3")
    registry = ToolRegistry(permissions, memory=memory)
    registered = {tool.name for tool in registry.list_tools()}
    assert registered == set(permissions.DEFAULT_POLICIES)
    assert ALWAYS_CONFIRM_TOOLS <= registered
    for name in ALWAYS_CONFIRM_TOOLS:
        assert permissions.get_policy(name) is PermissionPolicy.ASK
        with pytest.raises(ValueError, match="explicit confirmation"):
            permissions.set_policy(name, PermissionPolicy.ALLOW)
    memory.close()


@pytest.mark.asyncio
async def test_permission_policies(tmp_path: Path) -> None:
    manager = PermissionManager(tmp_path / "permissions.json")
    assert manager.get_policy("interact_with_window") is PermissionPolicy.ASK
    assert manager.get_policy("remember_fact") is PermissionPolicy.ASK
    assert manager.get_policy("forget_fact") is PermissionPolicy.ASK
    assert await manager.authorize("list_windows", "List visible windows") is True
    assert manager.get_policy("get_active_window_text") is PermissionPolicy.ASK
    assert manager.get_policy("recall_facts") is PermissionPolicy.ASK
    assert await manager.authorize("shutdown", "Shut down") is False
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
