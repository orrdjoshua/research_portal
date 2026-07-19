from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # App
    APP_ENV: str = "dev"
    SECRET_KEY: str = "dev-secret-change-me"

    # Dependencies
    DATABASE_URL: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/research_portal"
    REDIS_URL: str = "redis://localhost:6379/0"
    QDRANT_URL: str = "http://localhost:11334"

    # Housekeeping / TTL
    SCRATCHPAD_TTL_HOURS: int = 72
    HOUSEKEEPING_SWEEP_SEC: int = 900

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


settings = Settings()
