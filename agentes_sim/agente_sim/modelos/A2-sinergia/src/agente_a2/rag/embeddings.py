"""Geradores de embeddings.

* ``SentenceTransformerEmbedder`` — padrão local em CPU (paraphrase-multilingual-MiniLM-L12-v2, 384 dim).
  Para e5 (``intfloat/multilingual-e5-*``) use os prefixos query:/passage:.
* ``ApiEmbedder`` — provedor HTTP externo compatível com OpenAI ``/v1/embeddings``
  (ex.: Gemini API, OpenAI, OpenRouter, Jina, Voyage), ideal para deploy web sem PyTorch.
* ``HashingEmbedder`` — determinístico, sem download; usado em testes, CI e fallback leve.
  Não é semântico (n-gramas de caracteres), então o BM25 faz o trabalho pesado.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import time
from typing import Any, Protocol

from ..texto import dobrar

transporte_http: Any = None  # os testes podem injetar um httpx.BaseTransport falso


class Embedder(Protocol):
    nome: str
    dim: int

    def embed_documentos(self, textos: list[str]) -> list[list[float]]: ...

    def embed_consulta(self, texto: str) -> list[float]: ...


def _normalizar_l2(vetor: list[float]) -> list[float]:
    norma = math.sqrt(sum(x * x for x in vetor)) or 1.0
    return [float(x) / norma for x in vetor]


class SentenceTransformerEmbedder:
    def __init__(self, modelo: str, dim: int = 384):
        from sentence_transformers import SentenceTransformer  # import tardio

        self.nome = modelo
        self._modelo = SentenceTransformer(modelo)
        self.dim = int(self._modelo.get_sentence_embedding_dimension() or dim)
        e5 = "e5" in modelo.lower()
        self._pref_doc = "passage: " if e5 else ""
        self._pref_q = "query: " if e5 else ""

    def embed_documentos(self, textos: list[str]) -> list[list[float]]:
        vetores = self._modelo.encode(
            [self._pref_doc + t for t in textos], normalize_embeddings=True, batch_size=32
        )
        return [v.tolist() for v in vetores]

    def embed_consulta(self, texto: str) -> list[float]:
        return self._modelo.encode(self._pref_q + texto, normalize_embeddings=True).tolist()


class ApiEmbedder:
    """Cliente HTTP para endpoints compatíveis com OpenAI `/v1/embeddings`."""

    def __init__(
        self,
        modelo: str,
        dim: int = 384,
        *,
        url_base: str = "https://api.openai.com/v1",
        api_key: str = "",
        timeout_s: float = 20.0,
        transporte: Any = None,
    ):
        chave = (api_key or "").strip()
        if not chave:
            raise ValueError("EMBEDDINGS_API_KEY é obrigatória quando EMBEDDINGS_PROVEDOR=api.")
        self.nome = modelo
        self.dim = dim
        self._url = f"{url_base.rstrip('/')}/embeddings"
        self._api_key = chave
        self._timeout_s = timeout_s
        self._transporte = transporte
        self._enviar_dim = os.environ.get("EMBEDDINGS_ENVIAR_DIM", "1") != "0"

    def _chamar(self, entradas: list[str]) -> list[list[float]]:
        import httpx

        if not entradas:
            return []
        corpo: dict[str, Any] = {"model": self.nome, "input": entradas}
        if self._enviar_dim and self.dim > 0:
            corpo["dimensions"] = self.dim
        t = self._transporte if self._transporte is not None else transporte_http
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        with httpx.Client(timeout=self._timeout_s, transport=t) as cli:
            for tentativa in range(4):
                resp = cli.post(self._url, json=corpo, headers=headers)
                if resp.status_code not in (429, 503) or tentativa == 3 or t is not None:
                    break
                atraso = min(float(resp.headers.get("Retry-After") or (2**tentativa)), 10.0)
                time.sleep(atraso)
        resp.raise_for_status()
        dados = resp.json()
        itens = sorted(dados.get("data") or [], key=lambda x: x.get("index", 0))
        vetores = [_normalizar_l2(list(item["embedding"])) for item in itens]
        if len(vetores) != len(entradas):
            raise ValueError(f"Quantidade de embeddings ({len(vetores)}) diferente da entrada ({len(entradas)}).")
        if vetores:
            self.dim = len(vetores[0])
        return vetores

    def embed_documentos(self, textos: list[str]) -> list[list[float]]:
        saida: list[list[float]] = []
        for i in range(0, len(textos), 64):
            saida.extend(self._chamar(textos[i : i + 64]))
        return saida

    def embed_consulta(self, texto: str) -> list[float]:
        return self._chamar([texto])[0]


class HashingEmbedder:
    def __init__(self, dim: int = 384):
        self.nome = f"hashing-{dim}"
        self.dim = dim

    def _vetor(self, texto: str) -> list[float]:
        v = [0.0] * self.dim
        t = dobrar(texto)
        palavras = re.findall(r"[a-z0-9]+", t)
        feats = palavras + [f"#{p[i:i + 4]}" for p in palavras if len(p) > 4 for i in range(len(p) - 3)]
        for f in feats:
            h = int(hashlib.md5(f.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0 if (h >> 8) & 1 else -1.0
        return _normalizar_l2(v)

    def embed_documentos(self, textos: list[str]) -> list[list[float]]:
        return [self._vetor(t) for t in textos]

    def embed_consulta(self, texto: str) -> list[float]:
        return self._vetor(texto)


def criar_embedder(
    provedor: str,
    modelo: str,
    dim: int,
    *,
    url_base: str = "https://api.openai.com/v1",
    api_key: str = "",
    timeout_s: float = 20.0,
) -> Embedder:
    if provedor == "hashing":
        return HashingEmbedder(dim)
    if provedor == "sentence_transformers":
        return SentenceTransformerEmbedder(modelo, dim)
    if provedor in ("api", "openai_compat"):
        return ApiEmbedder(modelo, dim, url_base=url_base, api_key=api_key, timeout_s=timeout_s)
    raise ValueError(f"EMBEDDINGS_PROVEDOR desconhecido: {provedor}")
