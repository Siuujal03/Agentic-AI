from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from importlib.metadata import version
from typing import Protocol

import numpy as np

EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
EMBEDDING_DIMENSION = 384


class SkillEncoder(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def model_revision(self) -> str: ...

    @property
    def encoder_version(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def encode(self, texts: Sequence[str]) -> np.ndarray: ...


class SentenceTransformerEncoder:
    def __init__(self) -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(
            EMBEDDING_MODEL_NAME,
            revision=EMBEDDING_MODEL_REVISION,
            device="cpu",
            trust_remote_code=False,
        )
        dimension = self._model.get_sentence_embedding_dimension()
        if dimension != EMBEDDING_DIMENSION:
            raise RuntimeError(
                f"The configured embedding model returned dimension {dimension}; "
                f"expected {EMBEDDING_DIMENSION}."
            )
        self._encoder_version = version("sentence-transformers")

    @property
    def model_name(self) -> str:
        return EMBEDDING_MODEL_NAME

    @property
    def model_revision(self) -> str:
        return EMBEDDING_MODEL_REVISION

    @property
    def encoder_version(self) -> str:
        return self._encoder_version

    @property
    def dimension(self) -> int:
        return EMBEDDING_DIMENSION

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        result = self._model.encode(
            list(texts),
            convert_to_numpy=True,
            normalize_embeddings=False,
            show_progress_bar=False,
        )
        return np.asarray(result, dtype=np.float32)


def normalize_skill_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s+", " ", normalized).strip()


def skill_embedding_text(name: str, description: str | None) -> str:
    normalized_name = normalize_skill_name(name)
    if description is None or not description.strip():
        return normalized_name
    normalized_description = re.sub(
        r"\s+",
        " ",
        unicodedata.normalize("NFKC", description).casefold(),
    ).strip()
    return f"{normalized_name}\n{normalized_description}"


def embedding_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
