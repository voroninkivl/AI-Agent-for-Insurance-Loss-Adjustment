from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from src.app.core.enums import AgentScenario, AnalysisMode, Decision, QuestionAnswer, RequestStatus


class CasePayload(BaseModel):
    description: str = Field(min_length=5)


class AnalysisRequestCreate(BaseModel):
    assistant_code: str
    analysis_mode: AnalysisMode
    case: CasePayload


class AnalysisRequestAccepted(BaseModel):
    request_id: str
    status: RequestStatus


class AssistantOut(BaseModel):
    assistant_code: str
    display_name: str
    description: str | None = None
    supported_modes: list[AnalysisMode]
    department_code: str | None = None
    product_line: str | None = None


class AssistantsResponse(BaseModel):
    assistants: list[AssistantOut]


class AgentScenarioOut(BaseModel):
    scenario: AgentScenario
    display_name: str
    description: str
    default_analysis_mode: AnalysisMode
    supported_analysis_modes: list[AnalysisMode]
    input_placeholder: str


class AgentScenariosResponse(BaseModel):
    scenarios: list[AgentScenarioOut]


class UploadedDocumentOut(BaseModel):
    filename: str
    content_type: str | None = None
    size_bytes: int
    object_key: str
    storage_url: str
    checksum: str
    extracted_text: str


class AgentRunCreate(BaseModel):
    scenario: AgentScenario
    message: str = Field(min_length=1)
    assistant_code: str | None = None
    analysis_mode: AnalysisMode | None = None
    user_id: str | None = None
    chat_id: str | None = None
    attachments: list[UploadedDocumentOut] = Field(default_factory=list)


class AgentSearchResultOut(BaseModel):
    source_type: str
    source_id: str
    title: str
    snippet: str
    score: float
    metadata: dict = Field(default_factory=dict)


class AgentRunResponse(BaseModel):
    scenario: AgentScenario
    analysis_mode: AnalysisMode
    status: RequestStatus
    message: str
    request_id: str | None = None
    result_id: str | None = None
    chat: "ChatOut | None" = None
    case: "InsuranceCaseOut | None" = None
    assistant_message: str | None = None
    search_results: list[AgentSearchResultOut] = Field(default_factory=list)
    analysis_result: dict | None = None


class LoginRequest(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str
    role: str
    department_code: str
    default_assistant_code: str
    accessible_assistant_codes: list[str] = Field(default_factory=list)
    profile_photo_url: str | None = None


class UserProfilePhotoResponse(BaseModel):
    user: UserOut


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut
    available_assistants: list[AssistantOut] = Field(default_factory=list)


class InsuranceCaseOut(BaseModel):
    id: str
    case_number: str
    title: str
    assistant_code: str
    department_code: str
    insurance_type: str
    raw_description: str
    incident_date: str | None = None
    incident_description: str | None = None
    participants: list[dict] = Field(default_factory=list)
    client_data: dict = Field(default_factory=dict)
    summary: str | None = None


class ChatOut(BaseModel):
    id: str
    title: str
    scenario: AgentScenario
    assistant_code: str | None = None
    case_record_id: str | None = None
    case_number: str | None = None
    last_message: str | None = None
    created_at: datetime
    updated_at: datetime


class ChatMessageOut(BaseModel):
    id: str
    role: str
    content: str
    payload: dict = Field(default_factory=dict)
    created_at: datetime


class ChatsResponse(BaseModel):
    chats: list[ChatOut]


class ChatDetailOut(ChatOut):
    messages: list[ChatMessageOut] = Field(default_factory=list)


class AnalysisRequestStatusOut(BaseModel):
    request_id: str
    assistant_code: str
    requested_analysis_mode: AnalysisMode
    status: RequestStatus
    result_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class FinalAnswer(BaseModel):
    decision: Decision
    summary: str
    reasoning: str
    confidence: float
    human_review_required: bool


class QuestionResult(BaseModel):
    order: int
    code: str
    question: str
    answer: QuestionAnswer
    answer_label: str
    explanation: str


class CitationOut(BaseModel):
    source_type: str
    source_id: str
    title: str
    snippet: str


class AnalysisResultOut(BaseModel):
    result_id: str
    request_id: str
    assistant_code: str
    analysis_mode: AnalysisMode
    assistant_result_schema_version: str
    final_answer: FinalAnswer
    question_results: list[QuestionResult]
    citations: list[CitationOut]


class LlmFinalAnswer(BaseModel):
    decision: Decision
    summary: str
    reasoning: str
    confidence: float
    human_review_required: bool


class LlmQuestionResult(BaseModel):
    order: int
    code: str
    question: str
    answer: QuestionAnswer
    explanation: str


class LlmCaseIntake(BaseModel):
    case_boundary: str = "same_case"
    case_patch: dict[str, Any] = Field(default_factory=dict)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    confidence: float | None = None
    reason: str | None = None


class LlmStructuredResponse(BaseModel):
    final_answer: LlmFinalAnswer
    question_results: list[LlmQuestionResult]
    case_intake: LlmCaseIntake | None = None
