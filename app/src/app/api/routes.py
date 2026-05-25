import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import Response

from src.app.api.dependencies import get_current_user
from src.app.core.config import settings
from src.app.core.security import create_access_token
from src.app.models.models import SystemUser
from src.app.schemas.api import (
    AgentRunCreate,
    AgentRunResponse,
    AgentScenariosResponse,
    AnalysisRequestAccepted,
    AnalysisRequestCreate,
    AnalysisRequestStatusOut,
    AnalysisResultOut,
    AssistantsResponse,
    AssistantOut,
    ChatDetailOut,
    ChatsResponse,
    CitationOut,
    FinalAnswer,
    LoginRequest,
    LoginResponse,
    QuestionResult,
    UploadedDocumentOut,
    UserOut,
    UserProfilePhotoResponse,
)
from src.app.services import db_ops
from src.app.services.agent_scenarios import AgentScenarioService
from src.app.services.analysis_processor import AnalysisProcessor
from src.app.services.document_uploads import safe_filename, storage_url_for, upload_document_bytes
from src.app.services.minio_service import MinioService

router = APIRouter()


def ensure_same_user(requested_user_id: str | None, current_user: SystemUser) -> None:
    if requested_user_id and requested_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access to another user is forbidden")


def ensure_request_owner(request_user_id: str | None, current_user: SystemUser) -> None:
    if request_user_id and request_user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Request not found")


@router.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@router.get("/api/v1/assistants", response_model=AssistantsResponse)
async def list_assistants(current_user: SystemUser = Depends(get_current_user)) -> AssistantsResponse:
    rows = await db_ops.get_available_assistants_for_user(current_user)
    assistants = [
        AssistantOut(
            assistant_code=assistant.assistant_code,
            display_name=assistant.display_name,
            description=assistant.description,
            supported_modes=version.supported_modes,
            department_code=assistant.department_code,
            product_line=assistant.product_line,
        )
        for assistant, version in rows
    ]
    return AssistantsResponse(assistants=assistants)


@router.post("/api/v1/auth/login", response_model=LoginResponse)
async def login(payload: LoginRequest) -> LoginResponse:
    user = await db_ops.authenticate_user(payload.username, payload.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    assistants = await db_ops.get_available_assistants_for_user(user)
    access_token, expires_in = create_access_token(user.id)
    return LoginResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserOut(**db_ops.user_to_out(user)),
        available_assistants=[
            AssistantOut(**db_ops.assistant_to_out(assistant, version))
            for assistant, version in assistants
        ],
    )


@router.get("/api/v1/auth/me", response_model=UserOut)
async def get_me(current_user: SystemUser = Depends(get_current_user)) -> UserOut:
    return UserOut(**db_ops.user_to_out(current_user))


@router.post("/api/v1/uploads/documents", response_model=UploadedDocumentOut)
async def upload_document(
    user_id: str | None = None,
    file: UploadFile = File(...),
    current_user: SystemUser = Depends(get_current_user),
) -> UploadedDocumentOut:
    ensure_same_user(user_id, current_user)
    data = await file.read()
    try:
        payload = upload_document_bytes(
            data=data,
            filename=file.filename or "document.txt",
            content_type=file.content_type,
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return UploadedDocumentOut(**payload)


@router.post("/api/v1/users/me/profile-photo", response_model=UserProfilePhotoResponse)
async def upload_current_user_profile_photo(
    file: UploadFile = File(...),
    current_user: SystemUser = Depends(get_current_user),
) -> UserProfilePhotoResponse:
    return await _upload_profile_photo(current_user, file)


@router.post("/api/v1/users/{user_id}/profile-photo", response_model=UserProfilePhotoResponse)
async def upload_profile_photo(
    user_id: str,
    file: UploadFile = File(...),
    current_user: SystemUser = Depends(get_current_user),
) -> UserProfilePhotoResponse:
    ensure_same_user(user_id, current_user)
    return await _upload_profile_photo(current_user, file)


async def _upload_profile_photo(user: SystemUser, file: UploadFile) -> UserProfilePhotoResponse:
    content_type = file.content_type or "application/octet-stream"
    if not content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Загрузите изображение")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Файл пустой")
    if len(data) > settings.upload_max_bytes:
        raise HTTPException(status_code=400, detail="Файл слишком большой")

    filename = safe_filename(file.filename or "profile-photo")
    object_key = f"profile-photos/{user.id}/{uuid.uuid4().hex}-{filename}"
    MinioService().upload_bytes(data=data, object_key=object_key, content_type=content_type)

    updated = await db_ops.update_user_profile_photo(
        user.id,
        profile_photo_url=storage_url_for(settings.minio_bucket, object_key),
        profile_photo_object_key=object_key,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="User not found")

    return UserProfilePhotoResponse(user=UserOut(**db_ops.user_to_out(updated)))


@router.get("/api/v1/users/{user_id}/profile-photo")
async def get_profile_photo(user_id: str) -> Response:
    user = await db_ops.get_user(user_id)
    if user is None or not user.profile_photo_object_key:
        raise HTTPException(status_code=404, detail="Profile photo not found")

    data, content_type = MinioService().read_object(settings.minio_bucket, user.profile_photo_object_key)
    return Response(content=data, media_type=content_type or "application/octet-stream")


@router.get("/api/v1/chats", response_model=ChatsResponse)
async def list_chats(
    user_id: str | None = None,
    current_user: SystemUser = Depends(get_current_user),
) -> ChatsResponse:
    ensure_same_user(user_id, current_user)
    return ChatsResponse(chats=await db_ops.list_chats(current_user.id))


@router.get("/api/v1/chats/{chat_id}", response_model=ChatDetailOut)
async def get_chat(
    chat_id: str,
    user_id: str | None = None,
    current_user: SystemUser = Depends(get_current_user),
) -> ChatDetailOut:
    ensure_same_user(user_id, current_user)
    chat = await db_ops.get_chat_detail(chat_id, current_user.id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found")
    return ChatDetailOut(**chat)


@router.get("/api/v1/agent/scenarios", response_model=AgentScenariosResponse)
async def list_agent_scenarios(current_user: SystemUser = Depends(get_current_user)) -> AgentScenariosResponse:
    return AgentScenariosResponse(scenarios=AgentScenarioService().list_scenarios())


@router.post("/api/v1/agent/scenario-runs", response_model=AgentRunResponse)
async def run_agent_scenario(
    payload: AgentRunCreate,
    request: Request,
    current_user: SystemUser = Depends(get_current_user),
) -> AgentRunResponse:
    ensure_same_user(payload.user_id, current_user)
    payload = payload.model_copy(update={"user_id": current_user.id})
    try:
        return await AgentScenarioService().run(
            payload,
            client_trace_id=request.headers.get("X-Client-Trace-Id"),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/v1/analysis-requests", response_model=AnalysisRequestAccepted, status_code=status.HTTP_202_ACCEPTED)
async def create_analysis_request(
    payload: AnalysisRequestCreate,
    request: Request,
    current_user: SystemUser = Depends(get_current_user),
) -> AnalysisRequestAccepted:
    resolved = await db_ops.resolve_default_assistant_version(payload.assistant_code)
    if not resolved:
        raise HTTPException(status_code=404, detail="Unknown assistant_code")
    if not db_ops.user_can_access_assistant(current_user, payload.assistant_code):
        raise HTTPException(status_code=403, detail="Assistant is not available for this user")

    _, version = resolved
    if payload.analysis_mode.value not in version.supported_modes:
        raise HTTPException(status_code=400, detail="analysis_mode is not supported for this assistant")

    client_trace_id = request.headers.get("X-Client-Trace-Id")
    req = await db_ops.create_request(
        assistant_code=payload.assistant_code,
        analysis_mode=payload.analysis_mode.value,
        case_payload=payload.case.model_dump(),
        client_trace_id=client_trace_id,
        user_id=current_user.id,
    )
    if settings.process_requests_inline:
        await AnalysisProcessor().process_request(req.id)
    return AnalysisRequestAccepted(request_id=req.id, status=req.status)


@router.get("/api/v1/analysis-requests/{request_id}", response_model=AnalysisRequestStatusOut)
async def get_request_status(
    request_id: str,
    current_user: SystemUser = Depends(get_current_user),
) -> AnalysisRequestStatusOut:
    req = await db_ops.get_request(request_id)
    if req is None:
        raise HTTPException(status_code=404, detail="Request not found")
    ensure_request_owner(req.user_id, current_user)
    return AnalysisRequestStatusOut(
        request_id=req.id,
        assistant_code=req.assistant_code,
        requested_analysis_mode=req.requested_analysis_mode,
        status=req.status,
        result_id=req.result_id,
        error_code=req.error_code,
        error_message=req.error_message,
    )


@router.get("/api/v1/analysis-results/{result_id}", response_model=AnalysisResultOut)
async def get_analysis_result(
    result_id: str,
    current_user: SystemUser = Depends(get_current_user),
) -> AnalysisResultOut:
    bundle = await db_ops.get_result_bundle(result_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Result not found")

    result, run, req, questions, citations = bundle
    ensure_request_owner(req.user_id, current_user)
    payload = result.assistant_result_json
    return AnalysisResultOut(
        result_id=result.id,
        request_id=req.id,
        assistant_code=req.assistant_code,
        analysis_mode=run.analysis_mode_resolved,
        assistant_result_schema_version=result.assistant_result_schema_version,
        final_answer=FinalAnswer(**payload["final_answer"]),
        question_results=[
            QuestionResult(
                order=item.question_order,
                code=item.question_code,
                question=item.question_text,
                answer=item.answer,
                answer_label=item.answer_label,
                explanation=item.explanation,
            )
            for item in questions
        ],
        citations=[
            CitationOut(
                source_type=item.source_type,
                source_id=item.source_id,
                title=item.title,
                snippet=item.snippet,
            )
            for item in citations
        ],
    )
