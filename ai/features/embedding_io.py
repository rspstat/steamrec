"""임베딩 아티팩트(appids + embeddings 행렬 npz) 읽기/쓰기."""

import os
from pathlib import Path

import numpy as np


def load_embeddings(path: Path) -> dict[int, np.ndarray]:
    """파일이 없으면 빈 dict."""
    if not path.exists():
        return {}
    with np.load(path) as data:  # 닫지 않으면 Windows에서 같은 파일을 교체할 수 없다
        return {int(a): v for a, v in zip(data["appids"], data["embeddings"])}


def save_embeddings(path: Path, vectors: dict[int, np.ndarray]) -> None:
    """임시 파일에 쓴 뒤 교체한다 — 저장 도중 중단돼도 기존 파일이 깨지지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        np.savez(
            f,
            appids=np.array(list(vectors), dtype=np.int64),
            embeddings=np.array(list(vectors.values()), dtype=np.float32),
        )
    os.replace(tmp, path)
