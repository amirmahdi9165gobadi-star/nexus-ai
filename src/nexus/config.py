"""Application configuration and logging setup for NEXUS AI."""

from __future__ import annotations

import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from pydantic import BaseModel, Field

logger = logging.getLogger("nexus.config")


def get_app_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base_dir = Path(local_app_data) / "NexusAI"
    else:
        base_dir = Path.home() / ".nexus_ai"
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir


class AppConfig(BaseModel):
    app_name: str = "NEXUS AI"
    version: str = "1.0.0"
    host: str = "127.0.0.1"
    port: int = 8765

    default_model: str = "gemini-2.5-flash"
    max_tool_iterations: int = 6
    request_timeout_seconds: float = 60.0

    whisper_model_size: str = "base"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    voice_record_seconds: float = 5.0
    auto_speak_replies: bool = False
    tts_voices: dict[str, str] = Field(
        default_factory=lambda: {
            "fa": "fa-IR-DilaraNeural",
            "tr": "tr-TR-EmelNeural",
            "en": "en-US-AriaNeural",
        }
    )

    data_dir: Path = Field(default_factory=get_app_data_dir)

    @property
    def logs_dir(self) -> Path:
        path = self.data_dir / "logs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def memory_file(self) -> Path:
        """Legacy JSON path (kept for migration detection)."""
        return self.data_dir / "memory.json"

    @property
    def database_file(self) -> Path:
        return self.data_dir / "nexus.db"

    @property
    def permissions_file(self) -> Path:
        return self.data_dir / "permissions.json"

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"


def setup_logging(config: AppConfig, level: int = logging.INFO) -> logging.Logger:
    root = logging.getLogger("nexus")
    if root.handlers:
        return root

    root.setLevel(level)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    log_file = config.logs_dir / "nexus.log"
    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(level)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(level)

    root.addHandler(file_handler)
    root.addHandler(console_handler)
    return root


class AppSettings:
    """Persistent user settings (model, voice, auto-speak) stored as JSON.

    The Gemini API key is NEVER stored here — it lives only in the OS
    credential vault (``SecretVault``) with an env-var fallback.
    """

    def __init__(self, settings_path: Path) -> None:
        self.settings_path = settings_path
        self._data: dict[str, object] = {}
        self._load()

    def _load(self) -> None:
        if not self.settings_path.exists():
            return
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Failed to load settings, using defaults: %s", exc)
            self._data = {}

    def _save(self) -> None:
        tmp = self.settings_path.with_suffix(".tmp")
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("w", encoding="utf-8") as stream:
                json.dump(self._data, stream, indent=2, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.settings_path)
        except Exception as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            logger.error("Failed to persist application settings (%s)", type(exc).__name__)
            raise OSError("Application settings could not be saved.") from exc

    def get(self, key: str, default: object = None) -> object:
        return self._data.get(key, default)

    def set(self, key: str, value: object) -> None:
        missing = object()
        previous = self._data.get(key, missing)
        self._data[key] = value
        try:
            self._save()
        except OSError:
            if previous is missing:
                self._data.pop(key, None)
            else:
                self._data[key] = previous
            raise

    @property
    def model_name(self) -> str:
        value = self._data.get("model_name")
        return value if isinstance(value, str) and value.strip() else "gemini-2.5-flash"

    @model_name.setter
    def model_name(self, value: str) -> None:
        self.set("model_name", value.strip())

    @property
    def auto_speak(self) -> bool:
        return bool(self._data.get("auto_speak", False))

    @auto_speak.setter
    def auto_speak(self, value: bool) -> None:
        self.set("auto_speak", bool(value))

    @property
    def whisper_model_size(self) -> str:
        value = self._data.get("whisper_model_size")
        return value if isinstance(value, str) and value.strip() else "base"

    @whisper_model_size.setter
    def whisper_model_size(self, value: str) -> None:
        self.set("whisper_model_size", value.strip())

    @property
    def voice_language(self) -> str:
        value = self._data.get("voice_language", "auto")
        return value if isinstance(value, str) and value in {"auto", "fa", "tr", "en"} else "auto"

    @voice_language.setter
    def voice_language(self, value: str) -> None:
        if value not in {"auto", "fa", "tr", "en"}:
            raise ValueError("Unsupported speech language")
        self.set("voice_language", value)

    @property
    def microphone_device(self) -> int | None:
        value = self._data.get("microphone_device")
        return value if isinstance(value, int) and value >= 0 else None

    @microphone_device.setter
    def microphone_device(self, value: int | None) -> None:
        if value is not None and value < 0:
            raise ValueError("Microphone device index must be non-negative")
        self.set("microphone_device", value)

    @property
    def voice_record_seconds(self) -> float:
        value = self._data.get("voice_record_seconds", 5.0)
        try:
            return float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 5.0

    @voice_record_seconds.setter
    def voice_record_seconds(self, value: float) -> None:
        self.set("voice_record_seconds", float(value))

    @property
    def command_palette_enabled(self) -> bool:
        return bool(self._data.get("command_palette_enabled", True))

    @command_palette_enabled.setter
    def command_palette_enabled(self, value: bool) -> None:
        self.set("command_palette_enabled", bool(value))

    @property
    def command_palette_hotkey(self) -> str:
        from nexus.ui.hotkey_config import parse_hotkey

        value = self._data.get("command_palette_hotkey", "Alt+Space")
        if not isinstance(value, str):
            return "Alt+Space"
        try:
            parse_hotkey(value)
        except ValueError:
            return "Alt+Space"
        return value

    @command_palette_hotkey.setter
    def command_palette_hotkey(self, value: str) -> None:
        from nexus.ui.hotkey_config import parse_hotkey

        parse_hotkey(value)
        self.set("command_palette_hotkey", value.strip())

    @property
    def quick_actions_enabled(self) -> bool:
        return bool(self._data.get("quick_actions_enabled", True))

    @quick_actions_enabled.setter
    def quick_actions_enabled(self, value: bool) -> None:
        self.set("quick_actions_enabled", bool(value))

    @property
    def quick_actions_hotkey(self) -> str:
        from nexus.ui.hotkey_config import parse_hotkey

        value = self._data.get("quick_actions_hotkey", "Ctrl+Shift+N")
        if not isinstance(value, str):
            return "Ctrl+Shift+N"
        try:
            parse_hotkey(value)
        except ValueError:
            return "Ctrl+Shift+N"
        return value

    @quick_actions_hotkey.setter
    def quick_actions_hotkey(self, value: str) -> None:
        from nexus.ui.hotkey_config import parse_hotkey

        parse_hotkey(value)
        self.set("quick_actions_hotkey", value.strip())

    @property
    def tts_voices(self) -> dict[str, str]:
        raw = self._data.get("tts_voices")
        defaults = {
            "fa": "fa-IR-DilaraNeural",
            "tr": "tr-TR-EmelNeural",
            "en": "en-US-AriaNeural",
        }
        if isinstance(raw, dict):
            for key in defaults:
                val = raw.get(key)
                if isinstance(val, str) and val.strip():
                    defaults[key] = val.strip()
        return defaults

    @tts_voices.setter
    def tts_voices(self, value: dict[str, str]) -> None:
        self.set("tts_voices", dict(value))


config = AppConfig()
logger = setup_logging(config)
