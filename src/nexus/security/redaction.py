"""Shared best-effort detection/redaction for common credential-shaped text."""

from __future__ import annotations

import re

_PATTERNS = (
    re.compile(
        r"(?i)\b(?:password|passwd|passphrase|secret|api[_-]?key|access[_-]?token|"
        r"refresh[_-]?token|authorization|client[_-]?secret)\b\s*[:=]\s*['\"]?[^\s,;\"']+"
    ),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"(?i)\bsk-(?:proj-|or-v1-|ant-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^/@\s:]+:[^/@\s]+@"),
    re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----.*?"
        r"-----END (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----",
        re.DOTALL,
    ),
)
_TOKEN_ONLY_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{32,}$")


def is_sensitive_text(text: str) -> bool:
    """Conservatively identify common credential formats and long opaque tokens."""
    if _TOKEN_ONLY_RE.fullmatch(text.strip()):
        return True
    return any(pattern.search(text) for pattern in _PATTERNS)


def redact_sensitive_text(text: str, replacement: str = "[REDACTED]") -> str:
    """Mask recognized secrets while retaining surrounding explanatory text."""
    result = text
    for pattern in _PATTERNS:
        result = pattern.sub(replacement, result)
    if _TOKEN_ONLY_RE.fullmatch(result.strip()):
        return replacement
    return result
