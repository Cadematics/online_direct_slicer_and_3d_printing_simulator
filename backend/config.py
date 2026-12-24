"""Runtime configuration loaded from environment variables via pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """SaaS backend runtime settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    DATABASE_URL: str = "sqlite:///./iga_simulator.db"
    REDIS_URL: str | None = None
    JWT_SECRET: str = "dev-insecure-change-me-in-production-32b"
    ENV: Literal["dev", "prod"] = "dev"
    MAX_UPLOAD_MB: int = 25
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    ALLOW_ANON_SANDBOX: bool = True

    @property
    def cors_origins_list(self) -> list[str]:
        origins = [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]
        return origins or ["http://localhost:5173", "http://127.0.0.1:5173"]

    @property
    def max_upload_bytes(self) -> int:
        return max(self.MAX_UPLOAD_MB, 1) * 1024 * 1024


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime Settings instance."""
    return Settings()
