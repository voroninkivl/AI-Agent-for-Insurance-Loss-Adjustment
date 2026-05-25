from enum import Enum


class AnalysisMode(str, Enum):
    PROMPTS_ONLY = "PROMPTS_ONLY"
    RAG_ONLY = "RAG_ONLY"
    PROMPTS_RAG = "PROMPTS_RAG"


class AgentScenario(str, Enum):
    CASE_ANALYSIS = "case_analysis"
    DOCUMENT_SEARCH = "document_search"
    CASE_SEARCH = "case_search"


class RequestStatus(str, Enum):
    ACCEPTED = "ACCEPTED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Decision(str, Enum):
    APPROVED = "APPROVED"
    DENIED = "DENIED"
    REQUEST_MORE_INFO = "REQUEST_MORE_INFO"
    ESCALATE = "ESCALATE"


class QuestionAnswer(str, Enum):
    YES = "YES"
    NO = "NO"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    NOT_APPLICABLE = "NOT_APPLICABLE"
