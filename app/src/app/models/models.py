import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.app.db.base import Base


def uuid_str() -> str:
    return str(uuid.uuid4())


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=datetime.utcnow, nullable=False)


class SystemUser(Base, TimestampMixin):
    __tablename__ = "system_users"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    username: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    department_code: Mapped[str] = mapped_column(Text, nullable=False, default="auto_claims")
    default_assistant_code: Mapped[str] = mapped_column(Text, nullable=False, default="AUTO_INSURANCE_AGENT")
    accessible_assistant_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    profile_photo_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_photo_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    chats: Mapped[list["ChatSession"]] = relationship(back_populates="user")


class InsuranceCaseRecord(Base, TimestampMixin):
    __tablename__ = "insurance_case_records"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    case_number: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    case_number_normalized: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    assistant_code: Mapped[str] = mapped_column(Text, nullable=False, default="AUTO_INSURANCE_AGENT")
    department_code: Mapped[str] = mapped_column(Text, nullable=False, default="auto_claims")
    insurance_type: Mapped[str] = mapped_column(Text, nullable=False, default="auto")
    raw_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    incident_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    incident_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    participants_json: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    client_data_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_accepted_case_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    accepted_case_fingerprints_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ChatSession(Base, TimestampMixin):
    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    user_id: Mapped[str] = mapped_column(ForeignKey("system_users.id"), nullable=False)
    case_record_id: Mapped[str | None] = mapped_column(ForeignKey("insurance_case_records.id"), nullable=True)
    assistant_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    scenario: Mapped[str] = mapped_column(Text, nullable=False)
    case_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped["SystemUser"] = relationship(back_populates="chats")
    case_record: Mapped["InsuranceCaseRecord | None"] = relationship()
    messages: Mapped[list["ChatMessage"]] = relationship(back_populates="chat_session", cascade="all, delete-orphan")


class ChatMessage(Base, TimestampMixin):
    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    chat_session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id"), nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    chat_session: Mapped["ChatSession"] = relationship(back_populates="messages")


class Assistant(Base, TimestampMixin):
    __tablename__ = "assistants"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    assistant_code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    department_code: Mapped[str] = mapped_column(Text, nullable=False, default="auto_claims")
    product_line: Mapped[str | None] = mapped_column(Text, nullable=True)

    versions: Mapped[list["AssistantVersion"]] = relationship(back_populates="assistant")


class AssistantVersion(Base, TimestampMixin):
    __tablename__ = "assistant_versions"
    __table_args__ = (UniqueConstraint("assistant_id", "version_number"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    assistant_id: Mapped[str] = mapped_column(ForeignKey("assistants.id"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    supported_modes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    default_mode: Mapped[str] = mapped_column(Text, nullable=False)
    llm_provider: Mapped[str] = mapped_column(Text, nullable=False, default="mock")
    llm_model_name: Mapped[str] = mapped_column(Text, nullable=False)
    output_schema_version: Mapped[str] = mapped_column(Text, nullable=False, default="1.0")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    assistant: Mapped["Assistant"] = relationship(back_populates="versions")
    prompt_assets: Mapped[list["PromptAsset"]] = relationship(back_populates="assistant_version")
    question_templates: Mapped[list["AssistantQuestionTemplate"]] = relationship(back_populates="assistant_version")


class PromptAsset(Base, TimestampMixin):
    __tablename__ = "prompt_assets"
    __table_args__ = (UniqueConstraint("assistant_version_id", "asset_code"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    assistant_version_id: Mapped[str] = mapped_column(ForeignKey("assistant_versions.id"), nullable=False)
    asset_code: Mapped[str] = mapped_column(Text, nullable=False)
    asset_type: Mapped[str] = mapped_column(Text, nullable=False)
    storage_bucket: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    checksum: Mapped[str | None] = mapped_column(Text, nullable=True)

    assistant_version: Mapped["AssistantVersion"] = relationship(back_populates="prompt_assets")


class AssistantQuestionTemplate(Base, TimestampMixin):
    __tablename__ = "assistant_question_templates"
    __table_args__ = (UniqueConstraint("assistant_version_id", "question_code"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    assistant_version_id: Mapped[str] = mapped_column(ForeignKey("assistant_versions.id"), nullable=False)
    question_order: Mapped[int] = mapped_column(Integer, nullable=False)
    question_code: Mapped[str] = mapped_column(Text, nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    assistant_version: Mapped["AssistantVersion"] = relationship(back_populates="question_templates")


class KnowledgeBase(Base, TimestampMixin):
    __tablename__ = "knowledge_bases"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    kb_code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    collection_name: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model_name: Mapped[str] = mapped_column(Text, nullable=False)
    assistant_scope: Mapped[str] = mapped_column(Text, nullable=False)
    product_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class KnowledgeDocumentChunk(Base, TimestampMixin):
    __tablename__ = "knowledge_document_chunks"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    chunk_id: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    assistant_scope: Mapped[str] = mapped_column(Text, nullable=False)
    product_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    doc_type: Mapped[str] = mapped_column(Text, nullable=False, default="policy_rule")
    document_id: Mapped[str] = mapped_column(Text, nullable=False)
    document_title: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    storage_bucket: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    checksum: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class AssistantVersionKnowledgeBase(Base, TimestampMixin):
    __tablename__ = "assistant_version_knowledge_bases"
    __table_args__ = (UniqueConstraint("assistant_version_id", "knowledge_base_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    assistant_version_id: Mapped[str] = mapped_column(ForeignKey("assistant_versions.id"), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id"), nullable=False)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    top_k_raw: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    max_chunks_per_document: Mapped[int] = mapped_column(Integer, nullable=False, default=2)


class AnalysisRequest(Base, TimestampMixin):
    __tablename__ = "analysis_requests"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("system_users.id"), nullable=True)
    assistant_code: Mapped[str] = mapped_column(Text, nullable=False)
    requested_analysis_mode: Mapped[str] = mapped_column(Text, nullable=False)
    case_payload_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    client_trace_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalysisRun(Base, TimestampMixin):
    __tablename__ = "analysis_runs"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_request_id: Mapped[str] = mapped_column(ForeignKey("analysis_requests.id"), nullable=False)
    assistant_version_id: Mapped[str] = mapped_column(ForeignKey("assistant_versions.id"), nullable=False)
    analysis_mode_resolved: Mapped[str] = mapped_column(Text, nullable=False)
    execution_plan_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalysisRunPromptAsset(Base, TimestampMixin):
    __tablename__ = "analysis_run_prompt_assets"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), nullable=False)
    prompt_asset_id: Mapped[str] = mapped_column(ForeignKey("prompt_assets.id"), nullable=False)
    asset_code: Mapped[str] = mapped_column(Text, nullable=False)
    storage_bucket: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    checksum: Mapped[str | None] = mapped_column(Text, nullable=True)


class RetrievalHit(Base, TimestampMixin):
    __tablename__ = "retrieval_hits"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), nullable=False)
    chunk_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class LlmCall(Base, TimestampMixin):
    __tablename__ = "llm_calls"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model_name: Mapped[str] = mapped_column(Text, nullable=False)
    schema_name: Mapped[str] = mapped_column(Text, nullable=False)
    request_payload_meta_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    raw_response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_response_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AnalysisResult(Base, TimestampMixin):
    __tablename__ = "analysis_results"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_run_id: Mapped[str] = mapped_column(ForeignKey("analysis_runs.id"), nullable=False)
    assistant_result_schema_version: Mapped[str] = mapped_column(Text, nullable=False)
    final_decision: Mapped[str] = mapped_column(Text, nullable=False)
    final_summary: Mapped[str] = mapped_column(Text, nullable=False)
    final_reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    human_review_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    assistant_result_json: Mapped[dict] = mapped_column(JSON, nullable=False)


class AnalysisQuestionResult(Base, TimestampMixin):
    __tablename__ = "analysis_question_results"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_result_id: Mapped[str] = mapped_column(ForeignKey("analysis_results.id"), nullable=False)
    question_order: Mapped[int] = mapped_column(Integer, nullable=False)
    question_code: Mapped[str] = mapped_column(Text, nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    answer_label: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)


class AnalysisCitation(Base, TimestampMixin):
    __tablename__ = "analysis_citations"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_result_id: Mapped[str] = mapped_column(ForeignKey("analysis_results.id"), nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)


class AnalysisEvent(Base, TimestampMixin):
    __tablename__ = "analysis_events"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    analysis_request_id: Mapped[str] = mapped_column(ForeignKey("analysis_requests.id"), nullable=False)
    analysis_run_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    event_payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class OutboxEvent(Base, TimestampMixin):
    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=uuid_str)
    aggregate_type: Mapped[str] = mapped_column(Text, nullable=False)
    aggregate_id: Mapped[str] = mapped_column(Text, nullable=False)
    topic_name: Mapped[str] = mapped_column(Text, nullable=False)
    event_key: Mapped[str] = mapped_column(Text, nullable=False)
    headers_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="NEW")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
