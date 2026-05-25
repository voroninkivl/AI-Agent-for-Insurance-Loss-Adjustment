from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


DOMAIN_CONFIG = {
    "auto": {
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "department_code": "auto_claims",
        "product_line": "auto",
        "collection_name": "auto_insurance_chunks",
        "required": {"event", "damage", "insured_vehicle"},
    },
    "medical": {
        "assistant_code": "MEDICAL_INSURANCE_AGENT",
        "department_code": "medical_claims",
        "product_line": "medical",
        "collection_name": "medical_insurance_chunks",
        "required": {"medical_event"},
    },
}

BASE_REQUIRED_FIELDS = {
    "case_id",
    "domain",
    "insurance_product",
    "scenario_type",
    "title",
    "claim",
    "policy",
    "source_documents",
    "expected_rag_output",
}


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
        if key:
            os.environ[key] = value


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"line {line_number}: invalid JSON: {exc}") from exc
        row["_line_number"] = line_number
        rows.append(row)
    return rows


def validate_rows(rows: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    case_ids = [row.get("case_id") for row in rows]

    for case_id, count in Counter(case_ids).items():
        if count > 1:
            errors.append(f"duplicate case_id {case_id!r}: {count} rows")

    for row in rows:
        line_number = row.get("_line_number", "?")
        domain = row.get("domain")
        config = DOMAIN_CONFIG.get(domain)
        required = BASE_REQUIRED_FIELDS | (config["required"] if config else set())
        missing = sorted(required - set(row))
        if missing:
            errors.append(f"line {line_number}: missing required fields: {missing}")
        if config is None:
            errors.append(f"line {line_number}: unsupported domain {domain!r}")
            continue

        for field in ("case_id", "domain", "insurance_product", "title"):
            if not str(row.get(field, "")).strip():
                errors.append(f"line {line_number}: empty {field}")

        if domain == "auto":
            event = row.get("event") or {}
            if not str(event.get("date", "")).strip():
                errors.append(f"line {line_number}: event.date is required")
            if not str(event.get("description", "")).strip():
                errors.append(f"line {line_number}: event.description is required")
            if not isinstance(row.get("insured_vehicle") or {}, dict):
                errors.append(f"line {line_number}: insured_vehicle must be an object")
            if not isinstance(row.get("damage") or {}, dict):
                errors.append(f"line {line_number}: damage must be an object")

        if domain == "medical":
            medical_event = row.get("medical_event") or {}
            if not str(medical_event.get("service_date", "")).strip():
                errors.append(f"line {line_number}: medical_event.service_date is required")
            if not str(medical_event.get("diagnosis_or_reason", "")).strip():
                errors.append(f"line {line_number}: medical_event.diagnosis_or_reason is required")

        source_documents = row.get("source_documents") or {}
        if not isinstance(source_documents, dict):
            errors.append(f"line {line_number}: source_documents must be an object")
        elif not any(isinstance(value, str) and value.strip() for value in source_documents.values()):
            errors.append(f"line {line_number}: source_documents has no text fields")

        expected = row.get("expected_rag_output") or {}
        if not isinstance(expected, dict):
            errors.append(f"line {line_number}: expected_rag_output must be an object")
        else:
            if not str(expected.get("decision_label", "")).strip():
                errors.append(f"line {line_number}: expected_rag_output.decision_label is required")
            if not str(expected.get("answer_text", "")).strip():
                errors.append(f"line {line_number}: expected_rag_output.answer_text is required")

    return errors


def stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (int, float, str)):
        return str(value)
    if isinstance(value, list):
        return "; ".join(stringify(item) for item in value if stringify(item))
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            rendered = stringify(item)
            if rendered:
                parts.append(f"{key}: {rendered}")
        return "; ".join(parts)
    return str(value)


def add_section(lines: list[str], title: str, value: Any) -> None:
    rendered = stringify(value)
    if rendered:
        lines.append(f"{title}: {rendered}")


def build_case_text(row: dict[str, Any]) -> str:
    lines = [
        f"Номер кейса: {row['case_id']}",
        f"Тип страхования: {row['domain']}",
        f"Страховой продукт: {row['insurance_product']}",
        f"Сценарий: {row['scenario_type']}",
        f"Название: {row['title']}",
    ]
    add_section(lines, "Уровень риска", row.get("risk_level"))

    if row["domain"] == "auto":
        add_section(lines, "Событие", row.get("event"))
        add_section(lines, "Застрахованное транспортное средство", row.get("insured_vehicle"))
        add_section(lines, "Повреждения", row.get("damage"))
    else:
        add_section(lines, "Медицинское событие", row.get("medical_event"))

    add_section(lines, "Заявление", row.get("claim"))
    add_section(lines, "Полис", row.get("policy"))
    add_section(lines, "Пробелы в доказательствах", row.get("evidence_gaps"))
    add_section(lines, "Красные флаги", row.get("red_flags"))
    add_section(lines, "Подсказки по правилам", row.get("reference_rules_hint"))

    source_documents = row.get("source_documents") or {}
    for doc_key, doc_value in source_documents.items():
        add_section(lines, f"Документ {doc_key}", doc_value)

    expected = row.get("expected_rag_output") or {}
    add_section(lines, "Ожидаемая метка решения", expected.get("decision_label"))
    add_section(lines, "Ожидаемый ответ", expected.get("answer_text"))
    add_section(lines, "Требуемые действия", expected.get("required_actions"))
    add_section(lines, "Контрольные вопросы", expected.get("control_questions"))
    add_section(lines, "Теги", row.get("tags"))
    return "\n".join(lines)


def case_title(row: dict[str, Any]) -> str:
    return f"{row['insurance_product']}: {row['title']}"


def incident_date(row: dict[str, Any]) -> str | None:
    if row["domain"] == "auto":
        return (row.get("event") or {}).get("date")
    return (row.get("medical_event") or {}).get("service_date")


def incident_description(row: dict[str, Any]) -> str:
    if row["domain"] == "auto":
        return (row.get("event") or {}).get("description", "")

    medical_event = row.get("medical_event") or {}
    parts = [
        medical_event.get("service"),
        medical_event.get("diagnosis_or_reason"),
        medical_event.get("medical_context"),
    ]
    return ". ".join(str(part) for part in parts if part)


def participants(row: dict[str, Any]) -> list[dict[str, Any]]:
    claim = row.get("claim") or {}
    if row["domain"] == "auto":
        event = row.get("event") or {}
        vehicle = row.get("insured_vehicle") or {}
        return [
            {"role": "claimant", "value": claim.get("claimant"), "status": claim.get("claimant_status")},
            {"role": "owner", "value": claim.get("owner") or vehicle.get("owner")},
            {"role": "driver", "value": vehicle.get("driver")},
            {"role": "other_participant", "value": event.get("other_participant")},
        ]

    medical_event = row.get("medical_event") or {}
    return [
        {"role": "claimant", "value": claim.get("claimant")},
        {"role": "insured_person", "value": claim.get("insured_person")},
        {"role": "payment_recipient", "value": claim.get("payment_recipient")},
        {"role": "medical_provider", "value": medical_event.get("provider")},
    ]


def client_data(row: dict[str, Any]) -> dict[str, Any]:
    claim = row.get("claim") or {}
    policy = row.get("policy") or {}
    data: dict[str, Any] = {
        "case_id": row["case_id"],
        "insurance_product": row.get("insurance_product"),
        "scenario_type": row.get("scenario_type"),
        "policy_number": policy.get("policy_number"),
        "claimant": claim.get("claimant"),
        "reported_at": claim.get("reported_at"),
    }
    if row["domain"] == "auto":
        vehicle = row.get("insured_vehicle") or {}
        data.update(
            {
                "owner": claim.get("owner") or vehicle.get("owner"),
                "vehicle": vehicle.get("vehicle"),
                "plate": vehicle.get("plate"),
                "vin": vehicle.get("vin"),
            }
        )
    else:
        medical_event = row.get("medical_event") or {}
        data.update(
            {
                "insured_person": claim.get("insured_person"),
                "service": medical_event.get("service"),
                "provider": medical_event.get("provider"),
            }
        )
    return {key: value for key, value in data.items() if value not in (None, "", [])}


def build_chunk(row: dict[str, Any]) -> dict[str, Any]:
    expected = row.get("expected_rag_output") or {}
    keywords = [
        row.get("insurance_product"),
        row.get("scenario_type"),
        row.get("risk_level"),
        expected.get("decision_label"),
        *(row.get("tags") or []),
    ]
    metadata = {
        "source": "insurance_cases_reference_ru.jsonl",
        "case_id": row["case_id"],
        "domain": row["domain"],
        "insurance_product": row.get("insurance_product"),
        "scenario_type": row.get("scenario_type"),
        "risk_level": row.get("risk_level"),
        "decision_label": expected.get("decision_label"),
        "incident_date": incident_date(row),
        "synthetic": row.get("synthetic", False),
    }
    return {
        "chunk_id": f"reference_case_{row['case_id'].lower()}",
        "document_id": row["case_id"],
        "document_title": f"Страховой случай {row['case_id']}",
        "title": case_title(row),
        "text": build_case_text(row),
        "keywords": [str(item) for item in keywords if item],
        "doc_type": "insurance_case",
        "chunk_index": 1,
        "metadata": {key: value for key, value in metadata.items() if value is not None},
    }


async def upsert_relational_cases(rows: list[dict[str, Any]]) -> int:
    from sqlalchemy import select

    from src.app.db.base import SessionLocal
    from src.app.models.models import InsuranceCaseRecord
    from src.app.services.db_ops import normalize_case_number

    count = 0
    async with SessionLocal() as session:
        for row in rows:
            config = DOMAIN_CONFIG[row["domain"]]
            normalized = normalize_case_number(row["case_id"])
            record = (
                await session.execute(
                    select(InsuranceCaseRecord).where(
                        InsuranceCaseRecord.case_number_normalized == normalized
                    )
                )
            ).scalar_one_or_none()
            if record is None:
                record = InsuranceCaseRecord(
                    case_number=row["case_id"],
                    case_number_normalized=normalized,
                )
                session.add(record)

            expected = row.get("expected_rag_output") or {}
            record.case_number = row["case_id"]
            record.case_number_normalized = normalized
            record.title = case_title(row)
            record.assistant_code = config["assistant_code"]
            record.department_code = config["department_code"]
            record.insurance_type = config["product_line"]
            record.raw_description = build_case_text(row)
            record.incident_date = incident_date(row)
            record.incident_description = incident_description(row)
            record.participants_json = [item for item in participants(row) if item.get("value")]
            record.client_data_json = client_data(row)
            record.summary = expected.get("answer_text")
            record.is_active = True
            count += 1
        await session.commit()
    return count


async def upsert_relational_chunks(chunks_by_domain: dict[str, list[dict[str, Any]]]) -> int:
    from src.app.services.db_ops import upsert_knowledge_document_chunks

    count = 0
    for domain, chunks in chunks_by_domain.items():
        config = DOMAIN_CONFIG[domain]
        await upsert_knowledge_document_chunks(
            chunks=chunks,
            assistant_scope=config["assistant_code"],
            product_line=config["product_line"],
        )
        count += len(chunks)
    return count


def upsert_vector_chunks(chunks_by_domain: dict[str, list[dict[str, Any]]]) -> int:
    from qdrant_client.http.models import PointStruct

    from src.app.services.embeddings import EmbeddingService
    from src.app.services.qdrant_service import QdrantService
    from src.app.services.rag_ingestion import make_qdrant_point_id

    embedding_service = EmbeddingService()
    qdrant = QdrantService()
    count = 0

    for domain, chunks in chunks_by_domain.items():
        if not chunks:
            continue
        config = DOMAIN_CONFIG[domain]
        vectors = embedding_service.embed_passages([chunk["text"] for chunk in chunks])
        qdrant.ensure_collection(config["collection_name"], len(vectors[0]))

        points: list[PointStruct] = []
        for chunk, vector in zip(chunks, vectors, strict=True):
            payload = {
                "chunk_id": chunk["chunk_id"],
                "document_id": chunk["document_id"],
                "document_title": chunk["document_title"],
                "title": chunk["title"],
                "text": chunk["text"],
                "keywords": chunk.get("keywords", []),
                "doc_type": chunk.get("doc_type", "insurance_case"),
                "chunk_index": chunk.get("chunk_index", 1),
                "assistant_scope": config["assistant_code"],
                "product_line": config["product_line"],
                **chunk.get("metadata", {}),
            }
            points.append(
                PointStruct(
                    id=make_qdrant_point_id(chunk["chunk_id"]),
                    vector=vector,
                    payload=payload,
                )
            )

        qdrant.client.upsert(collection_name=config["collection_name"], points=points)
        count += len(points)

    return count


async def import_cases(args: argparse.Namespace) -> None:
    load_env_file(Path(args.env_file) if args.env_file else None)

    from src.app.db.base import init_db

    input_path = Path(args.file)
    if not input_path.exists():
        raise FileNotFoundError(input_path)

    rows = read_jsonl(input_path)
    errors = validate_rows(rows)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        raise SystemExit(1)

    chunks_by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        row.pop("_line_number", None)
        chunks_by_domain[row["domain"]].append(build_chunk(row))

    print(f"Validated {len(rows)} rows from {input_path}")
    print(f"Domains: {dict(Counter(row['domain'] for row in rows))}")
    print(f"Products: {dict(Counter(row['insurance_product'] for row in rows))}")

    if args.dry_run:
        print("Dry run: storage was not modified")
        return

    await init_db()

    if not args.skip_relational:
        case_count = await upsert_relational_cases(rows)
        chunk_count = await upsert_relational_chunks(chunks_by_domain)
        print(f"Relational storage upserted: cases={case_count}, chunks={chunk_count}")

    if not args.skip_vector:
        vector_count = upsert_vector_chunks(chunks_by_domain)
        print(f"Vector storage upserted: chunks={vector_count}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import reference insurance cases into PostgreSQL and Qdrant.")
    parser.add_argument("--file", default="knowledge_bases/insurance_cases_reference_ru.jsonl")
    parser.add_argument("--env-file", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-relational", action="store_true")
    parser.add_argument("--skip-vector", action="store_true")
    return parser.parse_args()


def main() -> None:
    asyncio.run(import_cases(parse_args()))


if __name__ == "__main__":
    main()
