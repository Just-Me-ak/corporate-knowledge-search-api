"""Клиенты моделей.

Для Ollama используется нативный API (/api/chat, /api/embed): OpenAI-совместимый адрес /v1
игнорирует размер контекста в запросе, и модель молча работает с окном по умолчанию
(4096 токенов) — длинный промпт обрезается без предупреждения. Нативный API принимает
options.num_ctx на каждый запрос.

Для остальных серверов (vLLM, облачные API) — OpenAI-совместимый протокол."""

import logging
from functools import lru_cache

import httpx
import numpy as np

from app.config import get_settings

log = logging.getLogger(__name__)


def _ollama_root(url: str) -> str:
    url = url.rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


def _openai_base(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else url + "/v1"


class ModelError(RuntimeError):
    pass


class ChatModel:
    def __init__(self) -> None:
        s = get_settings()
        self.api = s.llm_api
        self.model = s.llm_model
        self.num_ctx = s.llm_num_ctx
        self.max_output = s.llm_max_output
        self.key = s.llm_api_key
        self.base = _ollama_root(s.llm_base_url) if self.api == "ollama" else _openai_base(s.llm_base_url)
        self.client = httpx.AsyncClient(timeout=s.llm_timeout)

    async def complete(self, messages: list[dict], json_mode: bool = False, temperature: float = 0.0) -> str:
        try:
            if self.api == "ollama":
                payload = {
                    "model": self.model,
                    "messages": messages,
                    "stream": False,
                    "options": {"num_ctx": self.num_ctx, "num_predict": self.max_output, "temperature": temperature},
                }
                if json_mode:
                    payload["format"] = "json"
                r = await self.client.post(f"{self.base}/api/chat", json=payload)
                r.raise_for_status()
                return r.json()["message"]["content"] or ""
            payload = {"model": self.model, "messages": messages, "temperature": temperature,
                       "max_tokens": self.max_output}
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
            r = await self.client.post(f"{self.base}/chat/completions", json=payload,
                                       headers={"Authorization": f"Bearer {self.key}"})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"] or ""
        except httpx.HTTPStatusError as e:
            raise ModelError(f"Модель {self.model} ответила ошибкой {e.response.status_code}: "
                             f"{e.response.text[:300]}") from e
        except httpx.HTTPError as e:
            raise ModelError(f"Модель {self.model} недоступна ({self.base}): {e}") from e


class Embedder:
    def __init__(self) -> None:
        s = get_settings()
        self.api = s.embed_api
        self.model = s.embed_model
        self.dim = s.embed_dim
        self.batch = s.embed_batch
        self.key = s.embed_api_key
        self.query_prefix = s.embed_query_prefix
        self.passage_prefix = s.embed_passage_prefix
        self.base = _ollama_root(s.embed_base_url) if self.api == "ollama" else _openai_base(s.embed_base_url)
        self.client = httpx.AsyncClient(timeout=120)

    async def _request(self, texts: list[str]) -> list[list[float]]:
        try:
            if self.api == "ollama":
                r = await self.client.post(f"{self.base}/api/embed",
                                           json={"model": self.model, "input": texts, "truncate": True})
                r.raise_for_status()
                return r.json()["embeddings"]
            r = await self.client.post(f"{self.base}/embeddings", json={"model": self.model, "input": texts},
                                       headers={"Authorization": f"Bearer {self.key}"})
            r.raise_for_status()
            return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        except httpx.HTTPStatusError as e:
            raise ModelError(f"Модель эмбеддингов {self.model} ответила ошибкой {e.response.status_code}: "
                             f"{e.response.text[:300]}") from e
        except httpx.HTTPError as e:
            raise ModelError(f"Модель эмбеддингов {self.model} недоступна ({self.base}): {e}") from e

    async def _embed(self, texts: list[str]) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for i in range(0, len(texts), self.batch):
            for emb in await self._request(texts[i: i + self.batch]):
                vec = np.asarray(emb, dtype=np.float32)
                if vec.shape[0] != self.dim:
                    raise ModelError(
                        f"Модель {self.model} вернула вектор размерности {vec.shape[0]}, а EMBED_DIM={self.dim}. "
                        f"Исправьте .env и пересоздайте базу."
                    )
                out.append(vec)
        return out

    async def embed_passages(self, texts: list[str]) -> list[np.ndarray]:
        return await self._embed([self.passage_prefix + t for t in texts])

    async def embed_query(self, text: str) -> np.ndarray:
        return (await self._embed([self.query_prefix + text]))[0]


class Reranker:
    """Кросс-энкодер через text-embeddings-inference (POST /rerank). Включается, если задан RERANK_URL."""

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    async def rerank(self, query: str, texts: list[str]) -> list[float]:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(f"{self.url}/rerank", json={"query": query, "texts": texts, "truncate": True})
            r.raise_for_status()
        scores = [0.0] * len(texts)
        for item in r.json():
            scores[item["index"]] = float(item["score"])
        return scores


def context_budget_chars() -> int:
    """Сколько символов контекста можно отдать модели, оставив место под инструкции и ответ."""
    s = get_settings()
    tokens = s.llm_num_ctx - s.llm_max_output - 700  # 700 — системный промпт и вопрос
    return max(2000, int(tokens * s.llm_chars_per_token))


@lru_cache
def get_embedder() -> Embedder:
    return Embedder()


@lru_cache
def get_chat() -> ChatModel:
    return ChatModel()


@lru_cache
def get_reranker() -> Reranker | None:
    url = get_settings().rerank_url
    return Reranker(url) if url else None
