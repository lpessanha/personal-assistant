from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables or .env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_token: str = "dev-token"
    ntfy_url: str = "https://ntfy.sh"
    ntfy_topic: str = "planner-dev"
    timezone: str = "America/Sao_Paulo"
    notify_minutes_before: int = 10
    morning_briefing_time: str = "08:00"
    database_url: str = "sqlite:///./planner.db"


settings = Settings()
