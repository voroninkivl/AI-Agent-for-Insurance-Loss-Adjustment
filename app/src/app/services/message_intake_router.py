from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from src.app.models.models import InsuranceCaseRecord
from src.app.services.case_intake import (
    BOUNDARY_AMBIGUOUS,
    BOUNDARY_NEW_CASE,
    BOUNDARY_SAME_CASE,
    DUPLICATE_CASE_INPUT,
    REANALYZE_REQUEST,
    CaseBoundaryDecision,
    case_patch_has_new_facts,
    evaluate_case_boundary,
    is_duplicate_case_input,
)
from src.app.services.referenced_case_analysis import (
    REFERENCED_CASE_ANALYSIS,
    CaseReferenceResolution,
    resolve_case_reference,
)
from src.app.services.referenced_document_details import (
    REFERENCED_DOCUMENT_DETAILS,
    DocumentReferenceResolution,
    resolve_document_reference,
)


MESSAGE_INTENT_NOISE_FOLLOW_UP = "NOISE_FOLLOW_UP"
MESSAGE_INTENT_TARGETED_CASE_QA = "TARGETED_CASE_QA"
MESSAGE_INTENT_ONLY_CASE_REFERENCE = "ONLY_CASE_REFERENCE"
MESSAGE_INTENT_MISSING_CASE_DESCRIPTION = "MISSING_CASE_DESCRIPTION"
MESSAGE_INTENT_CASE_BOUNDARY_BLOCKED = "CASE_BOUNDARY_BLOCKED"
MESSAGE_INTENT_NEW_CASE_INPUT = "NEW_CASE_INPUT"
MESSAGE_INTENT_SAME_CASE_UPDATE = "SAME_CASE_UPDATE"
MESSAGE_INTENT_EXISTING_ANALYSIS_REQUEST = "EXISTING_ANALYSIS_REQUEST"
MESSAGE_INTENT_CASE_SEARCH_QUERY = "CASE_SEARCH_QUERY"
MESSAGE_INTENT_REFERENCED_CASE_CLARIFICATION = "REFERENCED_CASE_CLARIFICATION"
MESSAGE_INTENT_DOCUMENT_SEARCH_QUERY = "DOCUMENT_SEARCH_QUERY"
MESSAGE_INTENT_REFERENCED_DOCUMENT_CLARIFICATION = "REFERENCED_DOCUMENT_CLARIFICATION"


@dataclass(frozen=True, slots=True)
class MessageIntentDecision:
    intent: str
    reason: str
    boundary: CaseBoundaryDecision | None = None
    incoming_patch: dict[str, Any] | None = None
    reference_resolution: CaseReferenceResolution | DocumentReferenceResolution | None = None
    search_results: list[dict] | None = None

    @property
    def message_class(self) -> str | None:
        if self.intent in {DUPLICATE_CASE_INPUT, REANALYZE_REQUEST, MESSAGE_INTENT_SAME_CASE_UPDATE}:
            return self.intent
        return None

    def intake_payload(self, *, case_state_updated: bool) -> dict[str, Any] | None:
        message_class = self.message_class
        if not message_class:
            return None
        return {
            "message_class": message_class,
            "case_state_updated": case_state_updated,
            "intent_reason": self.reason,
        }


def route_case_analysis_message(
    *,
    existing_case: InsuranceCaseRecord | None,
    message: str,
    insurance_type: str,
    incoming_patch_override: dict[str, Any] | None = None,
) -> MessageIntentDecision:
    if existing_case is not None and _looks_like_noise_follow_up(message):
        return MessageIntentDecision(intent=MESSAGE_INTENT_NOISE_FOLLOW_UP, reason="noise_follow_up")

    if existing_case is not None and _looks_like_targeted_case_question(message):
        return MessageIntentDecision(intent=MESSAGE_INTENT_TARGETED_CASE_QA, reason="targeted_case_question")

    if existing_case is not None and _looks_like_existing_analysis_request(message):
        return MessageIntentDecision(
            intent=MESSAGE_INTENT_EXISTING_ANALYSIS_REQUEST,
            reason="existing_analysis_requested",
        )

    if _looks_like_only_case_reference(message):
        return MessageIntentDecision(intent=MESSAGE_INTENT_ONLY_CASE_REFERENCE, reason="only_case_reference")

    if existing_case is None and not _looks_like_case_description(message):
        return MessageIntentDecision(
            intent=MESSAGE_INTENT_MISSING_CASE_DESCRIPTION,
            reason="missing_initial_case_description",
        )

    boundary = None
    if incoming_patch_override is None:
        boundary = evaluate_case_boundary(
            existing_case=existing_case,
            new_message=message,
            insurance_type=insurance_type,
        )
        if boundary.is_blocking:
            return MessageIntentDecision(
                intent=MESSAGE_INTENT_CASE_BOUNDARY_BLOCKED,
                reason=boundary.reason,
                boundary=boundary,
                incoming_patch=boundary.extracted_patch,
            )
        incoming_patch = boundary.extracted_patch
    else:
        incoming_patch = incoming_patch_override

    if existing_case is not None and _looks_like_reanalysis_request(message):
        return MessageIntentDecision(
            intent=REANALYZE_REQUEST,
            reason="explicit_reanalysis_request",
            boundary=boundary,
            incoming_patch=incoming_patch,
        )

    if existing_case is not None and is_duplicate_case_input(existing_case, message):
        return MessageIntentDecision(
            intent=DUPLICATE_CASE_INPUT,
            reason="accepted_case_fingerprint_or_description_match",
            boundary=boundary,
            incoming_patch=incoming_patch,
        )

    if existing_case is not None and not case_patch_has_new_facts(
        existing_case=existing_case,
        patch=incoming_patch,
        message=message,
    ):
        return MessageIntentDecision(
            intent=DUPLICATE_CASE_INPUT,
            reason="same_case_without_new_facts",
            boundary=boundary,
            incoming_patch=incoming_patch,
        )

    if existing_case is not None:
        return MessageIntentDecision(
            intent=MESSAGE_INTENT_SAME_CASE_UPDATE,
            reason="same_case_with_new_facts",
            boundary=boundary,
            incoming_patch=incoming_patch,
        )

    return MessageIntentDecision(
        intent=MESSAGE_INTENT_NEW_CASE_INPUT,
        reason="initial_case_description",
        boundary=boundary,
        incoming_patch=incoming_patch,
    )


def route_case_search_message(
    *,
    existing_case: InsuranceCaseRecord,
    message: str,
    insurance_type: str,
    latest_search_results: list[dict] | None = None,
) -> MessageIntentDecision:
    if latest_search_results:
        reference_resolution = resolve_case_reference(message, latest_search_results)
        if reference_resolution.status == "resolved" and reference_resolution.result:
            return MessageIntentDecision(
                intent=REFERENCED_CASE_ANALYSIS,
                reason=reference_resolution.reason or "referenced_case_resolved",
                reference_resolution=reference_resolution,
                search_results=latest_search_results,
            )
        if reference_resolution.status == "ambiguous":
            return MessageIntentDecision(
                intent=MESSAGE_INTENT_REFERENCED_CASE_CLARIFICATION,
                reason=reference_resolution.reason or "referenced_case_ambiguous",
                reference_resolution=reference_resolution,
                search_results=latest_search_results,
            )

    boundary = evaluate_case_boundary(
        existing_case=existing_case,
        new_message=message,
        insurance_type=insurance_type,
    )
    if boundary.is_blocking:
        return MessageIntentDecision(
            intent=MESSAGE_INTENT_CASE_BOUNDARY_BLOCKED,
            reason=boundary.reason,
            boundary=boundary,
            incoming_patch=boundary.extracted_patch,
        )

    return MessageIntentDecision(
        intent=MESSAGE_INTENT_CASE_SEARCH_QUERY,
        reason="search_query",
        boundary=boundary,
        incoming_patch=boundary.extracted_patch,
    )


def route_document_search_message(
    *,
    existing_case: InsuranceCaseRecord,
    message: str,
    insurance_type: str,
    latest_search_results: list[dict] | None = None,
) -> MessageIntentDecision:
    if latest_search_results:
        reference_resolution = resolve_document_reference(message, latest_search_results)
        if reference_resolution.status == "resolved" and reference_resolution.result:
            return MessageIntentDecision(
                intent=REFERENCED_DOCUMENT_DETAILS,
                reason=reference_resolution.reason or "referenced_document_resolved",
                reference_resolution=reference_resolution,
                search_results=latest_search_results,
            )
        if reference_resolution.status == "ambiguous":
            return MessageIntentDecision(
                intent=MESSAGE_INTENT_REFERENCED_DOCUMENT_CLARIFICATION,
                reason=reference_resolution.reason or "referenced_document_ambiguous",
                reference_resolution=reference_resolution,
                search_results=latest_search_results,
            )

    boundary = evaluate_case_boundary(
        existing_case=existing_case,
        new_message=message,
        insurance_type=insurance_type,
    )
    if boundary.is_blocking:
        return MessageIntentDecision(
            intent=MESSAGE_INTENT_CASE_BOUNDARY_BLOCKED,
            reason=boundary.reason,
            boundary=boundary,
            incoming_patch=boundary.extracted_patch,
        )

    return MessageIntentDecision(
        intent=MESSAGE_INTENT_DOCUMENT_SEARCH_QUERY,
        reason="document_search_query",
        boundary=boundary,
        incoming_patch=boundary.extracted_patch,
    )


def classify_boundary_resolution_reply(message: str) -> str:
    lowered = message.strip().lower()
    if not lowered:
        return BOUNDARY_AMBIGUOUS

    new_case_markers = [
        "новый кейс",
        "новый случай",
        "другой кейс",
        "другой случай",
        "создать новый",
        "это новый",
        "это другой",
        "не тот же",
        "не текущий",
    ]
    same_case_markers = [
        "тот же",
        "тот самый",
        "этот же",
        "тот-же",
        "та же",
        "это все тот же",
        "это всё тот же",
        "к текущему",
        "текущий кейс",
        "текущий случай",
        "дополнение",
        "продолжение",
        "same case",
        "same",
    ]

    if any(marker in lowered for marker in new_case_markers):
        return BOUNDARY_NEW_CASE
    if lowered in {"да", "да.", "ага", "верно", "подтверждаю"}:
        return BOUNDARY_SAME_CASE
    if any(marker in lowered for marker in same_case_markers):
        return BOUNDARY_SAME_CASE
    return BOUNDARY_AMBIGUOUS


def _normalize_text(text: str) -> str:
    return " ".join(re.sub(r"[^a-zA-Zа-яА-ЯёЁ0-9?]+", " ", (text or "").lower()).split())


def _looks_like_reanalysis_request(message: str) -> bool:
    normalized = _normalize_text(message)
    if not normalized:
        return False
    markers = [
        "проанализируй заново",
        "проанализируй еще раз",
        "проанализируй ещё раз",
        "повторно проанализируй",
        "повторный анализ",
        "запусти анализ заново",
        "запусти повторную проверку",
        "запусти еще раз",
        "запусти ещё раз",
        "перепроверь",
        "перепроверить",
        "повтори анализ",
        "сделай повторный анализ",
        "reanalyze",
        "rerun analysis",
        "run again",
    ]
    if any(marker in normalized for marker in markers):
        return True

    short_commands = [
        "проанализируй",
        "проанализируй кейс",
        "проанализируй случай",
        "сделай анализ",
        "запусти анализ",
        "нужен анализ",
        "анализ кейса",
    ]
    return len(normalized) <= 80 and any(
        normalized == marker or normalized.startswith(f"{marker} ")
        for marker in short_commands
    )


def _looks_like_existing_analysis_request(message: str) -> bool:
    normalized = _normalize_text(message)
    if not normalized:
        return False
    if any(marker in normalized for marker in ["проанализируй", "переанализ", "перепроверь", "запусти", "проведи анализ", "сделай анализ"]):
        return False
    analysis_markers = [
        "анализ",
        "результат анализа",
        "готовый результат",
        "предыдущий результат",
        "последний результат",
        "ответ по анализу",
    ]
    action_markers = [
        "покажи",
        "приведи",
        "привести",
        "дай",
        "верни",
        "выведи",
        "открой",
        "напомни",
        "продублируй",
        "повтори ответ",
        "повтори результат",
        "еще раз",
        "ещё раз",
    ]
    return any(marker in normalized for marker in analysis_markers) and any(
        marker in normalized for marker in action_markers
    )


def _looks_like_noise_follow_up(message: str) -> bool:
    normalized = _normalize_text(message)
    if not normalized:
        return True
    if _looks_like_targeted_case_question(message):
        return False
    if any(marker in normalized for marker in ["проанализируй", "перепроверь", "повторно", "новый кейс", "другой случай"]):
        return False
    tokens = [token for token in normalized.replace("?", "").split() if token]
    if len(tokens) == 1:
        token = tokens[0]
        if len(token) <= 5 and token.isalpha():
            return True
    if len(normalized) <= 8 and "?" not in normalized:
        return True
    if re.fullmatch(r"[a-zA-Zа-яА-ЯёЁ]{1,6}", normalized) and not any(ch.isdigit() for ch in normalized):
        return True
    return False


def _looks_like_targeted_case_question(message: str) -> bool:
    normalized = _normalize_text(message)
    if not normalized:
        return False
    if any(marker in normalized for marker in ["новый кейс", "другой кейс", "другой случай", "по другому дтп"]):
        return False
    if any(marker in normalized for marker in ["проанализируй", "перепроверь", "заново", "повторно", "переанализ"]):
        return False
    question_prefixes = [
        "можно ли", "достаточно ли", "достаточны ли", "есть ли", "почему", "как определить",
        "нужно ли", "требуется ли", "согласованы ли", "огласованы ли", "какой", "какова",
    ]
    domain_markers = [
        "по описанию", "по текущему кейсу", "по сцен", "policy", "политике", "дтп", "маршрут",
        "урегулирования", "европротокол", "гибдд", "пву", "документ", "отказ", "ручн",
        "осмотр", "сведения", "пакет", "участник", "заявк", "омс", "дмс", "полис", "программа",
        "возмещение", "медицин", "услуг", "согласован",
    ]
    if any(normalized.startswith(prefix) for prefix in question_prefixes):
        return True
    if "?" in normalized and any(marker in normalized for marker in domain_markers):
        return True
    if any(prefix in normalized for prefix in question_prefixes) and any(marker in normalized for marker in domain_markers):
        return True
    return False


def _looks_like_only_case_reference(message: str) -> bool:
    stripped = message.strip()
    if len(stripped) > 32:
        return False
    return bool(
        re.fullmatch(
            r"(?:страховой\s+случай|случай|кейс|дело)?\s*(?:№|N|NO\.?)?\s*[0-9][0-9A-Za-zА-Яа-я-]{1,19}",
            stripped,
            flags=re.IGNORECASE,
        )
    )


def _looks_like_case_description(message: str) -> bool:
    normalized = message.strip().lower()
    if len(normalized) >= 80:
        return True
    keywords = [
        "дтп", "произош", "повреж", "заявитель", "клиент", "полис", "лечение", "врач", "диагноз",
        "омс", "дмс", "клиника", "госпитал", "услуга", "оплат", "возмещ",
    ]
    return len(normalized) >= 30 and any(keyword in normalized for keyword in keywords)
