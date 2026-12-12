from typing import Protocol, TypeVar

from pydantic import BaseModel

OutputT = TypeVar("OutputT", bound=BaseModel)


class LLMProviderError(Exception):
    """A provider request could not produce a usable result."""


class LLMProviderTimeout(LLMProviderError):
    """A provider request exceeded its configured timeout."""


class StructuredOutputError(LLMProviderError):
    """A provider response could not be validated against its requested schema."""


class LLMProvider(Protocol):
    async def generate_structured_output(
        self, prompt: str, output_schema: type[OutputT]
    ) -> OutputT: ...

    async def generate_text(self, prompt: str) -> str: ...

    def get_provider_name(self) -> str: ...

    def get_model_name(self) -> str: ...

    async def health_check(self) -> bool: ...

    async def close(self) -> None: ...
