from typing import Any

import httpx
from pydantic import ValidationError

from app.core.config import Settings
from app.llm.provider import (
    LLMProviderError,
    LLMProviderTimeout,
    OutputT,
    StructuredOutputError,
)


class OllamaProvider:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings.validate_llm_configuration()
        if settings.llm_provider != "ollama":
            raise ValueError("OllamaProvider requires LLM_PROVIDER=ollama.")
        if settings.ollama_model is None:
            raise ValueError("OLLAMA_MODEL is required.")
        self._model = settings.ollama_model.strip()
        self._client = httpx.AsyncClient(
            base_url=settings.ollama_base_url.rstrip("/"),
            timeout=settings.llm_timeout_seconds,
            transport=transport,
        )

    async def generate_structured_output(
        self, prompt: str, output_schema: type[OutputT]
    ) -> OutputT:
        content = await self._request(prompt, output_schema.model_json_schema())
        try:
            return output_schema.model_validate_json(content)
        except ValidationError as exc:
            raise StructuredOutputError(
                "Ollama output did not match the requested schema."
            ) from exc

    async def generate_text(self, prompt: str) -> str:
        return await self._request(prompt)

    def get_provider_name(self) -> str:
        return "ollama"

    def get_model_name(self) -> str:
        return self._model

    async def health_check(self) -> bool:
        try:
            response = await self._client.get("/api/tags")
            response.raise_for_status()
            payload: Any = response.json()
            models = payload.get("models", []) if isinstance(payload, dict) else []
            return any(
                isinstance(model, dict)
                and isinstance(model.get("name"), str)
                and _model_matches(model["name"], self._model)
                for model in models
            )
        except (httpx.HTTPError, ValueError):
            return False

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, prompt: str, output_schema: dict[str, Any] | None = None) -> str:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }
        if output_schema is not None:
            payload["format"] = output_schema
        try:
            response = await self._client.post("/api/chat", json=payload)
            response.raise_for_status()
            result: Any = response.json()
            message = result.get("message") if isinstance(result, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, str) or not content.strip():
                if output_schema is not None:
                    raise StructuredOutputError("Ollama returned empty structured output.")
                raise LLMProviderError("Ollama returned an empty response.")
            return content
        except httpx.TimeoutException as exc:
            raise LLMProviderTimeout("Ollama request timed out.") from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError("Ollama is unavailable or rejected the request.") from exc
        except ValueError as exc:
            if output_schema is not None:
                raise StructuredOutputError("Ollama returned malformed structured output.") from exc
            raise LLMProviderError("Ollama returned an invalid response.") from exc


def _model_matches(available: str, configured: str) -> bool:
    if available == configured:
        return True
    return ":" not in configured and available == f"{configured}:latest"
