from __future__ import annotations

import json
from pathlib import Path
import uuid

from qdrant_client.http.models import PointStruct

from src.app.core.config import settings
from src.app.services.embeddings import EmbeddingService
from src.app.services.qdrant_service import QdrantService


def make_qdrant_point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


class RagIngestionService:
    def __init__(self) -> None:
        self.embedding_service = EmbeddingService()
        self.qdrant = QdrantService()

    def _resolve_path(self, file_path: str) -> Path:
        return Path(settings.local_assets_root) / file_path if not file_path.startswith("/") else Path(file_path)

    def ingest_knowledge_base(
            self,
            file_path: str,
            collection_name: str,
            assistant_scope: str,
            product_line: str | None = None,
            force_recreate: bool = False,
    ) -> None:
        path = self._resolve_path(file_path)
        chunks = json.loads(path.read_text(encoding="utf-8"))
        if not chunks:
            return

        vectors = self.embedding_service.embed_passages([chunk["text"] for chunk in chunks])
        vector_size = len(vectors[0])

        if force_recreate:
            try:
                self.qdrant.client.delete_collection(collection_name)
            except Exception:
                pass

        self.qdrant.ensure_collection(collection_name=collection_name, vector_size=vector_size)

        existing_count = self.qdrant.client.count(collection_name=collection_name, exact=True).count
        if existing_count > 0 and not force_recreate:
            return

        points: list[PointStruct] = []
        for idx, (chunk, vector) in enumerate(zip(chunks, vectors, strict=False), start=1):
            payload = {
                "chunk_id": chunk["chunk_id"],
                "document_id": chunk.get("document_id", chunk["chunk_id"]),
                "document_title": chunk.get("document_title", chunk.get("title")),
                "title": chunk.get("title"),
                "text": chunk["text"],
                "keywords": chunk.get("keywords", []),
                "doc_type": chunk.get("doc_type", "policy_rule"),
                "section": chunk.get("section"),
                "article": chunk.get("article"),
                "chunk_index": chunk.get("chunk_index", idx),
                "storage_bucket": chunk.get("storage_bucket"),
                "storage_key": chunk.get("storage_key"),
                "storage_url": chunk.get("storage_url"),
                "checksum": chunk.get("checksum"),
                "assistant_scope": assistant_scope,
                "product_line": product_line,
                **chunk.get("metadata", {}),
            }
            points.append(
                PointStruct(
                    id=make_qdrant_point_id(chunk["chunk_id"]),
                    vector=vector,
                    payload=payload,
                )
            )

        self.qdrant.client.upsert(collection_name=collection_name, points=points)

    def ingest_all(self, knowledge_bases: list) -> None:
        if not settings.rag_auto_ingest:
            return
        for kb in knowledge_bases:
            self.ingest_knowledge_base(
                file_path=kb.file_path,
                collection_name=kb.collection_name,
                assistant_scope=kb.assistant_scope,
                product_line=kb.product_line,
                force_recreate=False,
            )
