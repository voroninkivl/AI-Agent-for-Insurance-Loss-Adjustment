from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def load_env_file(path: Path | None) -> None:
    if path is None or not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


PROJECT_ROOT = Path(__file__).resolve().parents[4]
APP_ROOT = PROJECT_ROOT / "app"
load_env_file(APP_ROOT / ".env.local")
load_env_file(PROJECT_ROOT / ".env")

from src.app.core.config import settings  # noqa: E402
from src.app.db.base import init_db  # noqa: E402
from src.app.services import db_ops  # noqa: E402
from src.app.services.document_uploads import storage_url_for  # noqa: E402
from src.app.services.minio_service import MinioService  # noqa: E402


TARGETS = {
    "auto": {
        "assistant_scope": "AUTO_INSURANCE_AGENT",
        "product_line": "auto",
        "collection_name": "auto_insurance_chunks",
        "chunk_prefix": "auto_norm",
    },
    "medical": {
        "assistant_scope": "MEDICAL_INSURANCE_AGENT",
        "product_line": "medical",
        "collection_name": "medical_insurance_chunks",
        "chunk_prefix": "medical_norm",
    },
}

DOMAIN_TARGETS = {
    "auto": ("auto",),
    "medical": ("medical",),
    "general": ("auto", "medical"),
}


def make_qdrant_point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Импортировать нормативные документы для document_search: загрузить текстовые фрагменты в S3, "
            "сохранить ссылки и метаданные в PostgreSQL, проиндексировать фрагменты в Qdrant."
        )
    )
    parser.add_argument(
        "--corpus-dir",
        default=str(PROJECT_ROOT / "insurance_norms_rag_corpus_ru"),
        help="Папка корпуса с sources_manifest.json, markdown/ и jsonl/norms_chunks_for_rag.jsonl.",
    )
    parser.add_argument("--env-file", default=None, help="Дополнительный .env-файл.")
    parser.add_argument("--domain", choices=["auto", "medical"], action="append", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-s3", action="store_true")
    parser.add_argument("--skip-db", action="store_true")
    parser.add_argument("--skip-vector", action="store_true")
    parser.add_argument("--force-recreate-collections", action="store_true")
    parser.add_argument("--limit", type=int, default=None, help="Ограничить число исходных chunk-строк для обработки.")
    return parser


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw_line.strip():
            continue
        try:
            row = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"line {line_number}: invalid JSON: {exc}") from exc
        row["_line_number"] = line_number
        rows.append(row)
    return rows


def load_manifest(corpus_dir: Path) -> dict[str, dict[str, Any]]:
    manifest_path = corpus_dir / "sources_manifest.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        str(source["doc_id"]): source
        for source in payload.get("sources", [])
        if source.get("doc_id")
    }


def validate_rows(rows: list[dict[str, Any]], manifest_by_doc: dict[str, dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    required_fields = {"chunk_id", "doc_id", "document_title", "domain", "section", "text"}
    seen_chunk_ids = Counter(row.get("chunk_id") for row in rows)
    for chunk_id, count in seen_chunk_ids.items():
        if chunk_id and count > 1:
            errors.append(f"duplicate chunk_id={chunk_id!r}: {count} rows")

    for row in rows:
        line_number = row.get("_line_number", "?")
        missing = sorted(required_fields - set(row))
        if missing:
            errors.append(f"line {line_number}: missing required fields: {missing}")
        domain = row.get("domain")
        if domain not in DOMAIN_TARGETS:
            errors.append(f"line {line_number}: unsupported domain={domain!r}")
        if row.get("doc_id") not in manifest_by_doc:
            errors.append(f"line {line_number}: doc_id={row.get('doc_id')!r} is absent in sources_manifest.json")
        if not str(row.get("text") or "").strip():
            errors.append(f"line {line_number}: empty text")
    return errors


def build_source_storage_map(
    *,
    corpus_dir: Path,
    manifest_by_doc: dict[str, dict[str, Any]],
    minio: MinioService | None,
    dry_run: bool,
    skip_s3: bool,
) -> dict[str, dict[str, str | None]]:
    result: dict[str, dict[str, str | None]] = {}
    for doc_id in sorted(manifest_by_doc):
        markdown_path = corpus_dir / "markdown" / f"{doc_id}.md"
        object_key = f"knowledge-documents/sources/{doc_id}.md"
        checksum = None
        if markdown_path.exists() and not dry_run and not skip_s3 and minio:
            checksum = minio.upload_file(
                local_path=markdown_path,
                object_key=object_key,
                bucket_name=settings.minio_bucket,
            )
        result[doc_id] = {
            "source_storage_bucket": settings.minio_bucket,
            "source_storage_key": object_key if markdown_path.exists() else None,
            "source_storage_url": storage_url_for(settings.minio_bucket, object_key) if markdown_path.exists() else None,
            "source_checksum": checksum,
        }
    return result


def build_target_chunks(
    *,
    rows: list[dict[str, Any]],
    manifest_by_doc: dict[str, dict[str, Any]],
    source_storage: dict[str, dict[str, str | None]],
    selected_domains: set[str] | None,
    minio: MinioService | None,
    dry_run: bool,
    skip_s3: bool,
) -> dict[str, list[dict[str, Any]]]:
    chunks_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    selected_targets = selected_domains or set(TARGETS)
    for row_index, row in enumerate(rows, start=1):
        source_domain = row["domain"]
        for target_name in DOMAIN_TARGETS[source_domain]:
            if target_name not in selected_targets:
                continue
            target = TARGETS[target_name]
            base_chunk_id = row["chunk_id"]
            chunk_id = f"{target['chunk_prefix']}__{base_chunk_id}"
            object_key = f"knowledge-documents/chunks/{target['assistant_scope']}/{row['doc_id']}/{chunk_id}.txt"
            rendered_text = render_chunk_text(row, manifest_by_doc[row["doc_id"]])
            checksum = None
            if not dry_run and not skip_s3 and minio:
                checksum = minio.upload_bytes(
                    data=rendered_text.encode("utf-8"),
                    object_key=object_key,
                    content_type="text/plain; charset=utf-8",
                    bucket_name=settings.minio_bucket,
                )

            source_links = source_storage.get(row["doc_id"], {})
            metadata = {
                "doc_id": row["doc_id"],
                "original_chunk_id": base_chunk_id,
                "source_domain": source_domain,
                "domain": target_name,
                "insurance_type": row.get("insurance_type"),
                "topic": row.get("topic"),
                "source_url": row.get("source_url") or manifest_by_doc[row["doc_id"]].get("source_url"),
                "source_status": row.get("source_status"),
                "decision_support": row.get("decision_support") or [],
                "applies_to": row.get("applies_to") or [],
                "created_for": row.get("created_for"),
                "created_at": row.get("created_at"),
                **{key: value for key, value in source_links.items() if value},
            }
            chunks_by_target[target_name].append(
                {
                    "chunk_id": chunk_id,
                    "document_id": row["doc_id"],
                    "document_title": row["document_title"],
                    "title": build_chunk_title(row),
                    "text": row["text"].strip(),
                    "db_text": build_db_preview(row["text"]),
                    "keywords": [str(item) for item in row.get("keywords", []) if item],
                    "doc_type": "document",
                    "section": row.get("section"),
                    "article": row.get("topic"),
                    "chunk_index": row_index,
                    "storage_bucket": settings.minio_bucket,
                    "storage_key": object_key,
                    "storage_url": storage_url_for(settings.minio_bucket, object_key),
                    "checksum": checksum,
                    "metadata": metadata,
                }
            )
    return chunks_by_target


def render_chunk_text(row: dict[str, Any], source: dict[str, Any]) -> str:
    fields = [
        f"# {row['document_title']}",
        f"Документ: {row['doc_id']}",
        f"Раздел: {row.get('section') or ''}",
        f"Тема: {row.get('topic') or ''}",
        f"Тип страхования: {row.get('insurance_type') or ''}",
        f"Источник: {row.get('source_url') or source.get('source_url') or ''}",
        "",
        row["text"].strip(),
    ]
    decision_support = row.get("decision_support") or []
    if decision_support:
        fields.extend(["", "Поддерживает проверки:", *[f"- {item}" for item in decision_support]])
    return "\n".join(fields).strip() + "\n"


def build_chunk_title(row: dict[str, Any]) -> str:
    topic = row.get("topic")
    if topic:
        return f"{row.get('section')}: {topic}"
    return str(row.get("section") or row["document_title"])


def build_db_preview(text: str, limit: int = 360) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rsplit(" ", 1)[0].rstrip(" ,;.") + "..."


async def upsert_relational(chunks_by_target: dict[str, list[dict[str, Any]]]) -> int:
    count = 0
    for target_name, chunks in chunks_by_target.items():
        target = TARGETS[target_name]
        await db_ops.upsert_knowledge_document_chunks(
            chunks=chunks,
            assistant_scope=target["assistant_scope"],
            product_line=target["product_line"],
        )
        count += len(chunks)
    return count


def upsert_vectors(chunks_by_target: dict[str, list[dict[str, Any]]], *, force_recreate: bool) -> int:
    from qdrant_client.http.models import PointStruct

    from src.app.services.embeddings import EmbeddingService
    from src.app.services.qdrant_service import QdrantService

    embedding_service = EmbeddingService()
    qdrant = QdrantService()
    total = 0
    for target_name, chunks in chunks_by_target.items():
        if not chunks:
            continue
        target = TARGETS[target_name]
        vectors = embedding_service.embed_passages([chunk["text"] for chunk in chunks])
        vector_size = len(vectors[0])
        collection_name = target["collection_name"]
        if force_recreate:
            try:
                qdrant.client.delete_collection(collection_name)
            except Exception:
                pass
        qdrant.ensure_collection(collection_name=collection_name, vector_size=vector_size)

        points = []
        for chunk, vector in zip(chunks, vectors, strict=True):
            payload = {
                "chunk_id": chunk["chunk_id"],
                "document_id": chunk["document_id"],
                "document_title": chunk["document_title"],
                "title": chunk["title"],
                "text": chunk["text"],
                "keywords": chunk.get("keywords", []),
                "doc_type": chunk.get("doc_type", "document"),
                "section": chunk.get("section"),
                "article": chunk.get("article"),
                "chunk_index": chunk.get("chunk_index"),
                "storage_bucket": chunk.get("storage_bucket"),
                "storage_key": chunk.get("storage_key"),
                "storage_url": chunk.get("storage_url"),
                "checksum": chunk.get("checksum"),
                "assistant_scope": target["assistant_scope"],
                "product_line": target["product_line"],
                **chunk.get("metadata", {}),
            }
            points.append(
                PointStruct(
                    id=make_qdrant_point_id(chunk["chunk_id"]),
                    vector=vector,
                    payload={key: value for key, value in payload.items() if value not in (None, "", [])},
                )
            )
        qdrant.client.upsert(collection_name=collection_name, points=points)
        total += len(points)
    return total


async def run() -> int:
    args = build_parser().parse_args()
    if args.env_file:
        load_env_file(Path(args.env_file))

    corpus_dir = Path(args.corpus_dir)
    chunks_path = corpus_dir / "jsonl" / "norms_chunks_for_rag.jsonl"
    if not chunks_path.exists():
        raise FileNotFoundError(chunks_path)

    manifest_by_doc = load_manifest(corpus_dir)
    rows = read_jsonl(chunks_path)
    if args.limit is not None and args.limit > 0:
        rows = rows[: args.limit]
    errors = validate_rows(rows, manifest_by_doc)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    selected_domains = set(args.domain) if args.domain else None
    minio = None if args.skip_s3 or args.dry_run else MinioService()
    source_storage = build_source_storage_map(
        corpus_dir=corpus_dir,
        manifest_by_doc=manifest_by_doc,
        minio=minio,
        dry_run=args.dry_run,
        skip_s3=args.skip_s3,
    )
    chunks_by_target = build_target_chunks(
        rows=rows,
        manifest_by_doc=manifest_by_doc,
        source_storage=source_storage,
        selected_domains=selected_domains,
        minio=minio,
        dry_run=args.dry_run,
        skip_s3=args.skip_s3,
    )

    print(f"Loaded source chunks: {len(rows)}")
    print(f"Targets: {dict((target, len(chunks)) for target, chunks in chunks_by_target.items())}")
    print(f"Source domains: {dict(Counter(row['domain'] for row in rows))}")

    if args.dry_run:
        print("Dry run: storage was not modified")
        return 0

    await init_db()
    relational_count = 0
    vector_count = 0
    if not args.skip_db:
        relational_count = await upsert_relational(chunks_by_target)
    if not args.skip_vector:
        vector_count = upsert_vectors(chunks_by_target, force_recreate=args.force_recreate_collections)

    uploaded_chunks = sum(len(chunks) for chunks in chunks_by_target.values()) if not args.skip_s3 else 0
    print(
        "Imported document corpus: "
        f"s3_chunks={uploaded_chunks}, db_chunks={relational_count}, vector_points={vector_count}, "
        f"skip_s3={args.skip_s3}, skip_db={args.skip_db}, skip_vector={args.skip_vector}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
