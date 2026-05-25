from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass

from src.app.core.config import settings
from src.app.core.enums import AgentScenario, AnalysisMode, RequestStatus
from src.app.models.models import AssistantVersion, ChatSession, InsuranceCaseRecord, SystemUser
from src.app.schemas.api import (
    AgentRunCreate,
    AgentRunResponse,
    AgentScenarioOut,
    AgentSearchResultOut,
)
from src.app.services import db_ops
from src.app.services.analysis_delta import build_analysis_delta
from src.app.services.analysis_processor import AnalysisProcessor
from src.app.services.case_intake import (
    BOUNDARY_AMBIGUOUS,
    BOUNDARY_NEW_CASE,
    BOUNDARY_SAME_CASE,
    DUPLICATE_CASE_INPUT,
    REANALYZE_REQUEST,
    append_case_input_fingerprint,
    build_case_context,
    build_context_query as build_case_context_query,
    case_context_to_text,
    extract_case_patch,
    merge_patch_into_client_data,
)
from src.app.services.message_intake_router import (
    MESSAGE_INTENT_CASE_BOUNDARY_BLOCKED,
    MESSAGE_INTENT_DOCUMENT_SEARCH_QUERY,
    MESSAGE_INTENT_EXISTING_ANALYSIS_REQUEST,
    MESSAGE_INTENT_MISSING_CASE_DESCRIPTION,
    MESSAGE_INTENT_NOISE_FOLLOW_UP,
    MESSAGE_INTENT_ONLY_CASE_REFERENCE,
    MESSAGE_INTENT_REFERENCED_CASE_CLARIFICATION,
    MESSAGE_INTENT_REFERENCED_DOCUMENT_CLARIFICATION,
    MESSAGE_INTENT_SAME_CASE_UPDATE,
    MESSAGE_INTENT_TARGETED_CASE_QA,
    classify_boundary_resolution_reply,
    route_case_analysis_message,
    route_case_search_message,
    route_document_search_message,
)
from src.app.services.retriever import Retriever
from src.app.services.referenced_case_analysis import (
    CASE_SEARCH_RESULTS,
    REFERENCED_CASE_ANALYSIS,
    build_missing_analysis_message,
    build_reference_clarification,
    build_referenced_analysis_message,
    result_case_number,
    result_case_record_id,
)
from src.app.services.referenced_document_details import (
    DOCUMENT_SEARCH_RESULTS,
    REFERENCED_DOCUMENT_DETAILS,
    REFERENCED_DOCUMENT_DETAILS_CLARIFICATION,
    build_document_details,
    build_document_details_message,
    build_document_reference_clarification,
)
from src.app.services.targeted_case_qa import answer_targeted_case_question

logger = logging.getLogger(__name__)


SEARCH_RESULT_LIMIT = 8
CASE_SEARCH_CANDIDATE_LIMIT = 20
CASE_SEARCH_RESULT_LIMIT = 5
CASE_SEARCH_PREVIEW_ISSUE_LIMIT = 2
DOCUMENT_SEARCH_CANDIDATE_LIMIT = 20
DOCUMENT_SEARCH_RESULT_LIMIT = 5


@dataclass(frozen=True, slots=True)
class ScenarioDefinition:
    scenario: AgentScenario
    display_name: str
    description: str
    default_analysis_mode: AnalysisMode
    supported_analysis_modes: tuple[AnalysisMode, ...]
    input_placeholder: str


SCENARIO_DEFINITIONS: tuple[ScenarioDefinition, ...] = (
    ScenarioDefinition(
        scenario=AgentScenario.CASE_ANALYSIS,
        display_name="Анализ страхового случая",
        description="Создание карточки кейса из описания и структурированный анализ по контрольным вопросам.",
        default_analysis_mode=AnalysisMode.PROMPTS_ONLY,
        supported_analysis_modes=(AnalysisMode.PROMPTS_ONLY, AnalysisMode.PROMPTS_RAG),
        input_placeholder="Опишите страховой случай",
    ),
    ScenarioDefinition(
        scenario=AgentScenario.CASE_SEARCH,
        display_name="Поиск похожих случаев",
        description="RAG-поиск страховых случаев, похожих на текущий кейс.",
        default_analysis_mode=AnalysisMode.RAG_ONLY,
        supported_analysis_modes=(AnalysisMode.RAG_ONLY,),
        input_placeholder="Что именно сравнить по текущему кейсу",
    ),
    ScenarioDefinition(
        scenario=AgentScenario.DOCUMENT_SEARCH,
        display_name="Поиск документов",
        description="RAG-поиск документов, релевантных текущему кейсу.",
        default_analysis_mode=AnalysisMode.RAG_ONLY,
        supported_analysis_modes=(AnalysisMode.RAG_ONLY,),
        input_placeholder="Какие документы найти по текущему кейсу",
    ),
)

SCENARIOS_BY_CODE = {item.scenario: item for item in SCENARIO_DEFINITIONS}


class AgentScenarioService:
    def __init__(self) -> None:
        self._retriever: Retriever | None = None

    @property
    def retriever(self) -> Retriever:
        if self._retriever is None:
            self._retriever = Retriever()
        return self._retriever

    def list_scenarios(self) -> list[AgentScenarioOut]:
        return [
            AgentScenarioOut(
                scenario=item.scenario,
                display_name=item.display_name,
                description=item.description,
                default_analysis_mode=item.default_analysis_mode,
                supported_analysis_modes=list(item.supported_analysis_modes),
                input_placeholder=item.input_placeholder,
            )
            for item in SCENARIO_DEFINITIONS
        ]

    async def run(self, payload: AgentRunCreate, *, client_trace_id: str | None = None) -> AgentRunResponse:
        definition = SCENARIOS_BY_CODE[payload.scenario]
        user = await _resolve_user(payload.user_id)
        chat = await db_ops.get_chat_session(payload.chat_id, user.id) if payload.chat_id else None
        assistant_code = _resolve_assistant_code(payload, user, chat)
        if not db_ops.user_can_access_assistant(user, assistant_code):
            raise PermissionError("Пользователь не имеет доступа к выбранному агенту")

        resolved = await db_ops.resolve_default_assistant_version(assistant_code)
        if not resolved:
            raise LookupError("Unknown assistant_code")
        _, version = resolved

        analysis_mode = payload.analysis_mode or definition.default_analysis_mode
        if analysis_mode not in definition.supported_analysis_modes:
            supported = ", ".join(mode.value for mode in definition.supported_analysis_modes)
            raise ValueError(
                f"analysis_mode={analysis_mode.value} is not supported for {payload.scenario.value}; supported: {supported}"
            )
        if analysis_mode.value not in version.supported_modes:
            raise ValueError("analysis_mode is not supported for this assistant")

        if payload.scenario == AgentScenario.CASE_ANALYSIS:
            return await self._run_case_analysis(
                payload,
                user=user,
                chat=chat,
                assistant_code=assistant_code,
                assistant_version=version,
                analysis_mode=analysis_mode,
                client_trace_id=client_trace_id,
            )

        return await self._run_search(
            payload,
            user=user,
            chat=chat,
            assistant_code=assistant_code,
            assistant_version=version,
            definition=definition,
            analysis_mode=analysis_mode,
        )

    async def _run_case_analysis(
        self,
        payload: AgentRunCreate,
        *,
        user: SystemUser,
        chat: ChatSession | None,
        assistant_code: str,
        assistant_version: AssistantVersion,
        analysis_mode: AnalysisMode,
        client_trace_id: str | None,
    ) -> AgentRunResponse:
        effective_message = _message_with_attachments(payload.message, payload.attachments)
        visible_message = _visible_message(payload.message, payload.attachments)
        existing_case = await db_ops.get_case_record(chat.case_record_id) if chat and chat.case_record_id else None
        pending_boundary = await _latest_pending_boundary(chat, existing_case)
        boundary_resolution: dict | None = None
        incoming_patch_override: dict | None = None

        if pending_boundary:
            resolution = classify_boundary_resolution_reply(payload.message)
            if resolution == BOUNDARY_NEW_CASE:
                return await _pending_boundary_reply_response(
                    scenario=AgentScenario.CASE_ANALYSIS,
                    user=user,
                    chat=chat,
                    existing_case=existing_case,
                    assistant_code=assistant_code,
                    analysis_mode=analysis_mode,
                    visible_message=visible_message,
                    pending_boundary=pending_boundary,
                    message=(
                        "Понял, это другой страховой случай. Текущий чат оставляю без изменений. "
                        "Создайте новый чат и отправьте туда описание нового кейса."
                    ),
                    keep_pending=False,
                )
            if resolution == BOUNDARY_AMBIGUOUS:
                return await _pending_boundary_reply_response(
                    scenario=AgentScenario.CASE_ANALYSIS,
                    user=user,
                    chat=chat,
                    existing_case=existing_case,
                    assistant_code=assistant_code,
                    analysis_mode=analysis_mode,
                    visible_message=visible_message,
                    pending_boundary=pending_boundary,
                    message="Уточните, пожалуйста, коротко: это тот же кейс или новый страховой случай?",
                    keep_pending=True,
                )

            effective_message = pending_boundary.get("pending_effective_message") or effective_message
            incoming_patch_override = pending_boundary.get("pending_patch") or {}
            boundary_resolution = {
                "resolved_pending_case_boundary": True,
                "resolution": BOUNDARY_SAME_CASE,
                "pending_boundary_reason": pending_boundary.get("case_boundary_reason"),
                "pending_conflicts": pending_boundary.get("case_boundary_conflicts", []),
            }

        message_intent = route_case_analysis_message(
            existing_case=existing_case,
            message=effective_message,
            insurance_type=_insurance_type_for_assistant(assistant_code),
            incoming_patch_override=incoming_patch_override,
        )

        if message_intent.intent == MESSAGE_INTENT_NOISE_FOLLOW_UP:
            return await _noise_follow_up_response(
                scenario=AgentScenario.CASE_ANALYSIS,
                user=user,
                chat=chat,
                existing_case=existing_case,
                assistant_code=assistant_code,
                analysis_mode=analysis_mode,
                visible_message=visible_message,
                attachments=payload.attachments,
            )

        if message_intent.intent == MESSAGE_INTENT_TARGETED_CASE_QA:
            return await _run_targeted_case_qa(
                scenario=AgentScenario.CASE_ANALYSIS,
                user=user,
                chat=chat,
                existing_case=existing_case,
                assistant_code=assistant_code,
                analysis_mode=analysis_mode,
                visible_message=visible_message,
                question=effective_message,
                attachments=payload.attachments,
            )

        if message_intent.intent == MESSAGE_INTENT_EXISTING_ANALYSIS_REQUEST:
            return await _existing_case_analysis_response(
                user=user,
                chat=chat,
                existing_case=existing_case,
                assistant_code=assistant_code,
                analysis_mode=analysis_mode,
                visible_message=visible_message,
                attachments=payload.attachments,
            )

        if message_intent.intent == MESSAGE_INTENT_ONLY_CASE_REFERENCE:
            return _simple_response(
                scenario=AgentScenario.CASE_ANALYSIS,
                analysis_mode=analysis_mode,
                message="В режиме анализа нужно отправить полное описание страхового случая, а не номер. Опишите обстоятельства, дату, участников, данные клиента и документы.",
            )

        if message_intent.intent == MESSAGE_INTENT_MISSING_CASE_DESCRIPTION:
            return _simple_response(
                scenario=AgentScenario.CASE_ANALYSIS,
                analysis_mode=analysis_mode,
                message="Опишите страховой случай целиком: обстоятельства, дату, участников, данные клиента и документы.",
            )

        if message_intent.intent == MESSAGE_INTENT_CASE_BOUNDARY_BLOCKED:
            if message_intent.boundary is None:
                raise RuntimeError("Message intent requires a boundary decision")
            return await _case_boundary_response(
                scenario=AgentScenario.CASE_ANALYSIS,
                user=user,
                chat=chat,
                existing_case=existing_case,
                assistant_code=assistant_code,
                analysis_mode=analysis_mode,
                effective_message=effective_message,
                visible_message=visible_message,
                attachments=payload.attachments,
                boundary=message_intent.boundary,
            )

        incoming_patch = message_intent.incoming_patch or {}

        intake_decision: dict | None = None
        analysis_delta: dict | None = None
        if existing_case is not None and message_intent.intent == REANALYZE_REQUEST:
            case_record = existing_case
            intake_decision = message_intent.intake_payload(case_state_updated=False)
        elif existing_case is not None and message_intent.intent == DUPLICATE_CASE_INPUT:
            return await _duplicate_case_input_response(
                user=user,
                chat=chat,
                existing_case=existing_case,
                assistant_code=assistant_code,
                analysis_mode=analysis_mode,
                visible_message=visible_message,
                attachments=payload.attachments,
            )
        else:
            analysis_delta = (
                build_analysis_delta(
                    assistant_code=assistant_code,
                    existing_case=existing_case,
                    incoming_patch=incoming_patch,
                    user_message=effective_message,
                )
                if existing_case is not None and message_intent.intent == MESSAGE_INTENT_SAME_CASE_UPDATE
                else None
            )
            case_record = await _create_or_update_case(
                effective_message,
                user=user,
                chat=chat,
                assistant_code=assistant_code,
                existing_case=existing_case,
                incoming_patch=incoming_patch,
            )
            if existing_case is not None and message_intent.intent == MESSAGE_INTENT_SAME_CASE_UPDATE:
                intake_decision = message_intent.intake_payload(case_state_updated=True)
                if intake_decision is not None and analysis_delta is not None:
                    intake_decision["changed_fields"] = analysis_delta["changed_fields"]
        if case_record.department_code != user.department_code or case_record.assistant_code != assistant_code:
            raise PermissionError("Страховой случай принадлежит другому департаменту")

        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=payload.chat_id,
            title=case_record.title,
            scenario=AgentScenario.CASE_ANALYSIS,
            assistant_code=assistant_code,
            case_record_id=case_record.id,
            case_number=case_record.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={
                    "attachments": _attachments_to_payload(payload.attachments),
                    **({"case_boundary_resolution": boundary_resolution} if boundary_resolution else {}),
                    **({"intake_decision": intake_decision} if intake_decision else {}),
                },
            )

        case_context = build_case_context(
            case_record,
            new_user_message=effective_message,
            attachments=payload.attachments,
        )
        case_context_text = case_context_to_text(case_context)
        request = await db_ops.create_request(
            assistant_code=assistant_code,
            analysis_mode=analysis_mode.value,
            case_payload={
                "description": case_context_text,
                "agent_scenario": AgentScenario.CASE_ANALYSIS.value,
                "case_context": case_context,
                "case_context_version": "1.0",
                "raw_case_description": case_record.raw_description,
                "user_message": effective_message,
                "case_number": case_record.case_number,
                "case_record_id": case_record.id,
                "client_data": case_record.client_data_json,
                "incident_date": case_record.incident_date,
                "participants": case_record.participants_json,
                "case_boundary_resolution": boundary_resolution,
                "intake_decision": intake_decision,
                "analysis_delta": analysis_delta,
            },
            client_trace_id=client_trace_id,
            user_id=user.id,
        )
        if settings.process_requests_inline:
            try:
                await AnalysisProcessor().process_request(request.id)
            except Exception as exc:
                logger.warning("Inline analysis failed: request_id=%s error=%s", request.id, exc)
            completed = await db_ops.get_request(request.id)
            if completed:
                request = completed

        assistant_message = _analysis_message(request.status, request.result_id, request.error_message)
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=assistant_message,
                payload={
                    "request_id": request.id,
                    "result_id": request.result_id,
                    "status": request.status,
                    "scenario": AgentScenario.CASE_ANALYSIS.value,
                    "assistant_code": assistant_code,
                    "case_record_id": case_record.id,
                    "case_boundary_resolution": boundary_resolution,
                    "intake_decision": intake_decision,
                    **({"message_class": intake_decision["message_class"]} if intake_decision else {}),
                },
            )
            chat_payload["last_message"] = assistant_message

        return AgentRunResponse(
            scenario=AgentScenario.CASE_ANALYSIS,
            analysis_mode=analysis_mode,
            status=RequestStatus(request.status),
            message=assistant_message,
            request_id=request.id,
            result_id=request.result_id,
            chat=chat_payload,
            case=db_ops.case_to_out(case_record),
            assistant_message=assistant_message,
        )

    async def _run_search(
        self,
        payload: AgentRunCreate,
        *,
        user: SystemUser,
        chat: ChatSession | None,
        assistant_code: str,
        assistant_version: AssistantVersion,
        definition: ScenarioDefinition,
        analysis_mode: AnalysisMode,
    ) -> AgentRunResponse:
        if chat is None or not chat.case_record_id:
            return _simple_response(
                scenario=definition.scenario,
                analysis_mode=analysis_mode,
                message="Сначала создайте страховой случай в этом чате: отправьте полное описание кейса.",
            )

        case_record = await db_ops.get_case_record(chat.case_record_id)
        if case_record is None:
            raise LookupError("Case record not found")
        if case_record.department_code != user.department_code or case_record.assistant_code != assistant_code:
            raise PermissionError("Страховой случай принадлежит другому департаменту")

        effective_message = _message_with_attachments(payload.message, payload.attachments)
        visible_message = _visible_message(payload.message, payload.attachments)
        if definition.scenario == AgentScenario.CASE_SEARCH:
            latest_search = await db_ops.get_latest_case_search_results(chat.id)
            message_intent = route_case_search_message(
                existing_case=case_record,
                message=effective_message,
                insurance_type=case_record.insurance_type,
                latest_search_results=(latest_search or {}).get("search_results"),
            )
            if message_intent.intent == REFERENCED_CASE_ANALYSIS:
                if message_intent.reference_resolution is None or not message_intent.reference_resolution.result:
                    raise RuntimeError("Referenced case intent requires a resolved search result")
                return await _referenced_case_analysis_response(
                    user=user,
                    chat=chat,
                    existing_case=case_record,
                    assistant_code=assistant_code,
                    analysis_mode=analysis_mode,
                    visible_message=visible_message,
                    attachments=payload.attachments,
                    referenced_search_result=message_intent.reference_resolution.result,
                )
            if message_intent.intent == MESSAGE_INTENT_REFERENCED_CASE_CLARIFICATION:
                return await _referenced_case_clarification_response(
                    user=user,
                    chat=chat,
                    existing_case=case_record,
                    assistant_code=assistant_code,
                    analysis_mode=analysis_mode,
                    visible_message=visible_message,
                    attachments=payload.attachments,
                    search_results=message_intent.search_results or [],
                )
        elif definition.scenario == AgentScenario.DOCUMENT_SEARCH:
            latest_search = await db_ops.get_latest_document_search_results(chat.id)
            message_intent = route_document_search_message(
                existing_case=case_record,
                message=effective_message,
                insurance_type=case_record.insurance_type,
                latest_search_results=(latest_search or {}).get("search_results"),
            )
            if message_intent.intent == REFERENCED_DOCUMENT_DETAILS:
                if message_intent.reference_resolution is None or not message_intent.reference_resolution.result:
                    raise RuntimeError("Referenced document intent requires a resolved search result")
                return await _referenced_document_details_response(
                    user=user,
                    chat=chat,
                    existing_case=case_record,
                    assistant_code=assistant_code,
                    analysis_mode=analysis_mode,
                    visible_message=visible_message,
                    attachments=payload.attachments,
                    referenced_search_result=message_intent.reference_resolution.result,
                )
            if message_intent.intent == MESSAGE_INTENT_REFERENCED_DOCUMENT_CLARIFICATION:
                return await _referenced_document_clarification_response(
                    user=user,
                    chat=chat,
                    existing_case=case_record,
                    assistant_code=assistant_code,
                    analysis_mode=analysis_mode,
                    visible_message=visible_message,
                    attachments=payload.attachments,
                    search_results=message_intent.search_results or [],
                )
        else:
            message_intent = None
        if message_intent.intent == MESSAGE_INTENT_CASE_BOUNDARY_BLOCKED:
            if message_intent.boundary is None:
                raise RuntimeError("Message intent requires a boundary decision")
            return await _case_boundary_response(
                scenario=definition.scenario,
                user=user,
                chat=chat,
                existing_case=case_record,
                assistant_code=assistant_code,
                analysis_mode=analysis_mode,
                effective_message=effective_message,
                visible_message=visible_message,
                attachments=payload.attachments,
                boundary=message_intent.boundary,
            )

        kb_bundle = await db_ops.load_kb_for_version(assistant_version.id)
        if not kb_bundle:
            raise LookupError("Knowledge base is not configured for this assistant")

        kb, kb_mapping = kb_bundle
        query = build_case_context_query(case_record, effective_message)
        hits = self.retriever.search(
            collection_name=kb.collection_name,
            query=query,
            assistant_scope=kb.assistant_scope,
            product_line=kb.product_line,
            top_k=(
                CASE_SEARCH_CANDIDATE_LIMIT
                if definition.scenario == AgentScenario.CASE_SEARCH
                else DOCUMENT_SEARCH_CANDIDATE_LIMIT
            ),
            top_k_raw=max(
                kb_mapping.top_k_raw,
                CASE_SEARCH_CANDIDATE_LIMIT
                if definition.scenario == AgentScenario.CASE_SEARCH
                else DOCUMENT_SEARCH_CANDIDATE_LIMIT,
            ),
            max_chunks_per_document=kb_mapping.max_chunks_per_document,
            doc_type_filter=_doc_type_filter(definition.scenario),
        )
        search_results = []
        if definition.scenario == AgentScenario.CASE_SEARCH:
            for hit in hits:
                referenced_case = await _resolve_case_from_search_hit(hit)
                if referenced_case is None:
                    continue
                if referenced_case.department_code != user.department_code or referenced_case.assistant_code != assistant_code:
                    continue
                latest_result_id = await db_ops.get_latest_completed_analysis_result_id_for_case(
                    referenced_case.id,
                    assistant_code=assistant_code,
                )
                if latest_result_id is None:
                    continue
                search_results.append(
                    _case_search_result_from_hit(
                        hit=hit,
                        rank=len(search_results) + 1,
                        referenced_case=referenced_case,
                        case_number=referenced_case.case_number,
                        latest_result_id=latest_result_id,
                    )
                )
                if len(search_results) >= CASE_SEARCH_RESULT_LIMIT:
                    break
        else:
            seen_documents = set()
            for hit in hits:
                document_key = str(hit.get("document_id") or hit.get("chunk_id") or "")
                if not document_key or document_key in seen_documents:
                    continue
                seen_documents.add(document_key)
                search_results.append(
                    _document_search_result_from_hit(
                        hit=hit,
                        rank=len(search_results) + 1,
                    )
                )
                if len(search_results) >= DOCUMENT_SEARCH_RESULT_LIMIT:
                    break

        assistant_message = _search_message(definition.scenario, len(search_results), candidates_found=bool(hits))
        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=payload.chat_id,
            title=case_record.title,
            scenario=definition.scenario,
            assistant_code=assistant_code,
            case_record_id=case_record.id,
            case_number=case_record.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={"attachments": _attachments_to_payload(payload.attachments)},
            )
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=assistant_message,
                payload={
                    "scenario": definition.scenario.value,
                    "analysis_mode": analysis_mode.value,
                    "assistant_code": assistant_code,
                    "case_record_id": case_record.id,
                    "message_class": CASE_SEARCH_RESULTS if definition.scenario == AgentScenario.CASE_SEARCH else DOCUMENT_SEARCH_RESULTS,
                    "search_results": [item.model_dump() for item in search_results],
                },
            )
            chat_payload["last_message"] = assistant_message

        return AgentRunResponse(
            scenario=definition.scenario,
            analysis_mode=analysis_mode,
            status=RequestStatus.COMPLETED,
            message=assistant_message,
            chat=chat_payload,
            case=db_ops.case_to_out(case_record),
            assistant_message=assistant_message,
            search_results=search_results,
        )


async def _duplicate_case_input_response(
    *,
    user: SystemUser,
    chat: ChatSession | None,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
) -> AgentRunResponse:
    result_bundle = await db_ops.get_latest_analysis_result_for_case(
        existing_case.id,
        assistant_code=assistant_code,
    )
    analysis_payload = db_ops.analysis_result_bundle_to_payload(result_bundle) if result_bundle else None
    message = (
        "Описание совпадает с уже сохранённым кейсом. Новых сведений не обнаружено; состояние кейса не изменялось."
        if analysis_payload is None
        else "Описание совпадает с уже сохранённым кейсом. Новых сведений не обнаружено; показываю последний готовый анализ."
    )

    chat_payload = None
    if chat:
        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=chat.id,
            title=existing_case.title,
            scenario=AgentScenario.CASE_ANALYSIS,
            assistant_code=assistant_code,
            case_record_id=existing_case.id,
            case_number=existing_case.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={
                    "attachments": _attachments_to_payload(attachments),
                    "intake_decision": {
                        "message_class": DUPLICATE_CASE_INPUT,
                        "case_state_updated": False,
                    },
                },
            )
            assistant_payload = {
                "scenario": AgentScenario.CASE_ANALYSIS.value,
                "analysis_mode": analysis_mode.value,
                "assistant_code": assistant_code,
                "case_record_id": existing_case.id,
                "message_class": DUPLICATE_CASE_INPUT,
                "intake_decision": {
                    "message_class": DUPLICATE_CASE_INPUT,
                    "case_state_updated": False,
                },
            }
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=message,
                payload=assistant_payload,
            )
            chat_payload["last_message"] = message

    return AgentRunResponse(
        scenario=AgentScenario.CASE_ANALYSIS,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        result_id=analysis_payload["result_id"] if analysis_payload else None,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case),
        assistant_message=message,
        analysis_result=analysis_payload,
    )


async def _existing_case_analysis_response(
    *,
    user: SystemUser,
    chat: ChatSession | None,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
) -> AgentRunResponse:
    result_bundle = await db_ops.get_latest_analysis_result_for_case(
        existing_case.id,
        assistant_code=assistant_code,
    )
    analysis_payload = db_ops.analysis_result_bundle_to_payload(result_bundle) if result_bundle else None
    message = (
        "По текущему кейсу пока нет готового анализа."
        if analysis_payload is None
        else "Привожу последний готовый анализ по текущему кейсу."
    )

    chat_payload = None
    if chat:
        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=chat.id,
            title=existing_case.title,
            scenario=AgentScenario.CASE_ANALYSIS,
            assistant_code=assistant_code,
            case_record_id=existing_case.id,
            case_number=existing_case.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={"attachments": _attachments_to_payload(attachments)},
            )
            assistant_payload = {
                "scenario": AgentScenario.CASE_ANALYSIS.value,
                "analysis_mode": analysis_mode.value,
                "assistant_code": assistant_code,
                "case_record_id": existing_case.id,
                "message_class": "EXISTING_CASE_ANALYSIS",
            }
            if analysis_payload:
                assistant_payload.update(
                    {
                        "result_id": analysis_payload["result_id"],
                        "analysis_result": analysis_payload,
                    }
                )
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=message,
                payload=assistant_payload,
            )
            chat_payload["last_message"] = message

    return AgentRunResponse(
        scenario=AgentScenario.CASE_ANALYSIS,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        result_id=analysis_payload["result_id"] if analysis_payload else None,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case),
        assistant_message=message,
        analysis_result=analysis_payload,
    )


async def _referenced_case_analysis_response(
    *,
    user: SystemUser,
    chat: ChatSession,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
    referenced_search_result: dict,
) -> AgentRunResponse:
    referenced_case = await _case_from_search_result(referenced_search_result)
    if referenced_case is None:
        message = "Не удалось связать найденный кейс с записью в базе. Уточните номер кейса из выдачи."
        return await _referenced_case_message_response(
            user=user,
            chat=chat,
            existing_case=existing_case,
            assistant_code=assistant_code,
            analysis_mode=analysis_mode,
            visible_message=visible_message,
            attachments=attachments,
            message=message,
            payload={
                "message_class": "REFERENCED_CASE_ANALYSIS_CLARIFICATION",
                "referenced_search_result": referenced_search_result,
            },
        )

    if referenced_case.department_code != user.department_code or referenced_case.assistant_code != assistant_code:
        raise PermissionError("Referenced case belongs to another department or assistant")

    result_bundle = await db_ops.get_latest_analysis_result_for_case(
        referenced_case.id,
        assistant_code=assistant_code,
    )
    if result_bundle is None:
        message = build_missing_analysis_message(referenced_case.case_number, referenced_case.title)
        return await _referenced_case_message_response(
            user=user,
            chat=chat,
            existing_case=existing_case,
            assistant_code=assistant_code,
            analysis_mode=analysis_mode,
            visible_message=visible_message,
            attachments=attachments,
            message=message,
            payload={
                "message_class": "REFERENCED_CASE_ANALYSIS_NOT_FOUND",
                "referenced_case_id": referenced_case.id,
                "referenced_case_number": referenced_case.case_number,
                "referenced_case": db_ops.case_to_out(referenced_case),
                "referenced_search_result": referenced_search_result,
            },
        )

    analysis_payload = db_ops.analysis_result_bundle_to_payload(result_bundle)
    message = build_referenced_analysis_message(referenced_case.case_number, referenced_case.title)
    chat_payload = await db_ops.get_or_create_chat(
        user_id=user.id,
        chat_id=chat.id,
        title=existing_case.title,
        scenario=AgentScenario.CASE_SEARCH,
        assistant_code=assistant_code,
        case_record_id=existing_case.id,
        case_number=existing_case.case_number,
    )
    if chat_payload:
        await db_ops.add_chat_message(
            chat_id=chat_payload["id"],
            role="user",
            content=visible_message,
            payload={"attachments": _attachments_to_payload(attachments)},
        )
        await db_ops.add_chat_message(
            chat_id=chat_payload["id"],
            role="assistant",
            content=message,
            payload={
                "scenario": AgentScenario.CASE_SEARCH.value,
                "analysis_mode": analysis_mode.value,
                "assistant_code": assistant_code,
                "case_record_id": existing_case.id,
                "message_class": REFERENCED_CASE_ANALYSIS,
                "referenced_case_id": referenced_case.id,
                "referenced_case_number": referenced_case.case_number,
                "referenced_case": db_ops.case_to_out(referenced_case),
                "referenced_search_result": referenced_search_result,
                "result_id": analysis_payload["result_id"],
                "analysis_result": analysis_payload,
                "question_results": analysis_payload["question_results"],
                "citations": analysis_payload["citations"],
            },
        )
        chat_payload["last_message"] = message

    return AgentRunResponse(
        scenario=AgentScenario.CASE_SEARCH,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        result_id=analysis_payload["result_id"],
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case),
        assistant_message=message,
        analysis_result=analysis_payload,
    )


async def _referenced_case_clarification_response(
    *,
    user: SystemUser,
    chat: ChatSession,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
    search_results: list[dict],
) -> AgentRunResponse:
    message = build_reference_clarification(search_results)
    return await _referenced_case_message_response(
        user=user,
        chat=chat,
        existing_case=existing_case,
        assistant_code=assistant_code,
        analysis_mode=analysis_mode,
        visible_message=visible_message,
        attachments=attachments,
        message=message,
        payload={
            "message_class": "REFERENCED_CASE_ANALYSIS_CLARIFICATION",
            "search_results": search_results,
        },
        search_results=[
            AgentSearchResultOut(**item)
            for item in search_results
            if isinstance(item, dict)
        ],
    )


async def _referenced_case_message_response(
    *,
    user: SystemUser,
    chat: ChatSession,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
    message: str,
    payload: dict,
    search_results: list[AgentSearchResultOut] | None = None,
) -> AgentRunResponse:
    chat_payload = await db_ops.get_or_create_chat(
        user_id=user.id,
        chat_id=chat.id,
        title=existing_case.title,
        scenario=AgentScenario.CASE_SEARCH,
        assistant_code=assistant_code,
        case_record_id=existing_case.id,
        case_number=existing_case.case_number,
    )
    if chat_payload:
        await db_ops.add_chat_message(
            chat_id=chat_payload["id"],
            role="user",
            content=visible_message,
            payload={"attachments": _attachments_to_payload(attachments)},
        )
        await db_ops.add_chat_message(
            chat_id=chat_payload["id"],
            role="assistant",
            content=message,
            payload={
                "scenario": AgentScenario.CASE_SEARCH.value,
                "analysis_mode": analysis_mode.value,
                "assistant_code": assistant_code,
                "case_record_id": existing_case.id,
                **payload,
            },
        )
        chat_payload["last_message"] = message

    return AgentRunResponse(
        scenario=AgentScenario.CASE_SEARCH,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case),
        assistant_message=message,
        search_results=search_results or [],
    )


async def _referenced_document_details_response(
    *,
    user: SystemUser,
    chat: ChatSession,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
    referenced_search_result: dict,
) -> AgentRunResponse:
    document_text = _read_referenced_document_text(referenced_search_result)
    document_details = build_document_details(
        search_result=referenced_search_result,
        document_text=document_text,
        case_summary=existing_case.summary,
    )
    message = build_document_details_message(document_details)
    return await _referenced_document_message_response(
        user=user,
        chat=chat,
        existing_case=existing_case,
        assistant_code=assistant_code,
        analysis_mode=analysis_mode,
        visible_message=visible_message,
        attachments=attachments,
        message=message,
        payload={
            "message_class": REFERENCED_DOCUMENT_DETAILS,
            "referenced_document": referenced_search_result,
            "document_details": document_details,
        },
    )


async def _referenced_document_clarification_response(
    *,
    user: SystemUser,
    chat: ChatSession,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
    search_results: list[dict],
) -> AgentRunResponse:
    message = build_document_reference_clarification(search_results)
    return await _referenced_document_message_response(
        user=user,
        chat=chat,
        existing_case=existing_case,
        assistant_code=assistant_code,
        analysis_mode=analysis_mode,
        visible_message=visible_message,
        attachments=attachments,
        message=message,
        payload={
            "message_class": REFERENCED_DOCUMENT_DETAILS_CLARIFICATION,
            "search_results": search_results,
        },
        search_results=[
            AgentSearchResultOut(**item)
            for item in search_results
            if isinstance(item, dict)
        ],
    )


async def _referenced_document_message_response(
    *,
    user: SystemUser,
    chat: ChatSession,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
    message: str,
    payload: dict,
    search_results: list[AgentSearchResultOut] | None = None,
) -> AgentRunResponse:
    chat_payload = await db_ops.get_or_create_chat(
        user_id=user.id,
        chat_id=chat.id,
        title=existing_case.title,
        scenario=AgentScenario.DOCUMENT_SEARCH,
        assistant_code=assistant_code,
        case_record_id=existing_case.id,
        case_number=existing_case.case_number,
    )
    if chat_payload:
        await db_ops.add_chat_message(
            chat_id=chat_payload["id"],
            role="user",
            content=visible_message,
            payload={"attachments": _attachments_to_payload(attachments)},
        )
        await db_ops.add_chat_message(
            chat_id=chat_payload["id"],
            role="assistant",
            content=message,
            payload={
                "scenario": AgentScenario.DOCUMENT_SEARCH.value,
                "analysis_mode": analysis_mode.value,
                "assistant_code": assistant_code,
                "case_record_id": existing_case.id,
                **payload,
            },
        )
        chat_payload["last_message"] = message

    return AgentRunResponse(
        scenario=AgentScenario.DOCUMENT_SEARCH,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case),
        assistant_message=message,
        search_results=search_results or [],
    )


def _read_referenced_document_text(search_result: dict) -> str | None:
    metadata = search_result.get("metadata") if isinstance(search_result.get("metadata"), dict) else {}
    bucket = metadata.get("storage_bucket") or settings.minio_bucket
    key = metadata.get("storage_key")
    if not key:
        return None
    try:
        from src.app.services.minio_service import MinioService

        return MinioService().read_text(str(bucket), str(key))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read referenced document from storage: key=%s error=%s", key, exc)
        return None


async def _case_from_search_result(search_result: dict) -> InsuranceCaseRecord | None:
    for candidate in _case_number_candidates_from_search_result_payload(search_result):
        case_record = await db_ops.get_case_record_by_number(candidate)
        if case_record is not None:
            return case_record

    case_record_id = result_case_record_id(search_result)
    if case_record_id:
        return await db_ops.get_case_record(case_record_id)
    return None


async def _resolve_user(user_id: str | None) -> SystemUser:
    user = await db_ops.get_user(user_id) if user_id else await db_ops.get_default_user()
    if user is None:
        raise LookupError("User not found")
    return user


def _resolve_assistant_code(payload: AgentRunCreate, user: SystemUser, chat: ChatSession | None) -> str:
    if chat and chat.assistant_code:
        return chat.assistant_code
    return payload.assistant_code or user.default_assistant_code


def _message_with_attachments(message: str, attachments: list) -> str:
    parts = [message.strip()] if message.strip() else []
    for attachment in attachments or []:
        extracted_text = (getattr(attachment, "extracted_text", "") or "").strip()
        if extracted_text:
            filename = getattr(attachment, "filename", "document")
            parts.append(f"Текст из прикрепленного документа «{filename}»:\n{extracted_text}")
    return "\n\n".join(parts).strip()


def _visible_message(message: str, attachments: list) -> str:
    text = message.strip() or "Проанализируй прикрепленный документ"
    if not attachments:
        return text
    filenames = ", ".join(getattr(item, "filename", "document") for item in attachments)
    return f"{text}\n\nПрикреплено: {filenames}"


def _attachments_to_payload(attachments: list) -> list[dict]:
    return [
        {
            "filename": getattr(item, "filename", ""),
            "content_type": getattr(item, "content_type", None),
            "size_bytes": getattr(item, "size_bytes", 0),
            "object_key": getattr(item, "object_key", ""),
            "storage_url": getattr(item, "storage_url", ""),
            "checksum": getattr(item, "checksum", ""),
            "extracted_text": getattr(item, "extracted_text", ""),
        }
        for item in attachments or []
    ]


async def _create_or_update_case(
    message: str,
    *,
    user: SystemUser,
    chat: ChatSession | None,
    assistant_code: str,
    existing_case: InsuranceCaseRecord | None,
    incoming_patch: dict | None = None,
) -> InsuranceCaseRecord:
    insurance_type = _insurance_type_for_assistant(assistant_code)
    last_accepted_case_hash, accepted_case_fingerprints = append_case_input_fingerprint(existing_case, message)

    raw_description = _merge_case_description(existing_case.raw_description if existing_case else "", message)
    extracted = _extract_case_data(raw_description)
    parsed_patch = extract_case_patch(raw_description, insurance_type=insurance_type)
    if incoming_patch:
        parsed_patch = _deep_merge_patch(parsed_patch, incoming_patch)
    base_client_data = existing_case.client_data_json if existing_case else extracted["client_data"]
    client_data = merge_patch_into_client_data(base_client_data or {}, parsed_patch)
    title = _build_case_title(raw_description, extracted, insurance_type)
    summary = _build_summary(raw_description)
    incident_date = existing_case.incident_date if existing_case and existing_case.incident_date else (
        parsed_patch.get("incident_date")
        or (parsed_patch.get("medical") or {}).get("service_date")
        or extracted["incident_date"]
    )

    if existing_case:
        updated = await db_ops.update_case_record(
            existing_case.id,
            title=title,
            raw_description=raw_description,
            incident_date=incident_date,
            incident_description=extracted["incident_description"],
            participants=extracted["participants"],
            client_data=client_data,
            summary=summary,
            last_accepted_case_hash=last_accepted_case_hash,
            accepted_case_fingerprints=accepted_case_fingerprints,
        )
        if updated is None:
            raise LookupError("Case record not found")
        return updated

    return await db_ops.create_case_record(
        case_number=_generate_case_number(insurance_type),
        title=title,
        assistant_code=assistant_code,
        department_code=user.department_code,
        insurance_type=insurance_type,
        raw_description=raw_description,
        incident_date=incident_date,
        incident_description=extracted["incident_description"],
        participants=extracted["participants"],
        client_data=client_data,
        summary=summary,
        last_accepted_case_hash=last_accepted_case_hash,
        accepted_case_fingerprints=accepted_case_fingerprints,
    )


def _deep_merge_patch(base: dict, addition: dict) -> dict:
    merged = dict(base or {})
    for key, value in (addition or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge_patch(merged[key], value)
        elif value not in (None, "", [], {}):
            merged[key] = value
    return merged


def _base_search_metadata(hit: dict, rank: int) -> dict:
    metadata = {
        "document_id": hit.get("document_id"),
        "document_title": hit.get("document_title"),
        "chunk_id": hit.get("chunk_id"),
        "section": hit.get("section"),
        "article": hit.get("article"),
        "keywords": hit.get("keywords", []),
        "rank": rank,
        "score": float(hit.get("score") or 0.0),
    }
    hit_metadata = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
    for key in (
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
    ):
        value = hit_metadata.get(key, hit.get(key))
        if value not in (None, "", []):
            metadata[key] = value
    return metadata


def _case_search_result_from_hit(
    *,
    hit: dict,
    rank: int,
    referenced_case: InsuranceCaseRecord | None,
    case_number: str | None,
    latest_result_id: str | None = None,
) -> AgentSearchResultOut:
    metadata = _base_search_metadata(hit, rank)
    text = str(hit.get("text") or "")
    resolved_case_number = _first_non_empty(
        case_number,
        metadata.get("case_id"),
        _search_text_field(text, "Номер кейса"),
        _case_number_from_search_hit(hit),
    )
    title = _first_non_empty(
        referenced_case.title if referenced_case else None,
        hit.get("title"),
        _search_text_field(text, "Название"),
        hit.get("document_title"),
        resolved_case_number,
    )
    insurance_product = _first_non_empty(
        metadata.get("insurance_product"),
        _search_text_field(text, "Страховой продукт"),
    )
    insurance_type = _first_non_empty(
        metadata.get("domain"),
        _search_text_field(text, "Тип страхования"),
    )
    scenario_type = _first_non_empty(
        metadata.get("scenario_type"),
        _search_text_field(text, "Сценарий"),
    )
    risk_level = _first_non_empty(
        metadata.get("risk_level"),
        _search_text_field(text, "Уровень риска"),
    )
    expected_decision_label = _first_non_empty(
        metadata.get("decision_label"),
        _search_text_field(text, "Ожидаемая метка решения"),
    )
    similarity_reasons = _case_similarity_reasons(
        text=text,
        scenario_type=scenario_type,
    )
    evidence_gaps = _search_text_list(text, "Пробелы в доказательствах")[:CASE_SEARCH_PREVIEW_ISSUE_LIMIT]
    red_flags = _search_text_list(text, "Красные флаги")[:CASE_SEARCH_PREVIEW_ISSUE_LIMIT]

    metadata.update(
        {
            "preview_format": "case_search_preview_v1",
            "case_record_id": referenced_case.id if referenced_case else None,
            "case_number": resolved_case_number,
            "latest_result_id": latest_result_id,
            "has_completed_analysis": bool(latest_result_id),
            "insurance_product": insurance_product,
            "insurance_type": insurance_type,
            "scenario": scenario_type,
            "scenario_type": scenario_type,
            "risk_level": risk_level,
            "expected_decision_label": expected_decision_label,
            "decision_label": expected_decision_label,
            "similarity_reasons": similarity_reasons,
            "evidence_gaps": evidence_gaps,
            "red_flags": red_flags,
        }
    )
    metadata = {key: value for key, value in metadata.items() if value not in (None, "", [])}

    return AgentSearchResultOut(
        source_type=hit.get("doc_type") or "insurance_case",
        source_id=referenced_case.id if referenced_case else str(hit.get("chunk_id") or resolved_case_number),
        title=str(title),
        snippet=_case_search_preview_snippet(metadata, text),
        score=float(hit.get("score") or 0.0),
        metadata=metadata,
    )


def _document_search_result_from_hit(*, hit: dict, rank: int) -> AgentSearchResultOut:
    metadata = _base_search_metadata(hit, rank)
    text = str(hit.get("text") or "")
    document_id = _first_non_empty(metadata.get("document_id"), metadata.get("doc_id"), hit.get("document_id"))
    title = _first_non_empty(hit.get("document_title"), metadata.get("document_title"), hit.get("title"), document_id)
    document_type = _document_type_from_metadata(metadata, hit)
    source = _document_source_from_metadata(metadata, title)
    similarity_reasons = _document_similarity_reasons(metadata=metadata, text=text)
    snippet = _document_search_preview_snippet(metadata=metadata, text=text)

    metadata.update(
        {
            "preview_format": "document_search_preview_v1",
            "document_id": document_id,
            "document_type": document_type,
            "source": source,
            "similarity_reasons": similarity_reasons,
        }
    )
    metadata = {key: value for key, value in metadata.items() if value not in (None, "", [])}

    return AgentSearchResultOut(
        source_type=hit.get("doc_type") or "document",
        source_id=str(hit.get("chunk_id") or document_id),
        title=str(title),
        snippet=snippet,
        score=float(hit.get("score") or 0.0),
        metadata=metadata,
    )


def _document_search_preview_snippet(*, metadata: dict, text: str) -> str:
    topic = _first_non_empty(metadata.get("topic"), metadata.get("article"), metadata.get("section"))
    if topic:
        return f"Фрагмент по теме: {topic}."
    return _shorten_preview_text(text, 220)


def _document_similarity_reasons(*, metadata: dict, text: str) -> list[str]:
    candidates = [
        metadata.get("topic"),
        metadata.get("section"),
        metadata.get("insurance_type"),
        *((metadata.get("decision_support") or []) if isinstance(metadata.get("decision_support"), list) else []),
        *((metadata.get("keywords") or []) if isinstance(metadata.get("keywords"), list) else []),
        text,
    ]
    return _unique_preview_items(candidates, limit=2, max_length=120)


def _document_type_from_metadata(metadata: dict, hit: dict) -> str:
    title = " ".join(
        str(value or "")
        for value in (
            metadata.get("document_title"),
            hit.get("document_title"),
            hit.get("title"),
        )
    ).lower()
    if "федеральный закон" in title or "фз" in title:
        return "нормативный акт"
    if "положение" in title:
        return "положение / регуляторный документ"
    if "правила" in title:
        return "правила страхования"
    if "кодекс" in title:
        return "кодекс"
    return str(hit.get("doc_type") or "документ")


def _document_source_from_metadata(metadata: dict, title: str | None) -> str:
    if metadata.get("source"):
        return str(metadata["source"])
    title_value = (title or "").lower()
    if "банк россии" in title_value:
        return "Банк России"
    if "федеральный закон" in title_value or "фз" in title_value:
        return "федеральное законодательство"
    if "гражданский кодекс" in title_value or "гк" in title_value:
        return "Гражданский кодекс РФ"
    if metadata.get("source_status"):
        return str(metadata["source_status"])
    return "база документов"


def _case_search_preview_snippet(metadata: dict, fallback_text: str) -> str:
    parts = []
    reasons = metadata.get("similarity_reasons") or []
    if reasons:
        parts.append(f"Ключевое: {'; '.join(reasons)}.")
    issues = (metadata.get("red_flags") or []) + (metadata.get("evidence_gaps") or [])
    if issues:
        parts.append(f"Риски/пробелы: {'; '.join(issues[:CASE_SEARCH_PREVIEW_ISSUE_LIMIT])}.")
    if parts:
        return " ".join(parts)
    return _shorten_preview_text(fallback_text, 220)


def _case_similarity_reasons(*, text: str, scenario_type: str | None) -> list[str]:
    event = _search_text_field(text, "Событие") or _search_text_field(text, "Медицинское событие")
    candidates = [
        scenario_type,
        _event_subfield(event, "description"),
        _event_subfield(event, "service"),
        _event_subfield(event, "diagnosis_or_reason"),
        _vehicle_count_reason(_event_subfield(event, "vehicles_involved")),
        _event_subfield(event, "reporting_method"),
    ]
    return _unique_preview_items(candidates, limit=2, max_length=120)


def _vehicle_count_reason(value: str | None) -> str | None:
    if not value:
        return None
    return f"{_clean_preview_text(value)} ТС"


def _search_text_field(text: str, label: str) -> str | None:
    prefix = f"{label}:"
    for line in text.splitlines():
        if line.startswith(prefix):
            value = line[len(prefix):].strip()
            return _clean_preview_text(value) if value else None
    return None


def _event_subfield(value: str | None, field: str) -> str | None:
    if not value:
        return None
    match = re.search(rf"(?:^|;\s*){re.escape(field)}:\s*([^;]+)", value)
    if not match:
        return None
    return _clean_preview_text(match.group(1))


def _search_text_list(text: str, label: str) -> list[str]:
    value = _search_text_field(text, label)
    if not value or value.lower() in {"нет", "отсутствуют", "не заявлено"}:
        return []
    return _unique_preview_items(re.split(r";\s*|\n+", value), limit=CASE_SEARCH_PREVIEW_ISSUE_LIMIT, max_length=90)


def _unique_preview_items(values, *, limit: int, max_length: int) -> list[str]:
    seen = set()
    items = []
    for value in values:
        if not value:
            continue
        item = _shorten_preview_text(value, max_length)
        key = item.lower()
        if not item or key in seen:
            continue
        seen.add(key)
        items.append(item)
        if len(items) >= limit:
            break
    return items


def _first_non_empty(*values) -> str | None:
    for value in values:
        if value not in (None, "", []):
            return _clean_preview_text(str(value))
    return None


def _clean_preview_text(value: str) -> str:
    return " ".join(str(value).strip(" ,;.\n\t").split())


def _shorten_preview_text(value: str, limit: int) -> str:
    cleaned = _clean_preview_text(str(value))
    if len(cleaned) <= limit:
        return cleaned
    clipped = cleaned[:limit].rsplit(" ", 1)[0].rstrip(" ,;.")
    return f"{clipped}..."


async def _resolve_case_from_search_hit(hit: dict) -> InsuranceCaseRecord | None:
    for candidate in _case_number_candidates_from_search_hit(hit):
        case_record = await db_ops.get_case_record_by_number(candidate)
        if case_record is not None:
            return case_record
    return None


def _case_number_from_search_hit(hit: dict) -> str | None:
    candidates = _case_number_candidates_from_search_hit(hit)
    return candidates[0] if candidates else None


def _case_number_candidates_from_search_hit(hit: dict) -> list[str]:
    raw_values = [
        hit.get("document_id"),
        hit.get("chunk_id"),
        hit.get("document_title"),
        hit.get("title"),
        *(hit.get("keywords") or []),
    ]
    return _case_number_candidates_from_values(raw_values)


def _case_number_candidates_from_search_result_payload(search_result: dict) -> list[str]:
    metadata = search_result.get("metadata") or {}
    raw_values = [
        search_result.get("case_number"),
        metadata.get("case_number"),
        metadata.get("document_id"),
        metadata.get("chunk_id"),
        search_result.get("source_id"),
        search_result.get("title"),
    ]
    return _case_number_candidates_from_values(raw_values)


def _case_number_candidates_from_values(raw_values: list) -> list[str]:
    values: list[str] = []
    for value in raw_values:
        if not value:
            continue
        text = str(value).strip()
        values.extend(_strip_known_case_prefixes(text))
        values.extend(_extract_case_numbers_from_text(text))
        values.append(text)

    normalized_seen = set()
    candidates = []
    for value in values:
        normalized = db_ops.normalize_case_number(value)
        if not normalized or normalized in normalized_seen:
            continue
        normalized_seen.add(normalized)
        candidates.append(value)
    return candidates


def _strip_known_case_prefixes(value: str) -> list[str]:
    stripped = value.strip()
    lowered = stripped.lower()
    candidates = []
    for prefix in ("reference_case_", "auto_case_", "medical_case_", "case_"):
        if lowered.startswith(prefix):
            candidates.append(stripped[len(prefix):])
    return candidates


def _extract_case_numbers_from_text(value: str) -> list[str]:
    patterns = [
        r"(?:№|#|N|NO\.?)\s*([0-9A-Za-zА-Яа-я-]{2,32})",
        r"\bcase[_\s-]+([0-9A-Za-zА-Яа-я-]{2,32})\b",
    ]
    matches = []
    for pattern in patterns:
        matches.extend(match.group(1) for match in re.finditer(pattern, value, flags=re.IGNORECASE))
    return matches


def _doc_type_filter(scenario: AgentScenario) -> list[str]:
    if scenario == AgentScenario.CASE_SEARCH:
        return ["insurance_case"]
    if scenario == AgentScenario.DOCUMENT_SEARCH:
        return ["policy_rule", "document"]
    return []


def _search_message(scenario: AgentScenario, count: int, *, candidates_found: bool = False) -> str:
    if count == 0:
        if scenario == AgentScenario.CASE_SEARCH and candidates_found:
            return (
                "Похожие кейсы найдены в базе знаний, но среди них нет случаев с сохранённым завершённым "
                "анализом, доступным для открытия."
            )
        return "По текущему кейсу не найдено релевантных фрагментов."
    if scenario == AgentScenario.CASE_SEARCH:
        return f"Найдено похожих страховых случаев: {count}."
    return f"Найдено релевантных документов и фрагментов: {count}."


def _simple_response(*, scenario: AgentScenario, analysis_mode: AnalysisMode, message: str) -> AgentRunResponse:
    return AgentRunResponse(
        scenario=scenario,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        assistant_message=message,
    )


async def _latest_pending_boundary(
    chat: ChatSession | None,
    existing_case: InsuranceCaseRecord | None,
) -> dict | None:
    if chat is None or existing_case is None:
        return None

    message = await db_ops.get_latest_pending_case_boundary_message(chat.id)
    if not message:
        return None

    payload = message.get("payload") or {}
    if payload.get("case_record_id") != existing_case.id:
        return None
    if payload.get("case_boundary") != BOUNDARY_AMBIGUOUS:
        return None
    return payload


async def _pending_boundary_reply_response(
    *,
    scenario: AgentScenario,
    user: SystemUser,
    chat: ChatSession | None,
    existing_case: InsuranceCaseRecord | None,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    pending_boundary: dict,
    message: str,
    keep_pending: bool,
) -> AgentRunResponse:
    chat_payload = None
    if chat and existing_case:
        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=chat.id,
            title=existing_case.title,
            scenario=scenario,
            assistant_code=assistant_code,
            case_record_id=existing_case.id,
            case_number=existing_case.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={"case_boundary_resolution_attempt": True},
            )
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=message,
                payload={
                    "scenario": scenario.value,
                    "assistant_code": assistant_code,
                    "case_record_id": existing_case.id,
                    "pending_case_boundary": keep_pending,
                    **(pending_boundary if keep_pending else {}),
                },
            )
            chat_payload["last_message"] = message

    return AgentRunResponse(
        scenario=scenario,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case) if existing_case else None,
        assistant_message=message,
    )


async def _noise_follow_up_response(
    *,
    scenario: AgentScenario,
    user: SystemUser,
    chat: ChatSession | None,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    attachments: list,
) -> AgentRunResponse:
    message = (
        "Сообщение не содержит новых сведений по текущему страховому случаю. "
        "Уточните данные, задайте конкретный вопрос по кейсу или отправьте новый страховой случай в отдельном чате."
    )
    chat_payload = None
    if chat:
        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=chat.id,
            title=existing_case.title,
            scenario=scenario,
            assistant_code=assistant_code,
            case_record_id=existing_case.id,
            case_number=existing_case.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={
                    "attachments": _attachments_to_payload(attachments),
                    "message_class": "NOISE",
                },
            )
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=message,
                payload={
                    "scenario": scenario.value,
                    "assistant_code": assistant_code,
                    "case_record_id": existing_case.id,
                    "message_class": "NOISE",
                },
            )
            chat_payload["last_message"] = message
    return AgentRunResponse(
        scenario=scenario,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case),
        assistant_message=message,
    )


async def _run_targeted_case_qa(
    *,
    scenario: AgentScenario,
    user: SystemUser,
    chat: ChatSession | None,
    existing_case: InsuranceCaseRecord,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    visible_message: str,
    question: str,
    attachments: list,
) -> AgentRunResponse:
    message = "Невозможно выполнить точечный ответ без активного чата."
    chat_payload = None
    if chat:
        qa_result = await answer_targeted_case_question(
            chat_id=chat.id,
            case_record=existing_case,
            user_question=question,
        )
        message = qa_result["message"]
        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=chat.id,
            title=existing_case.title,
            scenario=scenario,
            assistant_code=assistant_code,
            case_record_id=existing_case.id,
            case_number=existing_case.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={
                    "attachments": _attachments_to_payload(attachments),
                    "message_class": "TARGETED_CASE_QA",
                },
            )
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=message,
                payload={
                    "scenario": scenario.value,
                    "assistant_code": assistant_code,
                    "case_record_id": existing_case.id,
                    "message_class": "TARGETED_CASE_QA",
                    "targeted_qa": qa_result.get("payload", {}),
                },
            )
            chat_payload["last_message"] = message
    return AgentRunResponse(
        scenario=scenario,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case),
        assistant_message=message,
    )


async def _case_boundary_response(
    *,
    scenario: AgentScenario,
    user: SystemUser,
    chat: ChatSession | None,
    existing_case: InsuranceCaseRecord | None,
    assistant_code: str,
    analysis_mode: AnalysisMode,
    effective_message: str,
    visible_message: str,
    attachments: list,
    boundary,
) -> AgentRunResponse:
    message = _case_boundary_message(boundary)
    chat_payload = None
    if chat and existing_case:
        chat_payload = await db_ops.get_or_create_chat(
            user_id=user.id,
            chat_id=chat.id,
            title=existing_case.title,
            scenario=scenario,
            assistant_code=assistant_code,
            case_record_id=existing_case.id,
            case_number=existing_case.case_number,
        )
        if chat_payload:
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="user",
                content=visible_message,
                payload={
                    "attachments": _attachments_to_payload(attachments),
                    "case_boundary": boundary.decision,
                    "pending_case_boundary_source": boundary.decision == BOUNDARY_AMBIGUOUS,
                },
            )
            await db_ops.add_chat_message(
                chat_id=chat_payload["id"],
                role="assistant",
                content=message,
                payload={
                    "scenario": scenario.value,
                    "assistant_code": assistant_code,
                    "case_record_id": existing_case.id,
                    "case_boundary": boundary.decision,
                    "case_boundary_reason": boundary.reason,
                    "case_boundary_conflicts": boundary.conflicts,
                    "pending_case_boundary": boundary.decision == BOUNDARY_AMBIGUOUS,
                    "pending_effective_message": effective_message,
                    "pending_visible_message": visible_message,
                    "pending_patch": boundary.extracted_patch,
                    "pending_attachments": _attachments_to_payload(attachments),
                },
            )
            chat_payload["last_message"] = message

    return AgentRunResponse(
        scenario=scenario,
        analysis_mode=analysis_mode,
        status=RequestStatus.COMPLETED,
        message=message,
        chat=chat_payload,
        case=db_ops.case_to_out(existing_case) if existing_case else None,
        assistant_message=message,
    )


def _case_boundary_message(boundary) -> str:
    if boundary.decision == BOUNDARY_NEW_CASE:
        return (
            "Похоже, вы описали другой страховой случай. Текущий чат уже связан с отдельным кейсом, "
            "поэтому я не буду смешивать данные. Создайте новый чат для нового страхового случая."
        )
    if boundary.decision == BOUNDARY_AMBIGUOUS:
        conflict_fields = ", ".join(item.get("field", "") for item in boundary.conflicts if item.get("field"))
        suffix = f" Конфликтующие поля: {conflict_fields}." if conflict_fields else ""
        return (
            "Не могу уверенно понять, относится ли сообщение к текущему страховому случаю или к новому. "
            "Уточните, пожалуйста, это дополнение к текущему кейсу или нужно создать новый чат."
            f"{suffix}"
        )
    return "Сообщение не было добавлено к текущему кейсу."


def _merge_case_description(existing: str, addition: str) -> str:
    addition = addition.strip()
    if not existing:
        return addition
    if addition in existing:
        return existing
    return f"{existing}\n\nДополнение пользователя: {addition}"


def _extract_case_data(description: str) -> dict:
    client_data = {field: None for field in CLIENT_FIELDS}
    client_data.update(_extract_client_data(description))
    incident_date = _first_match(description, [r"(?:ДТП|происшествие|случай)\s*(?:произошло|произошел|от)?\s*(\d{2}\.\d{2}\.\d{4})", r"\b(\d{2}\.\d{2}\.\d{4})\b"])
    participants = _extract_participants(description)
    return {
        "client_data": client_data,
        "incident_date": incident_date,
        "incident_description": description,
        "participants": participants,
    }


CLIENT_FIELDS = [
    "last_name",
    "first_name",
    "middle_name",
    "birth_date",
    "phone",
    "email",
    "document_country",
    "document_type",
    "document_series",
    "document_number",
    "registration_address",
    "actual_address",
]


def _extract_client_data(description: str) -> dict:
    data: dict[str, str | None] = {}
    fio = _first_groups(
        description,
        [
            r"(?:заявитель|клиент|страхователь|потерпевший)\s+([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ][а-яё-]+)",
            r"\b([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ][а-яё-]+)\b",
        ],
    )
    if fio:
        data["last_name"], data["first_name"], data["middle_name"] = fio

    data["birth_date"] = _first_match(description, [r"(?:дата рождения|др|родился|родилась)[:\s]+(\d{2}\.\d{2}\.\d{4})"])
    data["phone"] = _first_match(description, [r"(\+7[\s(]?\d{3}[\s)]?[\d\s-]{7,})", r"(8[\s(]?\d{3}[\s)]?[\d\s-]{7,})"])
    data["email"] = _first_match(description, [r"([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})"])
    data["document_country"] = _first_match(description, [r"(?:страна выдачи документа|страна выдачи)[:\s]+([А-ЯЁа-яёA-Za-z ]+)"])
    data["document_type"] = _first_match(description, [r"(?:тип документа|документ)[:\s]+([А-ЯЁа-яёA-Za-z ]+?)(?:,|;|\.| серия| номер|$)"])
    data["document_series"] = _first_match(description, [r"(?:серия)[:\s]+([0-9A-ZА-ЯЁ -]{2,12})"])
    data["document_number"] = _first_match(description, [r"(?:номер документа|номер паспорта|номер)[:\s]+([0-9A-ZА-ЯЁ -]{3,20})"])
    data["registration_address"] = _first_match(description, [r"(?:адрес регистрации|зарегистрирован[а]?\s+по адресу)[:\s]+(.+?)(?:\.|;|, адрес фактического|$)"])
    data["actual_address"] = _first_match(description, [r"(?:адрес фактического проживания|фактически проживает)[:\s]+(.+?)(?:\.|;|$)"])
    return {key: _clean_value(value) for key, value in data.items() if value}


def _extract_participants(description: str) -> list[dict]:
    participants = []
    for role in ["заявитель", "потерпевший", "виновник", "страхователь"]:
        match = re.search(rf"{role}\s+([А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+)?)", description, flags=re.IGNORECASE)
        if match:
            participants.append({"role": role, "name": match.group(1)})
    return participants


def _first_match(text: str, patterns: list[str]) -> str | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _clean_value(match.group(1))
    return None


def _first_groups(text: str, patterns: list[str]) -> tuple[str, ...] | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return tuple(_clean_value(item) for item in match.groups())
    return None


def _clean_value(value: str) -> str:
    return " ".join(value.strip(" ,;.\n\t").split())


def _insurance_type_for_assistant(assistant_code: str) -> str:
    return "medical" if assistant_code == "MEDICAL_INSURANCE_AGENT" else "auto"


def _generate_case_number(insurance_type: str) -> str:
    prefix = "MED" if insurance_type == "medical" else "AUTO"
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def _build_case_title(description: str, extracted: dict, insurance_type: str) -> str:
    client = extracted["client_data"]
    name = " ".join(part for part in [client.get("last_name"), client.get("first_name")] if part)
    date = extracted.get("incident_date")
    prefix = "Медицинский случай" if insurance_type == "medical" else "ОСАГО"
    if date and name:
        return f"{prefix}: {date}, {name}"
    if name:
        return f"{prefix}: {name}"
    compact = " ".join(description.split())
    if len(compact) > 42:
        compact = f"{compact[:39]}..."
    return f"{prefix}: {compact or 'новый случай'}"


def _build_summary(description: str) -> str:
    compact = " ".join(description.split())
    return compact[:500]


def _build_case_analysis_description(case_record: InsuranceCaseRecord) -> str:
    client_data = case_record.client_data_json or {}
    client_lines = [f"{key}: {value}" for key, value in client_data.items() if value]
    client_block = "\n".join(client_lines) if client_lines else "Клиентские данные явно не выделены."
    return (
        f"Номер страхового случая: {case_record.case_number}\n"
        f"Тип страхования: {case_record.insurance_type}\n"
        f"Дата происшествия: {case_record.incident_date or 'не указана'}\n"
        f"Описание страхового случая:\n{case_record.raw_description}\n\n"
        f"Извлеченные данные клиента:\n{client_block}\n"
        "Необходимо провести структурированный анализ страхового случая."
    )


def _analysis_message(status: str, result_id: str | None, error_message: str | None = None) -> str:
    if status == RequestStatus.COMPLETED.value and result_id:
        return "Анализ страхового случая выполнен."
    if status == RequestStatus.FAILED.value:
        if error_message:
            return _friendly_analysis_error(error_message)
        return "Не удалось выполнить анализ страхового случая."
    return "Запрос на структурированный анализ страхового случая создан."


def _friendly_analysis_error(error_message: str) -> str:
    lowered = error_message.lower()
    if "user location is not supported" in lowered:
        return (
            "Не удалось выполнить анализ: текущий LLM-провайдер недоступен из этого региона. "
            "Переключите LLM_PRIMARY_PROVIDER на доступный провайдер, например gigachat, или настройте доступ к Gemini."
        )
    if "gemini_api_key must be set" in lowered:
        return "Не удалось выполнить анализ: для Gemini не задан GEMINI_API_KEY."
    if "gigachat_auth_key must be set" in lowered:
        return "Не удалось выполнить анализ: для GigaChat не задан GIGACHAT_AUTH_KEY."
    return "Не удалось выполнить анализ страхового случая: внешний LLM-провайдер вернул ошибку."
