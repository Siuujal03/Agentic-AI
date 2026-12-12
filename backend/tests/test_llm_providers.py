import asyncio
import json

import httpx
import pytest
from app.core.config import Settings
from app.llm.factory import create_llm_provider
from app.llm.gemini import GeminiProvider
from app.llm.ollama import OllamaProvider
from app.llm.provider import LLMProviderError, LLMProviderTimeout, StructuredOutputError
from pydantic import BaseModel


class ExampleOutput(BaseModel):
    value: int


def ollama_settings(**overrides: object) -> Settings:
    return Settings(
        _env_file=None,
        llm_provider="ollama",
        ollama_model="test-model",
        **overrides,
    )


def test_gemini_adapter_uses_common_structured_and_text_contract() -> None:
    async def generate(prompt: str, schema: type[BaseModel] | None) -> str:
        if schema is not None:
            assert prompt == "structured"
            return '{"value": 7}'
        return "plain response"

    async def healthy() -> bool:
        return True

    provider = GeminiProvider(
        Settings(
            _env_file=None,
            llm_provider="gemini",
            gemini_api_key="test-only-key",
            gemini_model="test-model",
        ),
        generate_content=generate,
        health_check=healthy,
    )
    result = asyncio.run(provider.generate_structured_output("structured", ExampleOutput))

    assert result == ExampleOutput(value=7)
    assert asyncio.run(provider.generate_text("plain")) == "plain response"
    assert (provider.get_provider_name(), provider.get_model_name()) == ("gemini", "test-model")
    assert asyncio.run(provider.health_check()) is True


def test_gemini_adapter_rejects_malformed_structured_output() -> None:
    async def malformed(prompt: str, schema: type[BaseModel] | None) -> str:
        return "{bad json"

    async def healthy() -> bool:
        return True

    provider = GeminiProvider(
        Settings(
            _env_file=None,
            llm_provider="gemini",
            gemini_api_key="test-only-key",
            gemini_model="test-model",
        ),
        generate_content=malformed,
        health_check=healthy,
    )

    with pytest.raises(StructuredOutputError):
        asyncio.run(provider.generate_structured_output("prompt", ExampleOutput))


def test_ollama_adapter_uses_schema_json_and_common_contract() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "test-model:latest"}]})
        body = json.loads(request.content)
        if "format" in body:
            assert body["format"]["title"] == "ExampleOutput"
        return httpx.Response(200, json={"message": {"content": '{"value": 9}'}})

    provider = OllamaProvider(ollama_settings(), transport=httpx.MockTransport(handle))
    result = asyncio.run(provider.generate_structured_output("structured", ExampleOutput))

    assert result == ExampleOutput(value=9)
    assert asyncio.run(provider.generate_text("plain")) == '{"value": 9}'
    assert (provider.get_provider_name(), provider.get_model_name()) == ("ollama", "test-model")
    assert asyncio.run(provider.health_check()) is True
    assert len(requests) == 3
    asyncio.run(provider.close())


def test_ollama_adapter_retries_are_parser_owned_and_invalid_json_is_reported() -> None:
    provider = OllamaProvider(
        ollama_settings(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"message": {"content": "{bad json"}})
        ),
    )
    with pytest.raises(StructuredOutputError):
        asyncio.run(provider.generate_structured_output("prompt", ExampleOutput))
    asyncio.run(provider.close())


def test_ollama_timeout_and_unavailable_service_are_explicit() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("test timeout")

    timeout_provider = OllamaProvider(ollama_settings(), transport=httpx.MockTransport(timeout))
    with pytest.raises(LLMProviderTimeout):
        asyncio.run(timeout_provider.generate_text("prompt"))
    asyncio.run(timeout_provider.close())

    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unavailable")

    unavailable_provider = OllamaProvider(
        ollama_settings(), transport=httpx.MockTransport(unavailable)
    )
    with pytest.raises(LLMProviderError):
        asyncio.run(unavailable_provider.generate_text("prompt"))
    assert asyncio.run(unavailable_provider.health_check()) is False
    asyncio.run(unavailable_provider.close())


def test_startup_configuration_requires_only_selected_provider_settings() -> None:
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        create_llm_provider(Settings(_env_file=None, llm_provider="gemini"))

    settings = ollama_settings()
    provider = create_llm_provider(settings)
    assert isinstance(provider, OllamaProvider)
    asyncio.run(provider.close())


def test_fastapi_lifespan_initializes_only_the_configured_provider(monkeypatch) -> None:
    from app.main import app

    settings = ollama_settings()
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    monkeypatch.setattr(
        "app.main.settings",
        settings.model_copy(update={"database_url": "sqlite://"}),
    )

    async def verify_lifespan() -> None:
        async with app.router.lifespan_context(app):
            assert isinstance(app.state.llm_provider, OllamaProvider)
            assert app.state.llm_provider.get_provider_name() == "ollama"
            assert app.state.workflow_checkpointer is not None

    asyncio.run(verify_lifespan())


def test_fastapi_lifespan_rejects_missing_selected_provider_configuration(monkeypatch) -> None:
    from app.main import app

    monkeypatch.setattr(
        "app.main.get_settings",
        lambda: Settings(_env_file=None, llm_provider="gemini"),
    )

    async def start_without_configuration() -> None:
        async with app.router.lifespan_context(app):
            pytest.fail("Application startup should reject missing Gemini configuration.")

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        asyncio.run(start_without_configuration())
