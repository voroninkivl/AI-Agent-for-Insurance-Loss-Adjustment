from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from src.app.core.config import settings
from src.app.core.enums import AnalysisMode
from src.app.db.base import SessionLocal
from src.app.models.models import (
    Assistant,
    AssistantQuestionTemplate,
    AssistantVersion,
    AssistantVersionKnowledgeBase,
    InsuranceCaseRecord,
    KnowledgeBase,
    PromptAsset,
    SystemUser,
)
from src.app.services import db_ops
from src.app.services.db_ops import load_all_knowledge_bases, normalize_case_number, password_hash
from src.app.services.minio_service import MinioService
from src.app.services.prompt_builder import derive_question_templates_from_prompt_assets


SUPPORTED_ANALYSIS_MODES = [
    AnalysisMode.PROMPTS_ONLY.value,
    AnalysisMode.RAG_ONLY.value,
    AnalysisMode.PROMPTS_RAG.value,
]


SYSTEM_USERS = [
    {
        "username": "ivan.ivanov",
        "password": "demo",
        "display_name": "Иван Иванов",
        "role": "старший менеджер",
        "department_code": "auto_claims",
        "default_assistant_code": "AUTO_INSURANCE_AGENT",
        "accessible_assistant_codes": ["AUTO_INSURANCE_AGENT"],
    },
    {
        "username": "maria.medical",
        "password": "demo",
        "display_name": "Мария Смирнова",
        "role": "медицинский эксперт",
        "department_code": "medical_claims",
        "default_assistant_code": "MEDICAL_INSURANCE_AGENT",
        "accessible_assistant_codes": ["MEDICAL_INSURANCE_AGENT"],
    },
]


INSURANCE_CASES = [
    {
        "case_number": "293",
        "title": "ОСАГО: ДТП с Toyota Camry",
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "department_code": "auto_claims",
        "insurance_type": "auto",
        "raw_description": (
            "Заявитель Иванов Иван Иванович, дата рождения 12.03.1985, телефон +7 900 111-22-33, "
            "e-mail ivanov@example.ru. ДТП произошло 14.04.2026 в Москве на ул. Ленина. "
            "Повреждено транспортное средство Toyota Camry, госномер А123ВС77. ДТП оформлено европротоколом."
        ),
        "incident_date": "14.04.2026",
    },
    {
        "case_number": "2932NT",
        "title": "ОСАГО: повреждение заднего бампера",
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "department_code": "auto_claims",
        "insurance_type": "auto",
        "raw_description": "ДТП на парковке, поврежден задний бампер автомобиля заявителя. Требуется проверка полиса виновника.",
    },
    {
        "case_number": "2B42NT",
        "title": "ОСАГО: столкновение при перестроении",
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "department_code": "auto_claims",
        "insurance_type": "auto",
        "raw_description": "Столкновение двух транспортных средств при перестроении. Есть схема ДТП и извещение.",
    },
    {
        "case_number": "39A2NT",
        "title": "ОСАГО: спор по европротоколу",
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "department_code": "auto_claims",
        "insurance_type": "auto",
        "raw_description": "Участники оформили европротокол, но сведения о повреждениях расходятся.",
    },
    {
        "case_number": "56C2NT",
        "title": "ОСАГО: недостаточно документов",
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "department_code": "auto_claims",
        "insurance_type": "auto",
        "raw_description": "В заявлении отсутствуют сведения о полисе виновника и номере извещения о ДТП.",
    },
    {
        "case_number": "2X35NB",
        "title": "ОСАГО: ручная проверка юристом",
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "department_code": "auto_claims",
        "insurance_type": "auto",
        "raw_description": "Есть признаки спорного страхового события, требуется ручная проверка юристом.",
    },
]


ASSISTANT_DEFINITIONS = [
    {
        "assistant_code": "AUTO_INSURANCE_AGENT",
        "display_name": "Агент урегулирования автоубытков ОСАГО",
        "description": "Предварительный анализ страховых случаев по ОСАГО.",
        "department_code": "auto_claims",
        "product_line": "auto",
        "version_number": 1,
        "supported_modes": SUPPORTED_ANALYSIS_MODES,
        "default_mode": AnalysisMode.PROMPTS_ONLY.value,
        "llm_model_name": settings.gemini_model if settings.llm_primary_provider != "mock" else "mock-llm",
        "output_schema_version": "1.0",
        "prompt_assets": [
            ("system_instruction", "SYSTEM", "prompts/auto/system_instruction.md", 1),
            ("scenario_router", "SYSTEM", "prompts/auto/scenario_router.md", 2),
            ("pvu_gai_full_policy", "SYSTEM", "prompts/auto/pvu_gai_full_policy.md", 3),
            ("pvu_ep_full_policy", "SYSTEM", "prompts/auto/pvu_ep_full_policy.md", 4),
            ("tr_gai_full_policy", "SYSTEM", "prompts/auto/tr_gai_full_policy.md", 5),
            ("tr_ep_full_policy", "SYSTEM", "prompts/auto/tr_ep_full_policy.md", 6),
            ("json_output_instruction", "SYSTEM", "prompts/auto/json_output_instruction.md", 7),
        ],
        "question_templates": [],
        "knowledge_base": {
            "kb_code": "AUTO_INSURANCE_KB",
            "name": "База знаний по автострахованию",
            "file_path": "knowledge_bases/auto_insurance_kb.json",
            "collection_name": "auto_insurance_chunks",
            "embedding_model_name": settings.embedding_model_name,
            "assistant_scope": "AUTO_INSURANCE_AGENT",
            "product_line": "auto",
        },
    },
    {
        "assistant_code": "MEDICAL_INSURANCE_AGENT",
        "display_name": "Агент медицинского страхования",
        "description": "Анализ страховых случаев по медицинскому страхованию.",
        "department_code": "medical_claims",
        "product_line": "medical",
        "version_number": 1,
        "supported_modes": SUPPORTED_ANALYSIS_MODES,
        "default_mode": AnalysisMode.PROMPTS_RAG.value,
        "llm_model_name": settings.gemini_model if settings.llm_primary_provider != "mock" else "mock-llm",
        "output_schema_version": "1.0",
        "prompt_assets": [
            ("system_instruction", "SYSTEM", "prompts/medical/system_instruction.md", 1),
            ("scenario_router", "SYSTEM", "prompts/medical/scenario_router.md", 2),
            ("domain_scope", "SYSTEM", "prompts/medical/domain_scope.md", 3),
            ("analysis_policy", "SYSTEM", "prompts/medical/analysis_policy.md", 4),
            ("decision_policy", "SYSTEM", "prompts/medical/decision_policy.md", 5),
            ("oms_access_full_policy", "SYSTEM", "prompts/medical/oms_access_full_policy.md", 6),
            ("oms_reimbursement_full_policy", "SYSTEM", "prompts/medical/oms_reimbursement_full_policy.md", 7),
            ("dms_access_full_policy", "SYSTEM", "prompts/medical/dms_access_full_policy.md", 8),
            ("dms_reimbursement_full_policy", "SYSTEM", "prompts/medical/dms_reimbursement_full_policy.md", 9),
            ("json_output_instruction", "SYSTEM", "prompts/medical/json_output_instruction.md", 10),
        ],
        "question_templates": [],
        "knowledge_base": {
            "kb_code": "MEDICAL_INSURANCE_KB",
            "name": "База знаний по медицинскому страхованию",
            "file_path": "knowledge_bases/medical_insurance_kb.json",
            "collection_name": "medical_insurance_chunks",
            "embedding_model_name": settings.embedding_model_name,
            "assistant_scope": "MEDICAL_INSURANCE_AGENT",
            "product_line": "medical",
        },
    },
]


def _build_prompt_driven_question_templates(prompt_assets: list[tuple[str, str, str, int]], *, assistant_code: str) -> list[tuple[int, str, str]]:
    prompt_payloads: list[dict] = []
    for asset_code, _asset_type, relative_path, sort_order in prompt_assets:
        local_path = Path(settings.local_assets_root) / relative_path
        if not local_path.exists():
            continue
        prompt_payloads.append(
            {
                "asset_code": asset_code,
                "content": local_path.read_text(encoding="utf-8"),
                "sort_order": sort_order,
            }
        )

    derived = derive_question_templates_from_prompt_assets(
        assistant_code=assistant_code,
        prompt_assets=prompt_payloads,
        fallback_question_templates=[],
    )
    return [
        (item["question_order"], item["question_code"], item["question_text"])
        for item in derived
    ]




async def seed_everything() -> None:
    minio = MinioService()

    async with SessionLocal() as session:
        await _sync_system_users(session)
        await _sync_insurance_cases(session)

        for assistant_def in ASSISTANT_DEFINITIONS:
            assistant = await _upsert_assistant(session, assistant_def)
            assistant_version = await _upsert_assistant_version(session, assistant.id, assistant_def)
            kb = await _upsert_knowledge_base(session, assistant_def["knowledge_base"])
            await _upsert_assistant_kb_mapping(session, assistant_version.id, kb.id)
            await _sync_prompt_assets(session, minio, assistant_version.id, assistant_def["prompt_assets"])
            effective_question_templates = assistant_def["question_templates"]
            if not effective_question_templates and assistant_def["prompt_assets"]:
                effective_question_templates = _build_prompt_driven_question_templates(
                    assistant_def["prompt_assets"],
                    assistant_code=assistant_def["assistant_code"],
                )
            await _sync_question_templates(session, assistant_version.id, effective_question_templates)

        await session.commit()

    for assistant_def in ASSISTANT_DEFINITIONS:
        await _sync_knowledge_documents(assistant_def["knowledge_base"])

    from src.app.services.rag_ingestion import RagIngestionService

    knowledge_bases = await load_all_knowledge_bases()
    RagIngestionService().ingest_all(knowledge_bases)


async def _sync_system_users(session) -> None:
    for user_def in SYSTEM_USERS:
        user = (
            await session.execute(select(SystemUser).where(SystemUser.username == user_def["username"]))
        ).scalar_one_or_none()

        if user is None:
            user = SystemUser(
                username=user_def["username"],
                display_name=user_def["display_name"],
                role=user_def["role"],
                department_code=user_def["department_code"],
                default_assistant_code=user_def["default_assistant_code"],
                accessible_assistant_codes=user_def["accessible_assistant_codes"],
                password_hash=password_hash(user_def["password"]),
                is_active=True,
            )
            session.add(user)
            await session.flush()

        user.display_name = user_def["display_name"]
        user.role = user_def["role"]
        user.department_code = user_def["department_code"]
        user.default_assistant_code = user_def["default_assistant_code"]
        user.accessible_assistant_codes = user_def["accessible_assistant_codes"]
        user.password_hash = password_hash(user_def["password"])
        user.is_active = True


async def _sync_insurance_cases(session) -> None:
    for case_def in INSURANCE_CASES:
        normalized = normalize_case_number(case_def["case_number"])
        case = (
            await session.execute(
                select(InsuranceCaseRecord).where(
                    InsuranceCaseRecord.case_number_normalized == normalized
                )
            )
        ).scalar_one_or_none()

        if case is None:
            case = InsuranceCaseRecord(
                case_number=case_def["case_number"],
                case_number_normalized=normalized,
                title=case_def["title"],
                assistant_code=case_def["assistant_code"],
                department_code=case_def["department_code"],
                insurance_type=case_def["insurance_type"],
                raw_description=case_def["raw_description"],
                incident_date=case_def.get("incident_date"),
                incident_description=case_def["raw_description"],
                summary=case_def["raw_description"][:300],
                is_active=True,
            )
            session.add(case)
            await session.flush()

        case.case_number = case_def["case_number"]
        case.case_number_normalized = normalized
        case.title = case_def["title"]
        case.assistant_code = case_def["assistant_code"]
        case.department_code = case_def["department_code"]
        case.insurance_type = case_def["insurance_type"]
        case.raw_description = case_def["raw_description"]
        case.incident_date = case_def.get("incident_date")
        case.incident_description = case_def["raw_description"]
        case.summary = case_def["raw_description"][:300]
        case.is_active = True


async def _upsert_assistant(session, definition: dict) -> Assistant:
    assistant = (
        await session.execute(
            select(Assistant).where(Assistant.assistant_code == definition["assistant_code"])
        )
    ).scalar_one_or_none()

    if assistant is None:
        assistant = Assistant(
            assistant_code=definition["assistant_code"],
            display_name=definition["display_name"],
            description=definition["description"],
            department_code=definition["department_code"],
            product_line=definition["product_line"],
        )
        session.add(assistant)
        await session.flush()

    assistant.display_name = definition["display_name"]
    assistant.description = definition["description"]
    assistant.department_code = definition["department_code"]
    assistant.product_line = definition["product_line"]
    return assistant


async def _upsert_assistant_version(session, assistant_id: str, definition: dict) -> AssistantVersion:
    version = (
        await session.execute(
            select(AssistantVersion).where(
                AssistantVersion.assistant_id == assistant_id,
                AssistantVersion.version_number == definition["version_number"],
            )
        )
    ).scalar_one_or_none()

    if version is None:
        version = AssistantVersion(
            assistant_id=assistant_id,
            version_number=definition["version_number"],
            supported_modes=definition["supported_modes"],
            default_mode=definition["default_mode"],
            llm_provider=settings.llm_primary_provider,
            llm_model_name=definition["llm_model_name"],
            output_schema_version=definition["output_schema_version"],
            is_active=True,
            is_default=True,
        )
        session.add(version)
        await session.flush()

    version.supported_modes = definition["supported_modes"]
    version.default_mode = definition["default_mode"]
    version.llm_provider = settings.llm_primary_provider
    version.llm_model_name = definition["llm_model_name"]
    version.output_schema_version = definition["output_schema_version"]
    version.is_active = True
    version.is_default = True

    other_versions = (
        await session.execute(
            select(AssistantVersion).where(
                AssistantVersion.assistant_id == assistant_id,
                AssistantVersion.id != version.id,
            )
        )
    ).scalars().all()
    for other in other_versions:
        other.is_default = False

    return version


async def _upsert_knowledge_base(session, kb_def: dict) -> KnowledgeBase:
    kb = (
        await session.execute(select(KnowledgeBase).where(KnowledgeBase.kb_code == kb_def["kb_code"]))
    ).scalar_one_or_none()

    if kb is None:
        kb = KnowledgeBase(
            kb_code=kb_def["kb_code"],
            name=kb_def["name"],
            file_path=kb_def["file_path"],
            collection_name=kb_def["collection_name"],
            embedding_model_name=kb_def["embedding_model_name"],
            assistant_scope=kb_def["assistant_scope"],
            product_line=kb_def["product_line"],
            is_active=True,
        )
        session.add(kb)
        await session.flush()

    kb.name = kb_def["name"]
    kb.file_path = kb_def["file_path"]
    kb.collection_name = kb_def["collection_name"]
    kb.embedding_model_name = kb_def["embedding_model_name"]
    kb.assistant_scope = kb_def["assistant_scope"]
    kb.product_line = kb_def["product_line"]
    kb.is_active = True
    return kb


async def _upsert_assistant_kb_mapping(session, assistant_version_id: str, knowledge_base_id: str) -> None:
    mapping = (
        await session.execute(
            select(AssistantVersionKnowledgeBase).where(
                AssistantVersionKnowledgeBase.assistant_version_id == assistant_version_id,
                AssistantVersionKnowledgeBase.knowledge_base_id == knowledge_base_id,
            )
        )
    ).scalar_one_or_none()

    if mapping is None:
        mapping = AssistantVersionKnowledgeBase(
            assistant_version_id=assistant_version_id,
            knowledge_base_id=knowledge_base_id,
        )
        session.add(mapping)

    mapping.top_k = settings.rag_top_k_final
    mapping.top_k_raw = settings.rag_top_k_raw
    mapping.max_chunks_per_document = settings.rag_max_chunks_per_document


async def _sync_prompt_assets(session, minio: MinioService, assistant_version_id: str, prompt_assets: list[tuple[str, str, str, int]]) -> None:
    existing_assets = (
        await session.execute(
            select(PromptAsset).where(PromptAsset.assistant_version_id == assistant_version_id)
        )
    ).scalars().all()
    existing_by_code = {asset.asset_code: asset for asset in existing_assets}
    desired_codes = {asset_code for asset_code, _, _, _ in prompt_assets}

    for asset in existing_assets:
        if asset.asset_code not in desired_codes:
            await session.delete(asset)

    for asset_code, asset_type, relative_path, sort_order in prompt_assets:
        checksum = minio.upload_file(local_path=Path(settings.local_assets_root) / relative_path, object_key=relative_path)
        asset = existing_by_code.get(asset_code)
        if asset is None:
            asset = PromptAsset(
                assistant_version_id=assistant_version_id,
                asset_code=asset_code,
            )
            session.add(asset)

        asset.asset_type = asset_type
        asset.storage_bucket = settings.minio_bucket
        asset.storage_key = relative_path
        asset.sort_order = sort_order
        asset.checksum = checksum


async def _sync_question_templates(session, assistant_version_id: str, question_templates: list[tuple[int, str, str]]) -> None:
    existing_questions = (
        await session.execute(
            select(AssistantQuestionTemplate).where(
                AssistantQuestionTemplate.assistant_version_id == assistant_version_id
            )
        )
    ).scalars().all()
    existing_by_code = {item.question_code: item for item in existing_questions}
    desired_codes = {code for _, code, _ in question_templates}

    for question in existing_questions:
        if question.question_code not in desired_codes:
            await session.delete(question)

    for order, code, text in question_templates:
        question = existing_by_code.get(code)
        if question is None:
            question = AssistantQuestionTemplate(
                assistant_version_id=assistant_version_id,
                question_code=code,
            )
            session.add(question)

        question.question_order = order
        question.question_text = text
        question.is_active = True


async def _sync_knowledge_documents(kb_def: dict) -> None:
    path = Path(settings.local_assets_root) / kb_def["file_path"]
    chunks = json.loads(path.read_text(encoding="utf-8"))
    await db_ops.upsert_knowledge_document_chunks(
        chunks=chunks,
        assistant_scope=kb_def["assistant_scope"],
        product_line=kb_def["product_line"],
    )
