from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Database
    database_url: str = "postgresql://proof:proof@localhost:5432/proof_db"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Security
    admin_token: str = "change-me-in-production"
    secret_key: str = "change-me-in-production"

    # App
    app_env: str = "development"
    log_level: str = "INFO"

    # Feature flags
    escrow_enabled: bool = False

    # Receipt settings
    receipt_max_age_seconds: int = 86400  # 24 hours

    # Rate limits (per hour)
    rate_limit_receipts_per_hour: int = 100
    rate_limit_ratings_per_hour: int = 50
    rate_limit_registrations_per_hour: int = 10

    # Trust scoring
    unilateral_weight: float = 0.35
    bilateral_weight: float = 0.85
    platform_verified_weight: float = 1.00
    time_decay_days: int = 90  # half-life for time decay

    class Config:
        env_file = ".env"


@lru_cache()
def get_settings() -> Settings:
    return Settings()
