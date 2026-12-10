from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from pydantic import BaseModel, Field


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
    request_timeout_seconds: float = 45.0

    whisper_model_size: str = "base"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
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
        return self.data_dir / "memory.json"

    @property
    def permissions_file(self) -> Path:
        return self.data_dir / "permissions.json"


def setup_logging(config: AppConfig, level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger("nexus")
    if logger.handlers:
        return logger

    logger.setLevel(level)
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

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


config = AppConfig()
logger = setup_logging(config)
