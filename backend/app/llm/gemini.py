from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.llm.provider import (
    LLMProviderError,
    LLMProviderTimeout,
    OutputT,
    StructuredOutputError,
)

GenerateContent = Callable[[str, type[BaseModel] | None], Awaitable[str]]
HealthCheck = Callable[[], Awaitable[bool]]


class GeminiProvider:
    def __init__(
        self,
        settings: Settings,
        generate_content: GenerateContent | None = None,
        health_check: HealthCheck | None = None,
    ) -> None:
        settings.validate_llm_configuration()
        if settings.llm_provider != "gemini":
            raise ValueError("GeminiProvider requires LLM_PROVIDER=gemini.")
        if settings.gemini_model is None:
            raise ValueError("GEMINI_MODEL is required.")
        self._model = settings.gemini_model.strip()
        self._client: Any | None = None
        self._generate_content_override = generate_content
        self._health_check_override = health_check
        if generate_content is None or health_check is None:
            from google import genai
            from google.genai import types

            secret = settings.gemini_api_key
            if secret is None:
                raise ValueError("GEMINI_API_KEY is required.")
            self._client = genai.Client(
                api_key=secret.get_secret_value(),
                http_options=types.HttpOptions(timeout=int(settings.llm_timeout_seconds * 1000)),
            )

    async def generate_structured_output(
        self, prompt: str, output_schema: type[OutputT]
    ) -> OutputT:
        try:
            if self._generate_content_override is not None:
                content = await self._generate_content_override(prompt, output_schema)
            else:
                content = await self._generate(prompt, output_schema)
            if isinstance(content, output_schema):
                return content
            if not isinstance(content, str):
                return output_schema.model_validate(content)
            return output_schema.model_validate_json(content)
        except ValidationError as exc:
            raise StructuredOutputError(
                "Gemini output did not match the requested schema."
            ) from exc
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise LLMProviderTimeout("Gemini request timed out.") from exc
        except LLMProviderError:
            raise
        except Exception as exc:
            raise LLMProviderError("Gemini returned invalid structured output.") from exc

    async def generate_text(self, prompt: str) -> str:
        try:
            if self._generate_content_override is not None:
                return await self._generate_content_override(prompt, None)
            return await self._generate(prompt, None)
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise LLMProviderTimeout("Gemini request timed out.") from exc
        except LLMProviderError:
            raise
        except Exception as exc:
            raise LLMProviderError("Gemini could not generate text.") from exc

    def get_provider_name(self) -> str:
        return "gemini"

    def get_model_name(self) -> str:
        return self._model

    async def health_check(self) -> bool:
        try:
            if self._health_check_override is not None:
                return await self._health_check_override()
            client = self._require_client()
            await client.aio.models.get(model=self._model)
            return True
        except Exception:
            return False

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aio.aclose()

    async def _generate(self, prompt: str, output_schema: type[BaseModel] | None) -> Any:
        client = self._require_client()
        from google.genai import types

        config: Any = None
        if output_schema is not None:
            config = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_json_schema=output_schema.model_json_schema(),
            )
        response = await client.aio.models.generate_content(
            model=self._model,
            contents=prompt,
            config=config,
        )
        parsed = getattr(response, "parsed", None)
        if output_schema is not None and parsed is not None:
            return parsed
        if not isinstance(response.text, str) or not response.text.strip():
            if output_schema is not None:
                raise StructuredOutputError("Gemini returned empty structured output.")
            raise LLMProviderError("Gemini returned an empty response.")
        return response.text

    def _require_client(self) -> Any:
        if self._client is None:
            raise LLMProviderError("Gemini client is not initialized.")
        return self._client
