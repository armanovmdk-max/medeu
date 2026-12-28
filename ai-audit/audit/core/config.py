"""Settings from environment variables (prefix AUDIT_) and .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUDIT_", env_file=PROJECT_ROOT / ".env", extra="ignore")

    env: str = "prod"
    host: str = "127.0.0.1"
    port: int = 8100
    data_dir: Path = PROJECT_ROOT / "data"
    database_url: str | None = None
    log_level: str = "INFO"

    anthropic_api_key: SecretStr | None = None
    # Only for tests: the SDK would otherwise pick ANTHROPIC_BASE_URL from the shell.
    anthropic_base_url: str = "https://api.anthropic.com"
    secret_key: SecretStr | None = None

    cookie_secure: bool = False
    setup_token: SecretStr | None = None
    session_hours: int = 12

    max_upload_mb: int = Field(200, ge=1, le=2048)
    workers: int = Field(4, ge=2, le=32)  # one worker may wait for documents
    backup_hours: int = Field(24, ge=0)
    backup_keep: int = Field(14, ge=1)

    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.data_dir / 'audit.db').as_posix()}"

    @property
    def originals_dir(self) -> Path:
        return self.data_dir / "originals"

    @property
    def derived_dir(self) -> Path:
        return self.data_dir / "derived"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.originals_dir, self.derived_dir, self.backups_dir, self.data_dir / "logs"):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
