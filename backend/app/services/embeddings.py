"""Embedding service: nomic-embed-text via Ollama, cosine-normalized float32."""
import httpx
import numpy as np

from app.core.config import get_settings


def embed_texts(texts: list[str]) -> np.ndarray:
    """Return (n, dim) float32 array, L2-normalized rows."""
    s = get_settings()
    r = httpx.post(
        f"{s.ollama_url}/api/embed",
        json={"model": s.embed_model, "input": texts},
        timeout=120,
    )
    r.raise_for_status()
    vecs = np.asarray(r.json()["embeddings"], dtype=np.float32)
    return normalize(vecs)


def embed_text(text: str) -> np.ndarray:
    return embed_texts([text])[0]


def normalize(vecs: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vecs, axis=-1, keepdims=True)
    norms[norms == 0] = 1.0
    return vecs / norms


def to_blob(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)
