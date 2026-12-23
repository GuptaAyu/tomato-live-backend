from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "postgresql://tomato:tomato@localhost:5432/tomato"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = Field(min_length=32)
    webhook_secret: str
    eval_enabled: bool = False
    worker_enabled: bool = True
    dispatch_radius_km: float = Field(default=5, gt=0, le=50)
    offer_seconds: int = Field(default=30, ge=1)
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"


settings = Settings()
