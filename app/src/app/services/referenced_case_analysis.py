from __future__ import annotations

import re
from dataclasses import dataclass

from src.app.services.db_ops import normalize_case_number


REFERENCED_CASE_ANALYSIS = "REFERENCED_CASE_ANALYSIS"
CASE_SEARCH_RESULTS = "CASE_SEARCH_RESULTS"

GENERIC_TITLE_TOKENS = {
    "case",
    "found",
    "insurance",
    "reference",
    "кейс",
    "случай",
    "страховой",
    "страхового",
    "страховые",
    "найденный",
    "найденного",
    "найденные",
}

ORDINALS = {
    "1": 1,
    "1й": 1,
    "1ый": 1,
    "первый": 1,
    "первого": 1,
    "первом": 1,
    "первому": 1,
    "первым": 1,
    "первая": 1,
    "первую": 1,
    "2": 2,
    "2й": 2,
    "2ой": 2,
    "второй": 2,
    "второго": 2,
    "втором": 2,
    "второму": 2,
    "вторым": 2,
    "вторая": 2,
    "вторую": 2,
    "3": 3,
    "3й": 3,
    "3ий": 3,
    "третий": 3,
    "третьего": 3,
    "третьем": 3,
    "третьему": 3,
    "третьим": 3,
    "третья": 3,
    "третью": 3,
    "4": 4,
    "4й": 4,
    "четвертый": 4,
    "четвёртый": 4,
    "четвертого": 4,
    "четвёртого": 4,
    "четвертому": 4,
    "четвёртому": 4,
    "четвертым": 4,
    "четвёртым": 4,
    "5": 5,
    "5й": 5,
    "пятый": 5,
    "пятого": 5,
    "пятому": 5,
    "пятым": 5,
    "6": 6,
    "6й": 6,
    "шестой": 6,
    "шестого": 6,
    "шестому": 6,
    "шестым": 6,
    "7": 7,
    "7й": 7,
    "седьмой": 7,
    "седьмого": 7,
    "седьмому": 7,
    "седьмым": 7,
    "8": 8,
    "8й": 8,
    "восьмой": 8,
    "восьмого": 8,
    "восьмому": 8,
    "восьмым": 8,
    "9": 9,
    "9й": 9,
    "девятый": 9,
    "девятого": 9,
    "девятому": 9,
    "девятым": 9,
    "10": 10,
    "10й": 10,
    "десятый": 10,
    "десятого": 10,
    "десятому": 10,
    "десятым": 10,
}


@dataclass(frozen=True, slots=True)
class CaseReferenceResolution:
    status: str
    result: dict | None = None
    reason: str | None = None

    @property
    def is_reference_intent(self) -> bool:
        return self.status in {"resolved", "ambiguous"}


def resolve_case_reference(message: str, search_results: list[dict]) -> CaseReferenceResolution:
    results = [item for item in search_results if isinstance(item, dict)]
    if not message.strip() or not results:
        return CaseReferenceResolution(status="none")

    by_case_number = _match_by_case_number(message, results)
    if len(by_case_number) == 1:
        return CaseReferenceResolution(status="resolved", result=by_case_number[0], reason="case_number")
    if len(by_case_number) > 1:
        return CaseReferenceResolution(status="ambiguous", reason="case_number")

    if _has_document_reference_without_case_reference(message):
        return CaseReferenceResolution(status="none")

    rank = _extract_rank_reference(message)
    if rank is not None:
        for idx, result in enumerate(results, start=1):
            if _result_rank(result, idx) == rank:
                return CaseReferenceResolution(status="resolved", result=result, reason="rank")
        return CaseReferenceResolution(status="ambiguous", reason="rank_out_of_range")

    by_title = _match_by_title(message, results)
    if len(by_title) == 1:
        return CaseReferenceResolution(status="resolved", result=by_title[0], reason="title")
    if len(by_title) > 1:
        return CaseReferenceResolution(status="ambiguous", reason="title")

    if _has_deictic_case_reference(message):
        if len(results) == 1:
            return CaseReferenceResolution(status="resolved", result=results[0], reason="single_result")
        return CaseReferenceResolution(status="ambiguous", reason="deictic")

    if _has_reference_action(message):
        return CaseReferenceResolution(status="ambiguous", reason="reference_without_target")

    return CaseReferenceResolution(status="none")


def result_case_record_id(result: dict) -> str | None:
    metadata = result.get("metadata") or {}
    value = result.get("case_record_id") or metadata.get("case_record_id")
    return str(value) if value else None


def result_case_number(result: dict) -> str | None:
    metadata = result.get("metadata") or {}
    for value in (
        result.get("case_number"),
        metadata.get("case_number"),
        metadata.get("document_id"),
        result.get("source_id"),
    ):
        if value:
            return str(value)
    return None


def build_reference_clarification(search_results: list[dict]) -> str:
    options = []
    for idx, result in enumerate(search_results[:5], start=1):
        number = result_case_number(result) or result.get("source_id") or "без номера"
        title = result.get("title") or "найденный кейс"
        options.append(f"{idx}. №{number}: {title}")
    suffix = "\n".join(options)
    return (
        "Уточните, какой найденный кейс открыть для просмотра сохранённого анализа. "
        "Можно написать номер в выдаче или номер кейса.\n"
        f"{suffix}"
    )


def build_referenced_analysis_message(case_number: str | None, title: str | None) -> str:
    label = f"№{case_number}" if case_number else (title or "выбранного кейса")
    return f"Показал сохранённый анализ найденного кейса {label}."


def build_missing_analysis_message(case_number: str | None, title: str | None) -> str:
    label = f"№{case_number}" if case_number else (title or "выбранного кейса")
    return f"Для найденного кейса {label} пока нет сохранённого завершённого анализа."


def _match_by_case_number(message: str, results: list[dict]) -> list[dict]:
    compact_message = normalize_case_number(message)
    matches = []
    for result in results:
        identifiers = _result_identifiers(result)
        if any(identifier and identifier in compact_message for identifier in identifiers):
            matches.append(result)
    return _unique_results(matches)


def _match_by_title(message: str, results: list[dict]) -> list[dict]:
    message_tokens = set(_tokens(message))
    if not message_tokens:
        return []

    scored: list[tuple[int, dict]] = []
    for result in results:
        metadata = result.get("metadata") or {}
        title_text = " ".join(
            str(value)
            for value in (
                result.get("title"),
                metadata.get("document_title"),
                metadata.get("scenario"),
                metadata.get("scenario_type"),
                metadata.get("insurance_product"),
            )
            if value
        )
        title_tokens = [
            token
            for token in _tokens(title_text)
            if token not in GENERIC_TITLE_TOKENS and len(token) >= 3
        ]
        overlap = set(title_tokens) & message_tokens
        if len(overlap) >= 2:
            scored.append((len(overlap), result))

    if not scored:
        return []
    best_score = max(score for score, _ in scored)
    return _unique_results(result for score, result in scored if score == best_score)


def _extract_rank_reference(message: str) -> int | None:
    normalized = _normalize(message)
    tokens = normalized.split()
    for token in tokens:
        if token in ORDINALS:
            return ORDINALS[token]

    patterns = [
        r"(?:^|\s)(\d{1,2})(?:\s|-)?(?:й|ый|ой|ий)?\s+(?:кейс|случай|найденный|результат)",
        r"(?:кейс|случай|найденный|результат)\s+(?:номер\s+)?(\d{1,2})(?:\s|$)",
        r"(?:из\s+выдачи|в\s+выдаче)\s+(\d{1,2})(?:\s|$)",
    ]
    for pattern in patterns:
        match = re.search(pattern, normalized, flags=re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def _has_document_reference_without_case_reference(message: str) -> bool:
    normalized = _normalize(message)
    document_markers = ("документ", "норматив", "закон", "фз", "положение", "правил")
    case_markers = ("кейс", "случай", "дело")
    return any(item in normalized for item in document_markers) and not any(
        item in normalized for item in case_markers
    )


def _has_deictic_case_reference(message: str) -> bool:
    normalized = _normalize(message)
    case_markers = ("кейс", "случай", "дело")
    deictic_markers = ("этот", "этого", "этому", "тот", "того", "том", "такой")
    return any(item in normalized for item in case_markers) and any(item in normalized for item in deictic_markers)


def _has_reference_action(message: str) -> bool:
    normalized = _normalize(message)
    case_markers = ("кейс", "случай", "дело", "найден", "выдач")
    action_markers = (
        "покажи",
        "открой",
        "разбери",
        "дай анализ",
        "анализ кейса",
        "анализ случая",
        "что было",
        "посмотри",
        "выведи",
    )
    return any(item in normalized for item in case_markers) and any(item in normalized for item in action_markers)


def _result_identifiers(result: dict) -> list[str]:
    metadata = result.get("metadata") or {}
    raw_values = [
        result.get("case_number"),
        metadata.get("case_number"),
        metadata.get("document_id"),
        metadata.get("chunk_id"),
        result.get("source_id"),
    ]
    values: list[str] = []
    for value in raw_values:
        if not value:
            continue
        text = str(value)
        values.append(text)
        values.extend(_strip_known_case_prefixes(text))

    normalized = []
    for value in values:
        item = normalize_case_number(value)
        if len(item) >= 2:
            normalized.append(item)
    return list(dict.fromkeys(normalized))


def _strip_known_case_prefixes(value: str) -> list[str]:
    compact = value.strip()
    lowered = compact.lower()
    prefixes = ("reference_case_", "auto_case_", "medical_case_", "case_")
    return [compact[len(prefix):] for prefix in prefixes if lowered.startswith(prefix)]


def _result_rank(result: dict, fallback: int) -> int:
    metadata = result.get("metadata") or {}
    value = result.get("rank") or metadata.get("rank") or fallback
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _tokens(value: str) -> list[str]:
    return [token for token in _normalize(value).split() if token]


def _normalize(value: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", (value or "").lower(), flags=re.UNICODE).split())


def _unique_results(results) -> list[dict]:
    seen = set()
    unique = []
    for result in results:
        key = result_case_record_id(result) or result_case_number(result) or result.get("source_id") or id(result)
        if key in seen:
            continue
        seen.add(key)
        unique.append(result)
    return unique
