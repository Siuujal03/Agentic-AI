from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Agentic Workforce Orchestration API"
    app_env: str = "development"
    database_url: str = "postgresql+psycopg://workforce:workforce@localhost:5432/workforce"
    llm_provider: Literal["gemini", "ollama"] = "gemini"
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str | None = None
    llm_timeout_seconds: float = 60.0

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    def validate_llm_configuration(self) -> None:
        if self.llm_timeout_seconds <= 0:
            raise ValueError("LLM_TIMEOUT_SECONDS must be greater than zero.")
        if self.llm_provider == "gemini":
            if self.gemini_api_key is None or not self.gemini_api_key.get_secret_value().strip():
                raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini.")
            if not self.gemini_model or not self.gemini_model.strip():
                raise ValueError("GEMINI_MODEL is required when LLM_PROVIDER=gemini.")
            return

        if not self.ollama_model or not self.ollama_model.strip():
            raise ValueError("OLLAMA_MODEL is required when LLM_PROVIDER=ollama.")
        parsed_url = urlparse(self.ollama_base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError("OLLAMA_BASE_URL must be an absolute HTTP or HTTPS URL.")


@lru_cache
def get_settings() -> Settings:
    return Settings()
