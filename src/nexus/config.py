"""Application configuration using Pydantic Settings."""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Global settings for NEXUS AI."""

    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=".env",
        extra="ignore",
    )

    app_name: str = "NEXUS AI"
    host: str = "127.0.0.1"
    port: int = 8765
    gemini_model: str = "gemini-2.5-flash"
    data_dir: Path = Path.home() / ".nexus_ai"
    memory_db_name: str = "memory.db"
    whisper_model: str = "base"
    tts_voice: str = "en-US-AriaNeural"
    require_tool_confirmation: bool = True

    @property
    def memory_db_path(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / self.memory_db_name


settings = Settings()
