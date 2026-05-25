from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
from typing import Iterable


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


PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_env_file(PROJECT_ROOT / ".env.local")

from sqlalchemy import or_, select  # noqa: E402

from src.app.db.base import SessionLocal, init_db  # noqa: E402
from src.app.models.models import InsuranceCaseRecord, SystemUser  # noqa: E402
from src.app.services import db_ops  # noqa: E402
from src.app.services.analysis_processor import AnalysisProcessor  # noqa: E402
from src.app.services.case_intake import build_case_context, case_context_to_text  # noqa: E402


DEFAULT_PREFIXES = ("AUTO-2026-", "MED-2026-")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Создать и при необходимости выполнить анализ для reference-кейсов "
            "(например, AUTO-2026-001 и MED-2026-001), если completed analysis для них ещё не существует."
        )
    )
    parser.add_argument(
        "--prefix",
        dest="prefixes",
        action="append",
        default=None,
        help="Префикс case_number для отбора. Можно указать несколько раз. По умолчанию: AUTO-2026- и MED-2026-.",
    )
    parser.add_argument(
        "--domain",
        dest="domains",
        action="append",
        choices=["auto", "medical"],
        default=None,
        help="Ограничить запуск доменом. Можно указать несколько раз.",
    )
    parser.add_argument(
        "--assistant-code",
        dest="assistant_codes",
        action="append",
        default=None,
        help="Ограничить запуск конкретным assistant_code. Можно указать несколько раз.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Прогонять анализ даже если completed analysis уже существует.",
    )
    parser.add_argument(
        "--enqueue-only",
        action="store_true",
        help="Только создать analysis_request, не выполнять AnalysisProcessor inline.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Ограничить количество кейсов для обработки.",
    )
    parser.add_argument(
        "--case-number",
        dest="case_numbers",
        action="append",
        default=None,
        help="Прогнать только конкретный case_number. Можно указать несколько раз.",
    )
    parser.add_argument(
        "--analysis-mode",
        choices=["PROMPTS_ONLY", "RAG_ONLY", "PROMPTS_RAG"],
        default=None,
        help="Явно задать analysis mode. Если не указан, берётся default_mode версии ассистента.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Только показать, какие кейсы были бы обработаны.",
    )
    return parser


async def load_reference_cases(
    *,
    prefixes: Iterable[str],
    domains: set[str] | None,
    assistant_codes: set[str] | None,
    case_numbers: set[str] | None,
    limit: int | None,
) -> list[InsuranceCaseRecord]:
    prefix_list = [
        db_ops.normalize_case_number(prefix)
        for prefix in prefixes
        if prefix and db_ops.normalize_case_number(prefix)
    ]
    case_number_list = {
        db_ops.normalize_case_number(item)
        for item in (case_numbers or set())
        if item and db_ops.normalize_case_number(item)
    }

    async with SessionLocal() as session:
        conditions = [InsuranceCaseRecord.is_active.is_(True)]

        if case_number_list:
            conditions.append(InsuranceCaseRecord.case_number_normalized.in_(case_number_list))
        else:
            like_conditions = [InsuranceCaseRecord.case_number_normalized.like(f"{prefix}%") for prefix in prefix_list]
            if like_conditions:
                conditions.append(or_(*like_conditions))

        if domains:
            conditions.append(InsuranceCaseRecord.insurance_type.in_(sorted(domains)))
        if assistant_codes:
            conditions.append(InsuranceCaseRecord.assistant_code.in_(sorted(assistant_codes)))

        stmt = (
            select(InsuranceCaseRecord)
            .where(*conditions)
            .order_by(InsuranceCaseRecord.case_number_normalized.asc())
        )
        if limit is not None and limit > 0:
            stmt = stmt.limit(limit)
        return (await session.execute(stmt)).scalars().all()


async def load_users_by_assistant() -> dict[str, SystemUser]:
    async with SessionLocal() as session:
        users = (
            await session.execute(
                select(SystemUser)
                .where(SystemUser.is_active.is_(True))
                .order_by(SystemUser.created_at.asc())
            )
        ).scalars().all()

    by_assistant: dict[str, SystemUser] = {}
    for user in users:
        for assistant_code in user.accessible_assistant_codes or []:
            by_assistant.setdefault(assistant_code, user)
    return by_assistant


def build_case_payload(case_record: InsuranceCaseRecord) -> dict:
    case_context = build_case_context(
        case_record,
        new_user_message="",
        attachments=None,
    )
    case_context_text = case_context_to_text(case_context)
    return {
        "description": case_context_text,
        "agent_scenario": "case_analysis",
        "case_context": case_context,
        "case_context_version": "1.0",
        "raw_case_description": case_record.raw_description,
        "user_message": "",
        "case_number": case_record.case_number,
        "case_record_id": case_record.id,
        "client_data": case_record.client_data_json or {},
        "incident_date": case_record.incident_date,
        "participants": case_record.participants_json or [],
        "case_boundary_resolution": None,
        "intake_decision": {
            "message_class": "REFERENCE_CASE_BOOTSTRAP",
            "should_update_case": False,
            "should_run_analysis": True,
            "reason": "bootstrap_saved_analysis_for_reference_case",
        },
    }


async def run() -> int:
    args = build_parser().parse_args()
    prefixes = tuple(args.prefixes or DEFAULT_PREFIXES)
    domains = set(args.domains) if args.domains else None
    assistant_codes = set(args.assistant_codes) if args.assistant_codes else None
    case_numbers = set(args.case_numbers) if args.case_numbers else None

    await init_db()

    default_user = await db_ops.get_default_user()
    users_by_assistant = await load_users_by_assistant()
    cases = await load_reference_cases(
        prefixes=prefixes,
        domains=domains,
        assistant_codes=assistant_codes,
        case_numbers=case_numbers,
        limit=args.limit,
    )

    if not cases:
        print("Кейсы для обработки не найдены.")
        return 0

    print(f"Найдено reference-кейсов: {len(cases)}")
    processor = AnalysisProcessor()
    created = 0
    processed = 0
    skipped = 0
    failed = 0

    for index, case_record in enumerate(cases, start=1):
        assistant_code = case_record.assistant_code or (
            "MEDICAL_INSURANCE_AGENT" if case_record.insurance_type == "medical" else "AUTO_INSURANCE_AGENT"
        )
        request_user = users_by_assistant.get(assistant_code) or default_user
        if request_user is None:
            failed += 1
            print(f"[{index}/{len(cases)}] FAIL {case_record.case_number} -> active user not found for {assistant_code}")
            continue

        existing = None if args.force else await db_ops.get_latest_analysis_result_for_case(
            case_record.id,
            assistant_code=assistant_code,
        )
        if existing is not None:
            skipped += 1
            result, *_ = existing
            print(
                f"[{index}/{len(cases)}] SKIP {case_record.case_number} -> completed result already exists: {result.id}"
            )
            continue

        resolved = await db_ops.resolve_default_assistant_version(assistant_code)
        if not resolved:
            failed += 1
            print(f"[{index}/{len(cases)}] FAIL {case_record.case_number} -> assistant version not found for {assistant_code}")
            continue

        _assistant, assistant_version = resolved
        analysis_mode = args.analysis_mode or assistant_version.default_mode

        print(f"[{index}/{len(cases)}] PLAN {case_record.case_number} ({case_record.insurance_type}) -> {assistant_code} / {analysis_mode}")
        if args.dry_run:
            continue

        request = await db_ops.create_request(
            assistant_code=assistant_code,
            analysis_mode=analysis_mode,
            case_payload=build_case_payload(case_record),
            client_trace_id=f"reference-bootstrap:{case_record.case_number}",
            user_id=request_user.id,
        )
        created += 1
        print(f"[{index}/{len(cases)}] REQUEST {case_record.case_number} -> {request.id}")

        if args.enqueue_only:
            continue

        try:
            await processor.process_request(request.id)
            processed += 1
            completed = await db_ops.get_request(request.id)
            print(
                f"[{index}/{len(cases)}] DONE {case_record.case_number} -> status={completed.status if completed else 'UNKNOWN'} result_id={completed.result_id if completed else None}"
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"[{index}/{len(cases)}] FAIL {case_record.case_number} -> {exc}")

    print(
        "\nИтог: "
        f"created={created}, processed={processed}, skipped={skipped}, failed={failed}, dry_run={args.dry_run}, enqueue_only={args.enqueue_only}"
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
