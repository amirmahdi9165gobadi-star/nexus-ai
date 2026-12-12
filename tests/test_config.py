from __future__ import annotations

from pathlib import Path

from nexus.config import AppSettings, AppConfig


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
