from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PFC Arsenal Dzerzhinsk"
    secret_key: str = "dev-secret-change-me"
    bot_internal_token: str = "dev-bot-internal-token"
    database_url: str = f"sqlite:///{(ROOT_DIR / 'data' / 'rpe.db').as_posix()}"
    backup_dir: str = ""
    backup_keep_days: int = 14
    public_base_url: str = "http://127.0.0.1:8000"
    bot_token: str = ""
    bot_username: str = ""
    default_timezone: str = "Europe/Minsk"
    api_base_url: str = "http://127.0.0.1:8000"
    access_token_expire_minutes: int = 60 * 12
    cookie_name: str = "rpe_session"
    seed_admin_email: str = "admin@club.local"
    seed_admin_password: str = ""
    seed_coach_email: str = "osnova@club.local"
    seed_coach_password: str = ""
    seed_reserve_email: str = "dubl@club.local"
    seed_reserve_password: str = ""

    def model_post_init(self, __context) -> None:
        if self.database_url.startswith("sqlite:///./"):
            relative = self.database_url.replace("sqlite:///./", "", 1)
            object.__setattr__(self, "database_url", f"sqlite:///{(ROOT_DIR / relative).as_posix()}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
