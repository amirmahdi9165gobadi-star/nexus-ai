"""Explicit, permission-gated UI Automation actions on named visible controls."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.interaction")
InteractionAction = Literal["click", "type_text", "press_key"]
ALLOWED_KEYS: dict[str, str] = {
    "enter": "{ENTER}",
    "tab": "{TAB}",
    "escape": "{ESC}",
    "space": "{SPACE}",
    "backspace": "{BACKSPACE}",
    "delete": "{DELETE}",
    "up": "{UP}",
    "down": "{DOWN}",
    "left": "{LEFT}",
    "right": "{RIGHT}",
    "home": "{HOME}",
    "end": "{END}",
}


class InteractWithWindowTool(BaseTool):
    name = "interact_with_window"
    description = (
        "Click a named visible UI control, enter text into a named editable control, or send "
        "one approved navigation key. Requires user permission for every action."
    )
    requires_confirmation = True
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["click", "type_text", "press_key"]},
            "window_query": {"type": "string", "minLength": 1, "maxLength": 200},
            "control_name": {"type": "string", "minLength": 1, "maxLength": 200},
            "text": {"type": "string", "maxLength": 4000},
            "key": {"type": "string", "enum": sorted(ALLOWED_KEYS)},
        },
        "required": ["action", "window_query", "control_name"],
    }

    async def execute(
        self,
        action: InteractionAction,
        window_query: str,
        control_name: str,
        text: str = "",
        key: str = "",
        **kwargs: Any,
    ) -> ToolResult:
        query = window_query.strip().casefold()
        control = control_name.strip().casefold()
        if not query or not control:
            return ToolResult(success=False, output="Window and control names are required.")
        if action == "type_text" and not text:
            return ToolResult(success=False, output="Text is required for the type_text action.")
        if action == "press_key" and key.casefold() not in ALLOWED_KEYS:
            return ToolResult(success=False, output="That key is not on the approved key list.")
        try:
            await asyncio.wait_for(
                asyncio.to_thread(
                    self._perform,
                    action,
                    query,
                    control,
                    text,
                    key.casefold(),
                ),
                timeout=12.0,
            )
            return ToolResult(
                success=True,
                output=f"Completed the approved {action} action on '{control_name}'.",
                data={"action": action, "window_query": window_query, "control_name": control_name},
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            return ToolResult(success=False, output="The UI Automation action timed out.")
        except Exception as exc:
            logger.warning("UI Automation action failed (%s)", type(exc).__name__)
            return ToolResult(
                success=False,
                output=f"The UI Automation action could not be completed ({type(exc).__name__}).",
            )

    @staticmethod
    def _perform(
        action: InteractionAction,
        window_query: str,
        control_name: str,
        text: str,
        key: str,
    ) -> None:
        from pywinauto import Desktop

        desktop = Desktop(backend="uia", allow_magic_lookup=False)
        windows = [
            window
            for window in desktop.windows()
            if window.is_visible() and window.window_text().strip().casefold() == window_query
        ]
        if len(windows) != 1:
            raise LookupError("The requested window is missing or ambiguous")
        controls = [
            control
            for control in windows[0].descendants()
            if control.is_visible()
            and control.is_enabled()
            and control.window_text().strip().casefold() == control_name
        ]
        if len(controls) != 1:
            raise LookupError("The requested control is missing or ambiguous")
        target = controls[0]
        if action == "click":
            target.click_input()
        elif action == "type_text":
            set_text = getattr(target, "set_edit_text", None)
            if not callable(set_text):
                raise TypeError("The selected control does not expose an editable text pattern")
            set_text(text)
        elif action == "press_key":
            target.click_input()
            target.type_keys(ALLOWED_KEYS[key])
        else:
            raise ValueError("Unsupported UI Automation action")
