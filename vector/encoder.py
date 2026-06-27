from __future__ import annotations

import os
from functools import lru_cache
from typing import List

MODEL_NAME = os.getenv("SENTENCE_TRANSFORMER_MODEL", "all-MiniLM-L6-v2")


@lru_cache(maxsize=1)
def _model():
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:  # pragma: no cover - optional dependency.
        raise RuntimeError("SentenceTransformer model not available. Install sentence-transformers.") from exc
    return SentenceTransformer(MODEL_NAME)


def embed_texts(texts: List[str]):
    return _model().encode(texts, show_progress_bar=False)
