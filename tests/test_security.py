from pathlib import Path
import pytest
from nexus.security.permissions import PermissionManager, PermissionPolicy, PermissionRequest
from nexus.security.vault import SecretVault


def test_gemini_key_validation() -> None:
    assert SecretVault.validate_gemini_key("AIzaSyDummyKey123456789012345") is True
    assert SecretVault.validate_gemini_key("invalid_key") is False
    assert SecretVault.validate_gemini_key("AIzaShort") is False


@pytest.mark.asyncio
async def test_permission_policies(tmp_path: Path) -> None:
    perm_file = tmp_path / "permissions.json"
    manager = PermissionManager(perm_file)

    assert await manager.authorize("list_windows", "لیست پنجره‌ها") is True

    manager.set_policy("launch_app", PermissionPolicy.DENY)
    assert await manager.authorize("launch_app", "باز کردن برنامه") is False

    async def approve_callback(req: PermissionRequest) -> bool:
        return req.tool_name == "capture_screen"

    manager.confirmation_callback = approve_callback
    manager.set_policy("capture_screen", PermissionPolicy.ASK)
    assert await manager.authorize("capture_screen", "اسکرین‌شات") is True
