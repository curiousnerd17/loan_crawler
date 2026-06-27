from __future__ import annotations

import hashlib
import re
from pathlib import Path


def file_sha256(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def text_fingerprint(text: str | None, max_tokens: int = 5000) -> str | None:
    """Stable semantic-ish fingerprint for renamed or minimally changed documents."""
    if not text:
        return None
    tokens = re.findall(r"[a-z0-9]{3,}", text.lower())
    if not tokens:
        return None
    selected = tokens[:max_tokens]
    shingles = [" ".join(selected[idx : idx + 5]) for idx in range(max(0, len(selected) - 4))]
    if not shingles:
        shingles = selected
    unique_shingles = sorted(set(shingles))
    payload = "\n".join(unique_shingles).encode("utf-8", errors="ignore")
    return hashlib.sha256(payload).hexdigest()
