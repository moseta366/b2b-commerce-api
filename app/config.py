from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "B2B Commerce API"
    database_url: str = "sqlite:///./b2b.db"
    secret_key: str = "dev-only-secret-change-me-in-production-0123456789"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    require_seller_verification: bool = False  # KYB gate: only verified sellers can list products
    scrape_hourly_limit: int = 10  # scrape requests per company per hour
    tavily_api_key: str | None = None  # web search key (free tier)
    discovery_daily_limit: int = 15  # dealer-discovery jobs per company per day
    first_admin_email: str | None = None
    first_admin_password: str | None = None
    cors_origins: list[str] = ["*"]

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
