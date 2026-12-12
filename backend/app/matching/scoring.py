from __future__ import annotations

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity as sklearn_cosine_similarity


def cosine_similarity(left: np.ndarray, right: np.ndarray) -> float | None:
    left = np.asarray(left, dtype=np.float32)
    right = np.asarray(right, dtype=np.float32)
    if left.ndim != 1 or right.ndim != 1 or left.shape != right.shape:
        raise ValueError("Cosine similarity requires equal-sized one-dimensional vectors.")
    if not np.isfinite(left).all() or not np.isfinite(right).all():
        raise ValueError("Cosine similarity does not accept non-finite vector values.")
    if np.linalg.norm(left) <= 1e-12 or np.linalg.norm(right) <= 1e-12:
        return None
    score = float(sklearn_cosine_similarity(left.reshape(1, -1), right.reshape(1, -1))[0, 0])
    return max(-1.0, min(1.0, score))
