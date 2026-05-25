from __future__ import annotations

from collections import defaultdict

from src.app.core.config import settings
from src.app.services.embeddings import EmbeddingService
from src.app.services.qdrant_service import QdrantService


PAYLOAD_METADATA_KEYS = (
    "doc_id",
    "source",
    "source_url",
    "source_status",
    "case_id",
    "domain",
    "insurance_type",
    "insurance_product",
    "topic",
    "scenario_type",
    "risk_level",
    "decision_label",
    "incident_date",
    "synthetic",
    "storage_bucket",
    "storage_key",
    "storage_url",
    "checksum",
    "source_storage_bucket",
    "source_storage_key",
    "source_storage_url",
    "source_checksum",
    "decision_support",
    "applies_to",
)


class Retriever:
    def __init__(self) -> None:
        self.embedding_service = EmbeddingService()
        self.qdrant = QdrantService()

    def search(
        self,
        *,
        collection_name: str,
        query: str,
        assistant_scope: str,
        product_line: str | None,
        top_k: int | None = None,
        top_k_raw: int | None = None,
        max_chunks_per_document: int | None = None,
        doc_type_filter: list[str] | None = None,
    ) -> list[dict]:
        from qdrant_client.http.models import FieldCondition, Filter, MatchAny, MatchValue

        query_vector = self.embedding_service.embed_query(query)
        top_k_final = top_k or settings.rag_top_k_final
        top_k_initial = max(top_k_raw or settings.rag_top_k_raw, top_k_final)
        max_per_doc = max_chunks_per_document or settings.rag_max_chunks_per_document

        conditions = [FieldCondition(key="assistant_scope", match=MatchValue(value=assistant_scope))]
        if product_line:
            conditions.append(FieldCondition(key="product_line", match=MatchValue(value=product_line)))
        if doc_type_filter:
            doc_type_match = (
                MatchValue(value=doc_type_filter[0])
                if len(doc_type_filter) == 1
                else MatchAny(any=doc_type_filter)
            )
            conditions.append(FieldCondition(key="doc_type", match=doc_type_match))

        query_filter = Filter(must=conditions)
        if hasattr(self.qdrant.client, "search"):
            search_result = self.qdrant.client.search(
                collection_name=collection_name,
                query_vector=query_vector,
                query_filter=query_filter,
                limit=top_k_initial,
                with_payload=True,
            )
        else:
            search_result = self.qdrant.client.query_points(
                collection_name=collection_name,
                query=query_vector,
                query_filter=query_filter,
                limit=top_k_initial,
                with_payload=True,
            ).points

        grouped_counts: dict[str, int] = defaultdict(int)
        final_hits: list[dict] = []

        for point in search_result:
            payload = point.payload or {}
            document_id = str(payload.get("document_id") or payload.get("chunk_id"))
            if grouped_counts[document_id] >= max_per_doc:
                continue
            grouped_counts[document_id] += 1
            final_hits.append(
                {
                    "chunk_id": str(payload.get("chunk_id") or point.id),
                    "document_id": document_id,
                    "document_title": str(payload.get("document_title") or payload.get("title") or ""),
                    "title": str(payload.get("title") or ""),
                    "text": str(payload.get("text") or ""),
                    "score": float(point.score or 0.0),
                    "keywords": payload.get("keywords", []),
                    "doc_type": payload.get("doc_type"),
                    "section": payload.get("section"),
                    "article": payload.get("article"),
                    "chunk_index": payload.get("chunk_index"),
                    "metadata": {
                        key: payload.get(key)
                        for key in PAYLOAD_METADATA_KEYS
                        if payload.get(key) not in (None, "", [])
                    },
                }
            )
            if len(final_hits) >= top_k_final:
                break

        return final_hits
