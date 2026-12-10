from __future__ import annotations

import pytest

from nexus.security.gate import PermissionLevel, SecurityGate


def test_permission_levels_exist() -> None:
    assert PermissionLevel.READ is not None
    assert PermissionLevel.WRITE is not None
    assert PermissionLevel.EXECUTE is not None
    assert PermissionLevel.SENSITIVE is not None


def test_security_gate_allows_low_risk_action() -> None:
    gate = SecurityGate()
    decision = gate.evaluate(action="read_status", level=PermissionLevel.READ)
    assert decision.allowed is True
    assert decision.requires_confirmation is False


def test_security_gate_requires_confirmation_for_sensitive_action() -> None:
    gate = SecurityGate()
    decision = gate.evaluate(action="delete_file", level=PermissionLevel.SENSITIVE)
    assert decision.requires_confirmation is True
    assert decision.token is not None


def test_confirmation_token_is_one_time_use() -> None:
    gate = SecurityGate()
    decision = gate.evaluate(action="send_email", level=PermissionLevel.SENSITIVE)
    token = decision.token
    assert token is not None

    assert gate.consume_token(token) is True
    assert gate.consume_token(token) is False


def test_invalid_confirmation_token_rejected() -> None:
    gate = SecurityGate()
    assert gate.consume_token("non-existent-token") is False
