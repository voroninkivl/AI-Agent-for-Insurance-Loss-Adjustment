from __future__ import annotations

from qdrant_client import QdrantClient
from qdrant_client.http.models import Distance, VectorParams

from src.app.core.config import settings


class QdrantService:
    def __init__(self) -> None:
        kwargs = {
            "url": settings.qdrant_url,
            "check_compatibility": False,
            "prefer_grpc": False,
            "timeout": 60,
            "trust_env": False,
        }
        if settings.qdrant_api_key:
            kwargs["api_key"] = settings.qdrant_api_key
        self.client = QdrantClient(**kwargs)

    def ensure_collection(self, collection_name: str, vector_size: int) -> None:
        existing = {collection.name for collection in self.client.get_collections().collections}
        if collection_name in existing:
            return
        self.client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
        )
