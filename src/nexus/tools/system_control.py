"""Permission-gated Windows volume, media-key and explicit power controls."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
from typing import Any, Callable

from nexus.tools.base import BaseTool, ToolResult

logger = logging.getLogger("nexus.tools.system_control")


class WindowsSystemTool(BaseTool):
    requires_confirmation = True

    @staticmethod
    def _windows_only() -> str | None:
        return None if os.name == "nt" else "This control is available only on Windows."

    async def _run(self, callback: Callable[..., Any], *args: Any) -> Any:
        return await asyncio.to_thread(callback, *args)

    @staticmethod
    def _audio_endpoint() -> Any:
        """Return the default Core Audio endpoint volume interface on this worker thread."""
        if os.name != "nt":
            raise OSError("Windows audio control is unavailable on this platform")
        import comtypes
        from comtypes import CLSCTX_ALL
        from ctypes import POINTER, cast
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        comtypes.CoInitialize()
        try:
            device = AudioUtilities.GetSpeakers()
            endpoint = getattr(device, "EndpointVolume", None)
            if endpoint is not None:
                return endpoint, True
            interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            return cast(interface, POINTER(IAudioEndpointVolume)), True
        except Exception:
            comtypes.CoUninitialize()
            raise

    @staticmethod
    def _with_volume(callback: Callable[[Any], Any]) -> Any:
        endpoint, initialized = WindowsSystemTool._audio_endpoint()
        try:
            return callback(endpoint)
        finally:
            if initialized:
                import comtypes

                comtypes.CoUninitialize()

    @staticmethod
    def _send_media_key(virtual_key: int) -> None:
        if os.name != "nt":
            raise OSError("Media controls are available only on Windows")
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        key_up = 0x0002
        user32.keybd_event(virtual_key, 0, 0, 0)
        user32.keybd_event(virtual_key, 0, key_up, 0)


class GetVolumeTool(WindowsSystemTool):
    name = "get_volume"
    description = "Read the current Windows master playback volume and mute state."
    requires_confirmation = False
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        unavailable = self._windows_only()
        if unavailable:
            return ToolResult(success=False, output=unavailable)
        try:
            value, muted = await self._run(
                self._with_volume,
                lambda endpoint: (
                    round(float(endpoint.GetMasterVolumeLevelScalar()) * 100),
                    bool(endpoint.GetMute()),
                ),
            )
            return ToolResult(
                success=True,
                output=f"Volume is {value}%" + (" (muted)." if muted else "."),
                data={"volume_percent": value, "muted": muted},
            )
        except Exception as exc:
            logger.warning("Windows volume query failed (%s)", type(exc).__name__)
            return ToolResult(success=False, output="Could not read Windows playback volume.")


class SetVolumeTool(WindowsSystemTool):
    name = "set_volume"
    description = "Set Windows master playback volume to a percentage from zero to one hundred."
    parameters_schema = {
        "type": "object",
        "properties": {"volume_percent": {"type": "integer", "minimum": 0, "maximum": 100}},
        "required": ["volume_percent"],
    }

    async def execute(self, volume_percent: int, **kwargs: Any) -> ToolResult:
        unavailable = self._windows_only()
        if unavailable:
            return ToolResult(success=False, output=unavailable)
        try:
            await self._run(
                self._with_volume,
                lambda endpoint: endpoint.SetMasterVolumeLevelScalar(volume_percent / 100.0, None),
            )
            return ToolResult(
                success=True,
                output=f"Windows playback volume set to {volume_percent}%.",
                data={"volume_percent": volume_percent},
            )
        except Exception as exc:
            logger.warning("Windows volume adjustment failed (%s)", type(exc).__name__)
            return ToolResult(success=False, output="Could not set Windows playback volume.")


class ToggleMuteTool(WindowsSystemTool):
    name = "toggle_mute"
    description = "Toggle Windows master playback mute state."
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        unavailable = self._windows_only()
        if unavailable:
            return ToolResult(success=False, output=unavailable)
        try:
            muted = await self._run(
                self._with_volume,
                lambda endpoint: (
                    endpoint.SetMute(not bool(endpoint.GetMute()), None),
                    not bool(endpoint.GetMute()),
                )[1],
            )
            return ToolResult(
                success=True,
                output="Audio muted." if muted else "Audio unmuted.",
                data={"muted": muted},
            )
        except Exception as exc:
            logger.warning("Windows mute toggle failed (%s)", type(exc).__name__)
            return ToolResult(success=False, output="Could not toggle Windows mute state.")


class MediaKeyTool(WindowsSystemTool):
    virtual_key: int = 0

    async def execute(self, **kwargs: Any) -> ToolResult:
        unavailable = self._windows_only()
        if unavailable:
            return ToolResult(success=False, output=unavailable)
        try:
            await self._run(self._send_media_key, self.virtual_key)
            return ToolResult(success=True, output=self.description)
        except Exception as exc:
            logger.warning("Windows media key action failed (%s)", type(exc).__name__)
            return ToolResult(success=False, output="Could not send the media key action.")


class PlayPauseTool(MediaKeyTool):
    name = "play_pause"
    description = "Toggle media playback using the Windows play/pause media key."
    virtual_key = 0xB3
    parameters_schema = {"type": "object", "properties": {}}


class NextTrackTool(MediaKeyTool):
    name = "next_track"
    description = "Skip to the next media track using the Windows media key."
    virtual_key = 0xB0
    parameters_schema = {"type": "object", "properties": {}}


class PrevTrackTool(MediaKeyTool):
    name = "prev_track"
    description = "Return to the previous media track using the Windows media key."
    virtual_key = 0xB1
    parameters_schema = {"type": "object", "properties": {}}


class PowerActionTool(WindowsSystemTool):
    requires_confirmation = True
    action: str = ""
    parameters_schema = {"type": "object", "properties": {}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        unavailable = self._windows_only()
        if unavailable:
            return ToolResult(success=False, output=unavailable)
        try:
            await self._run(self._perform)
            return ToolResult(success=True, output=f"Windows {self.action} requested.")
        except Exception as exc:
            logger.warning("Windows power action failed (%s)", type(exc).__name__)
            return ToolResult(success=False, output=f"Could not request Windows {self.action}.")

    def _perform(self) -> None:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        if self.action == "lock_screen":
            if not user32.LockWorkStation():
                raise OSError("LockWorkStation failed")
        elif self.action == "sleep":
            result = ctypes.windll.powrprof.SetSuspendState(False, False, False)  # type: ignore[attr-defined]
            if result == 0:
                raise OSError("SetSuspendState failed")
        elif self.action == "restart":
            if not user32.ExitWindowsEx(0x00000002, 0):
                raise OSError("ExitWindowsEx restart failed")
        elif self.action == "shutdown":
            if not user32.ExitWindowsEx(0x00000001, 0):
                raise OSError("ExitWindowsEx shutdown failed")
        else:
            raise ValueError("Unsupported power action")


class LockScreenTool(PowerActionTool):
    name = "lock_screen"
    description = "Lock the current Windows session. Requires explicit user approval."
    action = "lock_screen"


class SleepTool(PowerActionTool):
    name = "sleep"
    description = "Put the Windows computer to sleep. Requires explicit user approval."
    action = "sleep"


class RestartTool(PowerActionTool):
    name = "restart"
    description = "Restart Windows. Requires explicit user approval."
    action = "restart"


class ShutdownTool(PowerActionTool):
    name = "shutdown"
    description = "Shut down Windows. Requires explicit user approval."
    action = "shutdown"
