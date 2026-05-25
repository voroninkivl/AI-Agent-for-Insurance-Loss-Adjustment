from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from sentence_transformers import SentenceTransformer

from src.app.core.config import settings


E5_LARGE_MODEL_NAMES = {"intfloat/multilingual-e5-large"}


class ManualE5LargeModel:
    """Load multilingual-e5-large without transformers' safetensors slice path.

    In the local Windows runtime that path can crash inside torch storage
    materialization. Sequential tensor loading keeps the same model and pooling
    contract without changing the vector space.
    """

    def __init__(self, model_name: str, *, max_seq_length: int = 512, batch_size: int = 4) -> None:
        import torch
        from huggingface_hub import hf_hub_download
        from safetensors import safe_open
        from transformers import AutoConfig, AutoModel, AutoTokenizer

        local_files_only = _offline_mode_enabled()
        self.model_name = model_name
        self.max_seq_length = max_seq_length
        self.batch_size = batch_size
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=local_files_only)
        config = AutoConfig.from_pretrained(model_name, local_files_only=local_files_only)
        self.model = AutoModel.from_config(config, dtype=torch.float16)

        weights_path = hf_hub_download(
            repo_id=model_name,
            filename="model.safetensors",
            local_files_only=local_files_only,
        )
        state = self.model.state_dict()
        loaded_keys: set[str] = set()
        with safe_open(weights_path, framework="pt", device="cpu") as weights:
            for key in weights.keys():
                if key not in state:
                    continue
                tensor = weights.get_tensor(key)
                target = state[key]
                if target.shape != tensor.shape:
                    raise ValueError(
                        f"Unexpected tensor shape for {key}: got {tuple(tensor.shape)}, "
                        f"expected {tuple(target.shape)}"
                    )
                if target.is_floating_point():
                    tensor = tensor.to(dtype=target.dtype)
                target.copy_(tensor)
                loaded_keys.add(key)

        missing_keys = [
            key
            for key, value in self.model.state_dict().items()
            if key not in loaded_keys and value.is_floating_point()
        ]
        if missing_keys:
            raise ValueError(f"Missing model weights for {model_name}: {missing_keys[:5]}")

        self.model.to(self.device)
        self.model.eval()

    def encode(self, texts: str | list[str], *, normalize_embeddings: bool = True) -> Any:
        import numpy as np
        import torch
        import torch.nn.functional as functional

        single = isinstance(texts, str)
        batch_texts = [texts] if single else list(texts)
        vectors: list[np.ndarray] = []
        with torch.inference_mode():
            for start in range(0, len(batch_texts), self.batch_size):
                batch = batch_texts[start : start + self.batch_size]
                encoded = self.tokenizer(
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=self.max_seq_length,
                    return_tensors="pt",
                )
                encoded = {key: value.to(self.device) for key, value in encoded.items()}
                outputs = self.model(**encoded)
                attention_mask = encoded["attention_mask"].unsqueeze(-1).float()
                token_embeddings = outputs.last_hidden_state.float() * attention_mask
                summed = token_embeddings.sum(dim=1)
                counts = attention_mask.sum(dim=1).clamp(min=1)
                pooled = summed / counts
                if normalize_embeddings:
                    pooled = functional.normalize(pooled, p=2, dim=1)
                vectors.extend(pooled.cpu().numpy())
        result = np.stack(vectors)
        return result[0] if single else result


def _offline_mode_enabled() -> bool:
    return os.environ.get("HF_HUB_OFFLINE") == "1" or os.environ.get("TRANSFORMERS_OFFLINE") == "1"


class EmbeddingService:
    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = model_name or settings.embedding_model_name
        self.model = self._load_model(self.model_name)

    @staticmethod
    @lru_cache(maxsize=4)
    def _load_model(model_name: str) -> Any:
        if model_name in E5_LARGE_MODEL_NAMES:
            return ManualE5LargeModel(model_name)
        return SentenceTransformer(model_name)

    def embed_query(self, text: str) -> list[float]:
        vector = self.model.encode(
            f"query: {text}",
            normalize_embeddings=True,
        )
        return vector.tolist()

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        vectors = self.model.encode(
            [f"passage: {text}" for text in texts],
            normalize_embeddings=True,
        )
        return [vector.tolist() for vector in vectors]
