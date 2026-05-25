from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime
from urllib.parse import quote

from sqlalchemy import select

from src.app.core.config import settings
from src.app.core.enums import AgentScenario
from src.app.db.base import SessionLocal
from src.app.models.models import (
    AnalysisCitation,
    AnalysisEvent,
    AnalysisQuestionResult,
    AnalysisRequest,
    AnalysisResult,
    AnalysisRun,
    AnalysisRunPromptAsset,
    Assistant,
    AssistantQuestionTemplate,
    AssistantVersion,
    AssistantVersionKnowledgeBase,
    ChatMessage,
    ChatSession,
    InsuranceCaseRecord,
    KnowledgeDocumentChunk,
    KnowledgeBase,
    LlmCall,
    OutboxEvent,
    PromptAsset,
    RetrievalHit,
    SystemUser,
)


PASSWORD_SALT = "loss-adjustment-analyzer"


def normalize_case_number(value: str) -> str:
    cleaned = value.strip().upper()
    cleaned = re.sub(r"СТРАХОВОЙ\s+СЛУЧАЙ", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^\s*(№|N\s*[:#№]?|NO\.?\s*[:#№]?)\s*", "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"[^0-9A-ZА-Я]", "", cleaned)


def password_hash(password: str) -> str:
    return hashlib.sha256(f"{PASSWORD_SALT}:{password}".encode("utf-8")).hexdigest()


def chat_to_out(chat: ChatSession) -> dict:
    return {
        "id": chat.id,
        "title": chat.title,
        "scenario": chat.scenario,
        "assistant_code": chat.assistant_code,
        "case_record_id": chat.case_record_id,
        "case_number": chat.case_number,
        "last_message": chat.last_message,
        "created_at": chat.created_at,
        "updated_at": chat.updated_at,
    }


def user_to_out(user: SystemUser) -> dict:
    profile_photo_url = (
        f"/api/v1/users/{user.id}/profile-photo?v={quote(user.profile_photo_object_key)}"
        if user.profile_photo_object_key
        else None
    )
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "department_code": user.department_code,
        "default_assistant_code": user.default_assistant_code,
        "accessible_assistant_codes": user.accessible_assistant_codes or [],
        "profile_photo_url": profile_photo_url,
    }


def assistant_to_out(assistant: Assistant, version: AssistantVersion | None = None) -> dict:
    return {
        "assistant_code": assistant.assistant_code,
        "display_name": assistant.display_name,
        "description": assistant.description,
        "supported_modes": version.supported_modes if version else [],
        "department_code": assistant.department_code,
        "product_line": assistant.product_line,
    }


def case_to_out(case: InsuranceCaseRecord) -> dict:
    return {
        "id": case.id,
        "case_number": case.case_number,
        "title": case.title,
        "assistant_code": case.assistant_code,
        "department_code": case.department_code,
        "insurance_type": case.insurance_type,
        "raw_description": case.raw_description,
        "incident_date": case.incident_date,
        "incident_description": case.incident_description,
        "participants": case.participants_json or [],
        "client_data": case.client_data_json or {},
        "summary": case.summary,
    }


def message_to_out(message: ChatMessage) -> dict:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "payload": message.payload_json or {},
        "created_at": message.created_at,
    }


async def authenticate_user(username: str, password: str) -> SystemUser | None:
    async with SessionLocal() as session:
        user = (
            await session.execute(
                select(SystemUser).where(
                    SystemUser.username == username.strip(),
                    SystemUser.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if user is None or not hmac.compare_digest(user.password_hash, password_hash(password)):
            return None
        return user


async def get_user(user_id: str) -> SystemUser | None:
    async with SessionLocal() as session:
        return await session.get(SystemUser, user_id)


async def update_user_profile_photo(
    user_id: str,
    *,
    profile_photo_url: str,
    profile_photo_object_key: str,
) -> SystemUser | None:
    async with SessionLocal() as session:
        user = await session.get(SystemUser, user_id)
        if user is None:
            return None
        user.profile_photo_url = profile_photo_url
        user.profile_photo_object_key = profile_photo_object_key
        await session.commit()
        return user


async def get_available_assistants_for_user(user: SystemUser):
    codes = user.accessible_assistant_codes or []
    if not codes:
        return []
    async with SessionLocal() as session:
        stmt = (
            select(Assistant, AssistantVersion)
            .join(AssistantVersion, AssistantVersion.assistant_id == Assistant.id)
            .where(
                Assistant.assistant_code.in_(codes),
                AssistantVersion.is_active.is_(True),
                AssistantVersion.is_default.is_(True),
            )
            .order_by(Assistant.display_name)
        )
        return (await session.execute(stmt)).all()


def user_can_access_assistant(user: SystemUser, assistant_code: str) -> bool:
    return assistant_code in (user.accessible_assistant_codes or [])


async def get_default_user() -> SystemUser | None:
    async with SessionLocal() as session:
        return (
            await session.execute(
                select(SystemUser)
                .where(SystemUser.is_active.is_(True))
                .order_by(SystemUser.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()


async def get_case_record_by_number(case_number: str) -> InsuranceCaseRecord | None:
    normalized = normalize_case_number(case_number)
    if not normalized:
        return None
    async with SessionLocal() as session:
        return (
            await session.execute(
                select(InsuranceCaseRecord).where(
                    InsuranceCaseRecord.case_number_normalized == normalized,
                    InsuranceCaseRecord.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()


async def get_case_record(case_record_id: str) -> InsuranceCaseRecord | None:
    async with SessionLocal() as session:
        return await session.get(InsuranceCaseRecord, case_record_id)


async def create_case_record(
    *,
    case_number: str,
    title: str,
    assistant_code: str,
    department_code: str,
    insurance_type: str,
    raw_description: str,
    incident_date: str | None = None,
    incident_description: str | None = None,
    participants: list[dict] | None = None,
    client_data: dict | None = None,
    summary: str | None = None,
    last_accepted_case_hash: str | None = None,
    accepted_case_fingerprints: list[str] | None = None,
) -> InsuranceCaseRecord:
    async with SessionLocal() as session:
        case = InsuranceCaseRecord(
            case_number=case_number,
            case_number_normalized=normalize_case_number(case_number),
            title=title,
            assistant_code=assistant_code,
            department_code=department_code,
            insurance_type=insurance_type,
            raw_description=raw_description,
            incident_date=incident_date,
            incident_description=incident_description,
            participants_json=participants or [],
            client_data_json=client_data or {},
            summary=summary,
            last_accepted_case_hash=last_accepted_case_hash,
            accepted_case_fingerprints_json=accepted_case_fingerprints or [],
            is_active=True,
        )
        session.add(case)
        await session.commit()
        return case


async def update_case_record(
    case_record_id: str,
    *,
    title: str | None = None,
    raw_description: str | None = None,
    incident_date: str | None = None,
    incident_description: str | None = None,
    participants: list[dict] | None = None,
    client_data: dict | None = None,
    summary: str | None = None,
    last_accepted_case_hash: str | None = None,
    accepted_case_fingerprints: list[str] | None = None,
) -> InsuranceCaseRecord | None:
    async with SessionLocal() as session:
        case = await session.get(InsuranceCaseRecord, case_record_id)
        if case is None:
            return None

        if title is not None:
            case.title = title
        if raw_description is not None:
            case.raw_description = raw_description
        if incident_date is not None:
            case.incident_date = incident_date
        if incident_description is not None:
            case.incident_description = incident_description
        if participants is not None:
            case.participants_json = participants
        if client_data is not None:
            case.client_data_json = client_data
        if summary is not None:
            case.summary = summary
        if last_accepted_case_hash is not None:
            case.last_accepted_case_hash = last_accepted_case_hash
        if accepted_case_fingerprints is not None:
            case.accepted_case_fingerprints_json = accepted_case_fingerprints

        await session.commit()
        return case


async def list_chats(user_id: str, limit: int = 30) -> list[dict]:
    async with SessionLocal() as session:
        rows = (
            await session.execute(
                select(ChatSession)
                .where(ChatSession.user_id == user_id, ChatSession.is_archived.is_(False))
                .order_by(ChatSession.updated_at.desc())
                .limit(limit)
            )
        ).scalars().all()
        return [chat_to_out(row) for row in rows]


async def get_chat_detail(chat_id: str, user_id: str) -> dict | None:
    async with SessionLocal() as session:
        chat = (
            await session.execute(
                select(ChatSession).where(
                    ChatSession.id == chat_id,
                    ChatSession.user_id == user_id,
                    ChatSession.is_archived.is_(False),
                )
            )
        ).scalar_one_or_none()
        if chat is None:
            return None
        messages = (
            await session.execute(
                select(ChatMessage)
                .where(ChatMessage.chat_session_id == chat.id)
                .order_by(ChatMessage.created_at.asc())
            )
        ).scalars().all()
        payload = chat_to_out(chat)
        payload["messages"] = [message_to_out(message) for message in messages]
        return payload


async def get_chat_session(chat_id: str, user_id: str | None = None) -> ChatSession | None:
    async with SessionLocal() as session:
        conditions = [ChatSession.id == chat_id, ChatSession.is_archived.is_(False)]
        if user_id is not None:
            conditions.append(ChatSession.user_id == user_id)
        return (await session.execute(select(ChatSession).where(*conditions))).scalar_one_or_none()


async def get_latest_pending_case_boundary_message(chat_id: str) -> dict | None:
    async with SessionLocal() as session:
        messages = (
            await session.execute(
                select(ChatMessage)
                .where(ChatMessage.chat_session_id == chat_id)
                .order_by(ChatMessage.created_at.desc())
                .limit(8)
            )
        ).scalars().all()

        for message in messages:
            payload = message.payload_json or {}
            if message.role == "assistant":
                if payload.get("pending_case_boundary"):
                    return message_to_out(message)
                return None
        return None


async def create_chat(
    *,
    user_id: str,
    title: str,
    scenario: AgentScenario,
    assistant_code: str | None = None,
    case_record_id: str | None = None,
    case_number: str | None = None,
) -> dict:
    async with SessionLocal() as session:
        chat = ChatSession(
            user_id=user_id,
            title=title,
            scenario=scenario.value,
            assistant_code=assistant_code,
            case_record_id=case_record_id,
            case_number=case_number,
            updated_at=datetime.utcnow(),
        )
        session.add(chat)
        await session.commit()
        return chat_to_out(chat)


async def get_or_create_chat(
    *,
    user_id: str | None,
    chat_id: str | None,
    title: str,
    scenario: AgentScenario,
    assistant_code: str | None = None,
    case_record_id: str | None = None,
    case_number: str | None = None,
) -> dict | None:
    if user_id is None:
        user = await get_default_user()
        user_id = user.id if user else None
    if user_id is None:
        return None
    if await get_user(user_id) is None:
        return None

    if chat_id:
        async with SessionLocal() as session:
            chat = (
                await session.execute(
                    select(ChatSession).where(
                        ChatSession.id == chat_id,
                        ChatSession.user_id == user_id,
                        ChatSession.is_archived.is_(False),
                    )
                )
            ).scalar_one_or_none()
            if chat is not None:
                if case_record_id and chat.case_record_id and chat.case_record_id != case_record_id:
                    raise ValueError("Один чат может быть связан только с одним страховым случаем")
                chat.title = title or chat.title
                chat.scenario = scenario.value
                chat.assistant_code = assistant_code or chat.assistant_code
                chat.case_record_id = case_record_id or chat.case_record_id
                chat.case_number = case_number or chat.case_number
                chat.updated_at = datetime.utcnow()
                await session.commit()
                return chat_to_out(chat)

    return await create_chat(
        user_id=user_id,
        title=title,
        scenario=scenario,
        assistant_code=assistant_code,
        case_record_id=case_record_id,
        case_number=case_number,
    )


async def add_chat_message(
    *,
    chat_id: str,
    role: str,
    content: str,
    payload: dict | None = None,
) -> dict:
    async with SessionLocal() as session:
        message = ChatMessage(
            chat_session_id=chat_id,
            role=role,
            content=content,
            payload_json=payload or {},
        )
        session.add(message)

        chat = await session.get(ChatSession, chat_id)
        if chat:
            chat.last_message = content
            chat.updated_at = datetime.utcnow()

        await session.commit()
        return message_to_out(message)


async def get_assistants():
    async with SessionLocal() as session:
        stmt = (
            select(Assistant, AssistantVersion)
            .join(AssistantVersion, AssistantVersion.assistant_id == Assistant.id)
            .where(AssistantVersion.is_active.is_(True), AssistantVersion.is_default.is_(True))
            .order_by(Assistant.display_name)
        )
        return (await session.execute(stmt)).all()


async def upsert_knowledge_document_chunks(
    *,
    chunks: list[dict],
    assistant_scope: str,
    product_line: str | None,
) -> None:
    async with SessionLocal() as session:
        for idx, chunk in enumerate(chunks, start=1):
            chunk_id = chunk["chunk_id"]
            row = (
                await session.execute(
                    select(KnowledgeDocumentChunk).where(KnowledgeDocumentChunk.chunk_id == chunk_id)
                )
            ).scalar_one_or_none()
            if row is None:
                row = KnowledgeDocumentChunk(chunk_id=chunk_id)
                session.add(row)

            row.assistant_scope = assistant_scope
            row.product_line = product_line
            row.doc_type = chunk.get("doc_type", "policy_rule")
            row.document_id = chunk.get("document_id", chunk_id)
            row.document_title = chunk.get("document_title", chunk.get("title", chunk_id))
            row.title = chunk.get("title", row.document_title)
            row.text = chunk.get("db_text", chunk["text"])
            row.storage_bucket = chunk.get("storage_bucket")
            row.storage_key = chunk.get("storage_key")
            row.storage_url = chunk.get("storage_url")
            row.checksum = chunk.get("checksum")
            row.keywords_json = chunk.get("keywords", [])
            row.metadata_json = {
                "section": chunk.get("section"),
                "article": chunk.get("article"),
                "chunk_index": chunk.get("chunk_index", idx),
                "storage_bucket": chunk.get("storage_bucket"),
                "storage_key": chunk.get("storage_key"),
                "storage_url": chunk.get("storage_url"),
                "checksum": chunk.get("checksum"),
                **chunk.get("metadata", {}),
            }
            row.is_active = True
        await session.commit()


async def get_request(request_id: str) -> AnalysisRequest | None:
    async with SessionLocal() as session:
        return await session.get(AnalysisRequest, request_id)


async def get_result_bundle(result_id: str):
    async with SessionLocal() as session:
        result = await session.get(AnalysisResult, result_id)
        if result is None:
            return None
        run = await session.get(AnalysisRun, result.analysis_run_id)
        request = await session.get(AnalysisRequest, run.analysis_request_id)
        questions = (
            await session.execute(
                select(AnalysisQuestionResult)
                .where(AnalysisQuestionResult.analysis_result_id == result_id)
                .order_by(AnalysisQuestionResult.question_order)
            )
        ).scalars().all()
        citations = (
            await session.execute(
                select(AnalysisCitation).where(AnalysisCitation.analysis_result_id == result_id)
            )
        ).scalars().all()
        return result, run, request, questions, citations


async def get_llm_call_for_result(result_id: str) -> dict | None:
    async with SessionLocal() as session:
        result = await session.get(AnalysisResult, result_id)
        if result is None:
            return None
        call = (
            await session.execute(
                select(LlmCall)
                .where(LlmCall.analysis_run_id == result.analysis_run_id)
                .order_by(LlmCall.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if call is None:
            return None
        return {
            "provider": call.provider,
            "model_name": call.model_name,
            "schema_name": call.schema_name,
            "usage": {
                "prompt_tokens": call.prompt_tokens,
                "completion_tokens": call.completion_tokens,
                "latency_ms": call.latency_ms,
            },
            "request_payload_meta": call.request_payload_meta_json or {},
        }


async def get_latest_analysis_result_for_chat(chat_id: str):
    async with SessionLocal() as session:
        messages = (
            await session.execute(
                select(ChatMessage)
                .where(
                    ChatMessage.chat_session_id == chat_id,
                    ChatMessage.role == "assistant",
                )
                .order_by(ChatMessage.created_at.desc())
                .limit(30)
            )
        ).scalars().all()

        result_id = None
        for message in messages:
            payload = message.payload_json or {}
            candidate = payload.get("result_id")
            if candidate:
                result_id = candidate
                break
        if not result_id:
            return None

        result = await session.get(AnalysisResult, result_id)
        if result is None:
            return None
        run = await session.get(AnalysisRun, result.analysis_run_id)
        if run is None:
            return None
        request = await session.get(AnalysisRequest, run.analysis_request_id)
        questions = (
            await session.execute(
                select(AnalysisQuestionResult)
                .where(AnalysisQuestionResult.analysis_result_id == result_id)
                .order_by(AnalysisQuestionResult.question_order)
            )
        ).scalars().all()
        citations = (
            await session.execute(
                select(AnalysisCitation).where(AnalysisCitation.analysis_result_id == result_id)
            )
        ).scalars().all()
        return result, run, request, questions, citations


async def get_latest_case_search_results(chat_id: str) -> dict | None:
    return await get_latest_search_results(chat_id, AgentScenario.CASE_SEARCH)


async def get_latest_document_search_results(chat_id: str) -> dict | None:
    return await get_latest_search_results(chat_id, AgentScenario.DOCUMENT_SEARCH)


async def get_latest_search_results(chat_id: str, scenario: AgentScenario) -> dict | None:
    async with SessionLocal() as session:
        messages = (
            await session.execute(
                select(ChatMessage)
                .where(
                    ChatMessage.chat_session_id == chat_id,
                    ChatMessage.role == "assistant",
                )
                .order_by(ChatMessage.created_at.desc())
                .limit(50)
            )
        ).scalars().all()

        for message in messages:
            payload = message.payload_json or {}
            if payload.get("scenario") != scenario.value:
                continue
            search_results = payload.get("search_results")
            if isinstance(search_results, list):
                return {
                    "message": message_to_out(message),
                    "search_results": search_results,
                }
        return None


async def get_latest_completed_analysis_result_id_for_case(
    case_record_id: str,
    assistant_code: str | None = None,
) -> str | None:
    async with SessionLocal() as session:
        conditions = [
            AnalysisRequest.status == "COMPLETED",
            AnalysisRequest.case_payload_json["case_record_id"].as_string() == str(case_record_id),
        ]
        if assistant_code:
            conditions.append(AnalysisRequest.assistant_code == assistant_code)

        result_id = (
            await session.execute(
                select(AnalysisResult.id)
                .join(AnalysisRun, AnalysisResult.analysis_run_id == AnalysisRun.id)
                .join(AnalysisRequest, AnalysisRun.analysis_request_id == AnalysisRequest.id)
                .where(*conditions)
                .order_by(AnalysisResult.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return result_id


async def get_latest_analysis_result_for_case(case_record_id: str, assistant_code: str | None = None):
    async with SessionLocal() as session:
        conditions = [
            AnalysisRequest.status == "COMPLETED",
            AnalysisRequest.case_payload_json["case_record_id"].as_string() == str(case_record_id),
        ]
        if assistant_code:
            conditions.append(AnalysisRequest.assistant_code == assistant_code)

        row = (
            await session.execute(
                select(AnalysisResult, AnalysisRun, AnalysisRequest)
                .join(AnalysisRun, AnalysisResult.analysis_run_id == AnalysisRun.id)
                .join(AnalysisRequest, AnalysisRun.analysis_request_id == AnalysisRequest.id)
                .where(*conditions)
                .order_by(AnalysisResult.created_at.desc())
                .limit(1)
            )
        ).first()
        if row is None:
            return None

        result, run, request = row
        questions = (
            await session.execute(
                select(AnalysisQuestionResult)
                .where(AnalysisQuestionResult.analysis_result_id == result.id)
                .order_by(AnalysisQuestionResult.question_order)
            )
        ).scalars().all()
        citations = (
            await session.execute(
                select(AnalysisCitation).where(AnalysisCitation.analysis_result_id == result.id)
            )
        ).scalars().all()
        return result, run, request, questions, citations


def analysis_result_bundle_to_payload(bundle) -> dict:
    result, run, request, questions, citations = bundle
    stored_payload = result.assistant_result_json or {}
    final_answer = stored_payload.get("final_answer") or {
        "decision": result.final_decision,
        "summary": result.final_summary,
        "reasoning": result.final_reasoning,
        "confidence": result.confidence,
        "human_review_required": result.human_review_required,
    }
    return {
        "result_id": result.id,
        "request_id": request.id,
        "assistant_code": request.assistant_code,
        "analysis_mode": run.analysis_mode_resolved,
        "assistant_result_schema_version": result.assistant_result_schema_version,
        "final_answer": final_answer,
        "question_results": [
            {
                "order": item.question_order,
                "code": item.question_code,
                "question": item.question_text,
                "answer": item.answer,
                "answer_label": item.answer_label,
                "explanation": item.explanation,
            }
            for item in questions
        ],
        "citations": [
            {
                "source_type": item.source_type,
                "source_id": item.source_id,
                "title": item.title,
                "snippet": item.snippet,
            }
            for item in citations
        ],
    }


async def resolve_default_assistant_version(assistant_code: str):
    async with SessionLocal() as session:
        stmt = (
            select(Assistant, AssistantVersion)
            .join(AssistantVersion, AssistantVersion.assistant_id == Assistant.id)
            .where(
                Assistant.assistant_code == assistant_code,
                AssistantVersion.is_active.is_(True),
                AssistantVersion.is_default.is_(True),
            )
        )
        return (await session.execute(stmt)).first()


async def load_prompt_assets_for_version(assistant_version_id: str):
    async with SessionLocal() as session:
        return (
            await session.execute(
                select(PromptAsset)
                .where(PromptAsset.assistant_version_id == assistant_version_id)
                .order_by(PromptAsset.sort_order)
            )
        ).scalars().all()


async def load_question_templates_for_version(assistant_version_id: str):
    async with SessionLocal() as session:
        return (
            await session.execute(
                select(AssistantQuestionTemplate)
                .where(
                    AssistantQuestionTemplate.assistant_version_id == assistant_version_id,
                    AssistantQuestionTemplate.is_active.is_(True),
                )
                .order_by(AssistantQuestionTemplate.question_order)
            )
        ).scalars().all()


async def load_kb_for_version(assistant_version_id: str):
    async with SessionLocal() as session:
        stmt = (
            select(KnowledgeBase, AssistantVersionKnowledgeBase)
            .join(
                AssistantVersionKnowledgeBase,
                AssistantVersionKnowledgeBase.knowledge_base_id == KnowledgeBase.id,
            )
            .where(AssistantVersionKnowledgeBase.assistant_version_id == assistant_version_id)
        )
        return (await session.execute(stmt)).first()


async def load_all_knowledge_bases():
    async with SessionLocal() as session:
        return (
            await session.execute(select(KnowledgeBase).where(KnowledgeBase.is_active.is_(True)))
        ).scalars().all()


async def create_request(
    assistant_code: str,
    analysis_mode: str,
    case_payload: dict,
    client_trace_id: str | None = None,
    user_id: str | None = None,
):
    async with SessionLocal() as session:
        req = AnalysisRequest(
            assistant_code=assistant_code,
            requested_analysis_mode=analysis_mode,
            case_payload_json=case_payload,
            status="ACCEPTED",
            client_trace_id=client_trace_id,
            user_id=user_id,
        )
        session.add(req)
        await session.flush()

        event = AnalysisEvent(
            analysis_request_id=req.id,
            event_type="analysis.accepted",
            event_payload_json={"request_id": req.id, "assistant_code": assistant_code},
        )
        session.add(event)

        await session.commit()
        return req


async def mark_outbox_published(outbox_id: str):
    async with SessionLocal() as session:
        row = await session.get(OutboxEvent, outbox_id)
        if row:
            row.status = "PUBLISHED"
            row.published_at = datetime.utcnow()
            await session.commit()


async def mark_outbox_failed(outbox_id: str, error_message: str | None = None):
    async with SessionLocal() as session:
        row = await session.get(OutboxEvent, outbox_id)
        if row:
            row.status = "FAILED"
            headers = dict(row.headers_json or {})
            if error_message:
                headers["publish_error"] = error_message[:500]
            row.headers_json = headers
            await session.commit()


async def claim_pending_outbox_events(limit: int = 100):
    async with SessionLocal() as session:
        async with session.begin():
            stmt = (
                select(OutboxEvent)
                .where(OutboxEvent.status == "NEW")
                .order_by(OutboxEvent.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(limit)
            )
            events = (await session.execute(stmt)).scalars().all()
            for event in events:
                event.status = "PUBLISHING"
            return events


async def get_pending_outbox_events(limit: int = 100):
    return await claim_pending_outbox_events(limit)


async def create_run(analysis_request_id: str, assistant_version_id: str, analysis_mode: str, execution_plan: dict):
    async with SessionLocal() as session:
        run = AnalysisRun(
            analysis_request_id=analysis_request_id,
            assistant_version_id=assistant_version_id,
            analysis_mode_resolved=analysis_mode,
            execution_plan_json=execution_plan,
            status="RUNNING",
            started_at=datetime.utcnow(),
        )
        session.add(run)
        await session.flush()

        req = await session.get(AnalysisRequest, analysis_request_id)
        if req:
            req.status = "RUNNING"
        session.add(
            AnalysisEvent(
                analysis_request_id=analysis_request_id,
                analysis_run_id=run.id,
                event_type="analysis.started",
                event_payload_json={"analysis_run_id": run.id},
            )
        )
        await session.commit()
        return run


async def save_analysis_success(
    analysis_request_id: str,
    analysis_run_id: str,
    assistant_version: AssistantVersion,
    prompt_assets: list[PromptAsset],
    retrieval_hits: list[dict],
    llm_provider: str,
    llm_model_name: str,
    llm_payload_meta: dict,
    llm_raw_json: dict,
    llm_raw_text: str,
    llm_usage: dict,
    result_payload: dict,
):
    async with SessionLocal() as session:
        run = await session.get(AnalysisRun, analysis_run_id)
        req = await session.get(AnalysisRequest, analysis_request_id)

        for asset in prompt_assets:
            session.add(
                AnalysisRunPromptAsset(
                    analysis_run_id=analysis_run_id,
                    prompt_asset_id=asset.id,
                    asset_code=asset.asset_code,
                    storage_bucket=asset.storage_bucket,
                    storage_key=asset.storage_key,
                    sort_order=asset.sort_order,
                    checksum=asset.checksum,
                )
            )

        for idx, hit in enumerate(retrieval_hits, start=1):
            session.add(
                RetrievalHit(
                    analysis_run_id=analysis_run_id,
                    chunk_id=hit["chunk_id"],
                    title=hit["title"],
                    snippet=hit["text"],
                    score=hit["score"],
                    rank=idx,
                    metadata_json={
                        "document_id": hit.get("document_id"),
                        "document_title": hit.get("document_title"),
                        "doc_type": hit.get("doc_type"),
                        "section": hit.get("section"),
                        "article": hit.get("article"),
                        "chunk_index": hit.get("chunk_index"),
                        "keywords": hit.get("keywords", []),
                    },
                )
            )

        session.add(
            LlmCall(
                analysis_run_id=analysis_run_id,
                provider=llm_provider,
                model_name=llm_model_name,
                schema_name="insurance_case_result_v1",
                request_payload_meta_json=llm_payload_meta,
                raw_response_text=llm_raw_text,
                raw_response_json=llm_raw_json,
                prompt_tokens=llm_usage.get("prompt_tokens"),
                completion_tokens=llm_usage.get("completion_tokens"),
                latency_ms=llm_usage.get("latency_ms"),
            )
        )

        final = result_payload["final_answer"]
        result = AnalysisResult(
            analysis_run_id=analysis_run_id,
            assistant_result_schema_version=assistant_version.output_schema_version,
            final_decision=final["decision"],
            final_summary=final["summary"],
            final_reasoning=final["reasoning"],
            confidence=final["confidence"],
            human_review_required=final["human_review_required"],
            assistant_result_json=result_payload,
        )
        session.add(result)
        await session.flush()

        for item in result_payload["question_results"]:
            session.add(
                AnalysisQuestionResult(
                    analysis_result_id=result.id,
                    question_order=item["order"],
                    question_code=item["code"],
                    question_text=item["question"],
                    answer=item["answer"],
                    answer_label=item["answer_label"],
                    explanation=item["explanation"],
                )
            )

        for citation in result_payload.get("citations", []):
            session.add(
                AnalysisCitation(
                    analysis_result_id=result.id,
                    source_type=citation["source_type"],
                    source_id=citation["source_id"],
                    title=citation["title"],
                    snippet=citation["snippet"],
                )
            )

        if req:
            req.status = "COMPLETED"
            req.result_id = result.id
        if run:
            run.status = "COMPLETED"
            run.completed_at = datetime.utcnow()

        session.add(
            AnalysisEvent(
                analysis_request_id=analysis_request_id,
                analysis_run_id=analysis_run_id,
                event_type="analysis.completed",
                event_payload_json={"result_id": result.id},
            )
        )

        results_outbox = OutboxEvent(
            aggregate_type="analysis_result",
            aggregate_id=result.id,
            topic_name=settings.kafka_results_topic,
            event_key=analysis_request_id,
            headers_json={},
            payload_json={
                "request_id": analysis_request_id,
                "request_status": "COMPLETED",
                "assistant_code": req.assistant_code if req else "",
                "assistant_result_schema_version": assistant_version.output_schema_version,
                "analysis_mode": run.analysis_mode_resolved if run else "",
                "assistant_result": result_payload,
                "error_code": None,
                "error_message": None,
            },
            status="NEW",
        )
        session.add(results_outbox)
        await session.commit()
        return result.id


async def save_analysis_failure(
    analysis_request_id: str,
    analysis_run_id: str,
    assistant_code: str,
    error_code: str,
    error_message: str,
):
    async with SessionLocal() as session:
        req = await session.get(AnalysisRequest, analysis_request_id)
        run = await session.get(AnalysisRun, analysis_run_id)

        if req:
            req.status = "FAILED"
            req.error_code = error_code
            req.error_message = error_message
        if run:
            run.status = "FAILED"
            run.error_code = error_code
            run.error_message = error_message
            run.completed_at = datetime.utcnow()

        session.add(
            AnalysisEvent(
                analysis_request_id=analysis_request_id,
                analysis_run_id=analysis_run_id,
                event_type="analysis.failed",
                event_payload_json={"error_code": error_code, "error_message": error_message},
            )
        )

        results_outbox = OutboxEvent(
            aggregate_type="analysis_request",
            aggregate_id=analysis_request_id,
            topic_name=settings.kafka_results_topic,
            event_key=analysis_request_id,
            headers_json={},
            payload_json={
                "request_id": analysis_request_id,
                "request_status": "FAILED",
                "assistant_code": assistant_code,
                "assistant_result_schema_version": "1.0",
                "assistant_result": None,
                "error_code": error_code,
                "error_message": error_message,
            },
            status="NEW",
        )
        session.add(results_outbox)
        await session.commit()



async def claim_next_pending_request():
    async with SessionLocal() as session:
        async with session.begin():
            stmt = (
                select(AnalysisRequest)
                .where(AnalysisRequest.status == "ACCEPTED")
                .order_by(AnalysisRequest.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            request = (await session.execute(stmt)).scalar_one_or_none()
            if request is None:
                return None
            request.status = "RUNNING"
            return request


async def get_next_pending_request():
    return await claim_next_pending_request()
