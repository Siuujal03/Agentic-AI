from app.core.config import Settings
from app.llm.gemini import GeminiProvider
from app.llm.ollama import OllamaProvider
from app.llm.provider import LLMProvider


def create_llm_provider(settings: Settings) -> LLMProvider:
    settings.validate_llm_configuration()
    if settings.llm_provider == "gemini":
        return GeminiProvider(settings)
    return OllamaProvider(settings)
