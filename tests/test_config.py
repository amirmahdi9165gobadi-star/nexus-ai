from __future__ import annotations

from pathlib import Path

import pytest

from nexus.config import AppSettings, AppConfig


def test_clipboard_history_setting_is_opt_in_and_persists(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings(path)
    assert settings.clipboard_history_enabled is False
    settings.clipboard_history_enabled = True
    assert AppSettings(path).clipboard_history_enabled is True
    settings.clipboard_history_enabled = False
    assert AppSettings(path).clipboard_history_enabled is False


def test_app_settings_persist_without_credentials(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings(path)
    settings.model_name = "gemini-custom"
    settings.auto_speak = True
    settings.whisper_model_size = "small"
    settings.voice_record_seconds = 7.0
    settings.voice_language = "fa"
    settings.microphone_device = 2
    settings.tts_voices = {
        "fa": "fa-IR-FaridNeural",
        "tr": "tr-TR-AhmetNeural",
        "en": "en-US-GuyNeural",
    }
    loaded = AppSettings(path)
    assert loaded.model_name == "gemini-custom"
    assert loaded.auto_speak is True
    assert loaded.whisper_model_size == "small"
    assert loaded.voice_record_seconds == 7.0
    assert loaded.voice_language == "fa"
    assert loaded.microphone_device == 2
    assert loaded.tts_voices["fa"] == "fa-IR-FaridNeural"
    assert "api_key" not in path.read_text(encoding="utf-8").lower()


def test_provider_routing_settings_persist_without_keys(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    settings = AppSettings(settings_path)
    settings.primary_provider = "openai_compat"
    settings.fallback_order = ["ollama", "gemini"]
    settings.fast_mode_enabled = True
    settings.fast_provider = "ollama"
    settings.provider_timeout_seconds = 17.0
    settings.set_provider_config(
        "openai_compat",
        {"enabled": True, "base_url": "https://api.example.test/v1", "model": "test-model"},
    )
    data = settings_path.read_text(encoding="utf-8")
    assert "api_key" not in data and "mock-key" not in data
    loaded = AppSettings(settings_path)
    assert loaded.primary_provider == "openai_compat"
    assert loaded.fallback_order == ["ollama", "gemini"]
    assert loaded.fast_mode_enabled and loaded.fast_provider == "ollama"
    assert loaded.provider_timeout_seconds == 17.0
    assert loaded.get_provider_config("openai_compat")["model"] == "test-model"


def test_voice_and_file_scope_settings_are_bounded_and_persist(tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    settings = AppSettings(settings_file)
    assert settings.voice_record_seconds == 25.0
    assert settings.voice_trailing_silence_seconds == 1.2
    assert settings.allowed_file_directories == [
        str(Path.home() / "Downloads"),
        str(Path.home() / "Desktop"),
    ]
    settings.voice_record_seconds = 18.0
    settings.voice_trailing_silence_seconds = 0.8
    settings.allowed_file_directories = [str(tmp_path / "safe")]
    loaded = AppSettings(settings_file)
    assert loaded.voice_record_seconds == 18.0
    assert loaded.voice_trailing_silence_seconds == 0.8
    assert loaded.allowed_file_directories == [str(tmp_path / "safe")]
    with pytest.raises(ValueError):
        settings.voice_record_seconds = 26.0
    with pytest.raises(ValueError):
        settings.voice_trailing_silence_seconds = 0.1


def test_failed_settings_write_rolls_back_in_memory_value(monkeypatch, tmp_path: Path) -> None:
    settings = AppSettings(tmp_path / "settings.json")
    monkeypatch.setattr(settings, "_save", lambda: (_ for _ in ()).throw(OSError("disk error")))
    try:
        settings.model_name = "gemini-changed"
    except OSError:
        pass
    else:
        raise AssertionError("Persistence failure should be reported")
    assert settings.model_name == "gemini-2.5-flash"


def test_config_paths_follow_local_app_data(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    config = AppConfig()
    assert config.database_file == tmp_path / "NexusAI" / "nexus.db"
    assert config.memory_file == tmp_path / "NexusAI" / "memory.json"
