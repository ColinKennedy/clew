"""Batch encoder interface used by the optional Korean model benchmark."""

import numpy as np
from numpy.typing import NDArray

class SentenceTransformer:
    def __init__(self, model_name_or_path: str) -> None: ...
    def encode(self, sentences: list[str]) -> NDArray[np.float32]: ...
