"""Parse and validate user-configurable Windows global hotkey strings."""

from __future__ import annotations

import re

MODIFIER_MASKS = {"ctrl": 0x0002, "control": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
VK_CODES = {"space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09, "escape": 0x1B}
VK_CODES.update({str(number): 0x30 + number for number in range(10)})
VK_CODES.update({letter: 0x41 + index for index, letter in enumerate("abcdefghijklmnopqrstuvwxyz")})
VK_CODES.update({f"f{number}": 0x6F + number for number in range(1, 25)})


def parse_hotkey(specification: str) -> tuple[int, int]:
    """Return (virtual-key, modifier-mask); require at least one modifier."""
    if not isinstance(specification, str) or not specification.strip():
        raise ValueError("Hotkey must not be empty")
    tokens = [token.strip().casefold() for token in specification.split("+")]
    if any(not token for token in tokens) or len(set(tokens)) != len(tokens):
        raise ValueError("Hotkey contains an empty or repeated key")
    modifiers = 0
    key_tokens: list[str] = []
    for token in tokens:
        if token in MODIFIER_MASKS:
            bit = MODIFIER_MASKS[token]
            if modifiers & bit:
                raise ValueError("Hotkey repeats a modifier")
            modifiers |= bit
        else:
            key_tokens.append(token)
    if not modifiers or len(key_tokens) != 1:
        raise ValueError("Hotkey needs one non-modifier key and at least one modifier")
    key_name = key_tokens[0]
    if key_name not in VK_CODES:
        raise ValueError("Unsupported hotkey key")
    if not re.fullmatch(
        r"(?:[a-z]|[0-9]|space|enter|return|tab|escape|f(?:[1-9]|1[0-9]|2[0-4]))", key_name
    ):
        raise ValueError("Unsupported hotkey key")
    return VK_CODES[key_name], modifiers
