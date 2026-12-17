import time
from collections.abc import Callable, Sequence
from typing import Protocol

import httpx
from pydantic import BaseModel, ValidationError

EMBED_DIMENSIONS = 1024
BATCH_SIZE = 32
RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


class EmbeddingError(Exception):
    pass


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class EmbedResponse(BaseModel):
    embeddings: list[list[float]]


class OllamaEmbedder:
    def __init__(
        self,
        client: httpx.Client,
        model: str,
        dimensions: int = EMBED_DIMENSIONS,
        max_attempts: int = 3,
        backoff_seconds: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        timeout_seconds: float | None = None,
    ) -> None:
        self._client = client
        self._model = model
        self._timeout = timeout_seconds
        self._dimensions = dimensions
        self._max_attempts = max_attempts
        self._backoff_seconds = backoff_seconds
        self._sleep = sleep

    @property
    def model(self) -> str:
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            vectors.extend(self._embed_batch(texts[start : start + BATCH_SIZE]))
        return vectors

    def _embed_batch(self, batch: Sequence[str]) -> list[list[float]]:
        response = self._post({"model": self._model, "input": list(batch)})
        try:
            parsed = EmbedResponse.model_validate_json(response.content)
        except ValidationError as err:
            raise EmbeddingError(
                f"unexpected embedding response: {err.error_count()} errors"
            ) from err
        if len(parsed.embeddings) != len(batch):
            raise EmbeddingError(f"asked for {len(batch)} embeddings, got {len(parsed.embeddings)}")
        for vector in parsed.embeddings:
            if len(vector) != self._dimensions:
                raise EmbeddingError(
                    f"{self._model} returned {len(vector)} dimensions, expected {self._dimensions}"
                )
        return parsed.embeddings

    def _post(self, body: dict[str, object]) -> httpx.Response:
        last: str = ""
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = (
                    self._client.post("/api/embed", json=body)
                    if self._timeout is None
                    else self._client.post("/api/embed", json=body, timeout=self._timeout)
                )
            except httpx.TransportError as err:
                last = f"{type(err).__name__}: {err}"
            else:
                if response.status_code < 400:
                    return response
                last = f"HTTP {response.status_code}: {response.text[:200]}"
                if response.status_code not in RETRY_STATUSES:
                    break
            if attempt < self._max_attempts:
                self._sleep(self._backoff_seconds * 2 ** (attempt - 1))
        raise EmbeddingError(f"embedding with {self._model} failed: {last}")
