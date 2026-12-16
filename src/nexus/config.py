"""Application configuration and logging setup for NEXUS AI."""

from __future__ import annotations

import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from pydantic import BaseModel, Field

logger = logging.getLogger("nexus.config")
PROVIDER_DEFAULTS: dict[str, dict[str, object]] = {
    "gemini": {"enabled": True, "base_url": "", "model": "gemini-2.5-flash"},
    "openai_compat": {
        "enabled": False,
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
    },
    "ollama": {
        "enabled": False,
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "llama3.2:3b",
    },
}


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
    voice_record_seconds: float = 25.0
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
        value = self._data.get("voice_record_seconds", 25.0)
        try:
            return min(max(float(value), 2.0), 25.0)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 25.0

    @voice_record_seconds.setter
    def voice_record_seconds(self, value: float) -> None:
        if not 2 <= value <= 25:
            raise ValueError("Maximum recording duration must be between 2 and 25 seconds")
        self.set("voice_record_seconds", float(value))

    @property
    def voice_trailing_silence_seconds(self) -> float:
        value = self._data.get("voice_trailing_silence_seconds", 1.2)
        try:
            return min(max(float(value), 0.3), 5.0)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 1.2

    @voice_trailing_silence_seconds.setter
    def voice_trailing_silence_seconds(self, value: float) -> None:
        if not 0.3 <= value <= 5.0:
            raise ValueError("Trailing silence must be between 0.3 and 5 seconds")
        self.set("voice_trailing_silence_seconds", float(value))

    @property
    def clipboard_history_enabled(self) -> bool:
        """Whether clipboard capture is explicitly opted in; default is off."""
        return self._data.get("clipboard_history_enabled") is True

    @clipboard_history_enabled.setter
    def clipboard_history_enabled(self, value: bool) -> None:
        self.set("clipboard_history_enabled", bool(value))

    @property
    def allowed_file_directories(self) -> list[str]:
        raw = self._data.get("allowed_file_directories")
        if isinstance(raw, list):
            values = [item.strip() for item in raw if isinstance(item, str) and item.strip()]
            if values:
                return list(dict.fromkeys(values))
        home = Path.home()
        return [str(home / "Downloads"), str(home / "Desktop")]

    @allowed_file_directories.setter
    def allowed_file_directories(self, value: list[str]) -> None:
        paths = [item.strip() for item in value if isinstance(item, str) and item.strip()]
        if not paths or len(paths) > 20:
            raise ValueError("Configure between 1 and 20 allowed file directories")
        if any(len(path) > 1024 for path in paths):
            raise ValueError("Allowed directory path is too long")
        self.set("allowed_file_directories", list(dict.fromkeys(paths)))

    def get_provider_config(self, provider: str) -> dict[str, object]:
        provider_id = provider.strip().casefold()
        if provider_id not in PROVIDER_DEFAULTS:
            raise ValueError("Unknown AI provider")
        defaults = dict(PROVIDER_DEFAULTS[provider_id])
        stored = self._data.get("provider_configs")
        if isinstance(stored, dict) and isinstance(stored.get(provider_id), dict):
            for key in defaults:
                value = stored[provider_id].get(key)
                if isinstance(value, type(defaults[key])):
                    defaults[key] = value
        return defaults

    def set_provider_config(self, provider: str, values: dict[str, object]) -> None:
        provider_id = provider.strip().casefold()
        defaults = PROVIDER_DEFAULTS.get(provider_id)
        if defaults is None:
            raise ValueError("Unknown AI provider")
        normalized: dict[str, object] = {}
        for key, default in defaults.items():
            value = values.get(key, self.get_provider_config(provider_id)[key])
            if not isinstance(value, type(default)):
                raise ValueError(f"Invalid provider setting: {key}")
            if key in {"model", "base_url"} and isinstance(value, str):
                value = value.strip()
                if key == "model" and not value:
                    raise ValueError("Provider model cannot be blank")
                if key == "base_url" and provider_id != "gemini" and not value:
                    raise ValueError("Provider endpoint cannot be blank")
                if len(value) > 2048:
                    raise ValueError("Provider setting exceeds maximum length")
            normalized[key] = value
        configs = self._data.get("provider_configs")
        all_configs = dict(configs) if isinstance(configs, dict) else {}
        all_configs[provider_id] = normalized
        self.set("provider_configs", all_configs)

    @property
    def primary_provider(self) -> str:
        value = self._data.get("primary_provider", "gemini")
        return value if isinstance(value, str) and value in PROVIDER_DEFAULTS else "gemini"

    @primary_provider.setter
    def primary_provider(self, value: str) -> None:
        if value not in PROVIDER_DEFAULTS:
            raise ValueError("Unsupported primary provider")
        self.set("primary_provider", value)

    @property
    def fallback_order(self) -> list[str]:
        raw = self._data.get("fallback_order", ["openai_compat", "ollama"])
        if not isinstance(raw, list):
            return ["openai_compat", "ollama"]
        valid = [item for item in raw if isinstance(item, str) and item in PROVIDER_DEFAULTS]
        return list(dict.fromkeys(valid))

    @fallback_order.setter
    def fallback_order(self, value: list[str]) -> None:
        if any(item not in PROVIDER_DEFAULTS for item in value):
            raise ValueError("Fallback order contains an unknown provider")
        self.set("fallback_order", list(dict.fromkeys(value)))

    @property
    def fast_provider(self) -> str:
        value = self._data.get("fast_provider", "ollama")
        return value if isinstance(value, str) and value in PROVIDER_DEFAULTS else "ollama"

    @fast_provider.setter
    def fast_provider(self, value: str) -> None:
        if value not in PROVIDER_DEFAULTS:
            raise ValueError("Unsupported fast-mode provider")
        self.set("fast_provider", value)

    @property
    def fast_mode_enabled(self) -> bool:
        return bool(self._data.get("fast_mode_enabled", False))

    @fast_mode_enabled.setter
    def fast_mode_enabled(self, value: bool) -> None:
        self.set("fast_mode_enabled", bool(value))

    @property
    def provider_timeout_seconds(self) -> float:
        value = self._data.get("provider_timeout_seconds", 45.0)
        try:
            result = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 45.0
        return min(max(result, 1.0), 300.0)

    @provider_timeout_seconds.setter
    def provider_timeout_seconds(self, value: float) -> None:
        if not 1 <= value <= 300:
            raise ValueError("Provider timeout must be between 1 and 300 seconds")
        self.set("provider_timeout_seconds", float(value))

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
