from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "sqlite:///./webhook_dispatcher.db"
    max_retries: int = 3
    request_timeout_seconds: float = 5.0

    model_config = {"env_file": ".env"}


settings = Settings()
