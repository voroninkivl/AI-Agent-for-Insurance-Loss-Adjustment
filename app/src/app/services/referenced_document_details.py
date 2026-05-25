from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


DOCUMENT_SEARCH_RESULTS = "DOCUMENT_SEARCH_RESULTS"
REFERENCED_DOCUMENT_DETAILS = "REFERENCED_DOCUMENT_DETAILS"
REFERENCED_DOCUMENT_DETAILS_CLARIFICATION = "REFERENCED_DOCUMENT_DETAILS_CLARIFICATION"


@dataclass(frozen=True, slots=True)
class DocumentReferenceResolution:
    status: str
    result: dict | None = None
    candidates: list[dict] | None = None
    reason: str | None = None


def resolve_document_reference(message: str, search_results: list[dict]) -> DocumentReferenceResolution:
    results = [item for item in search_results if isinstance(item, dict)]
    if not results:
        return DocumentReferenceResolution(status="unresolved", reason="no_previous_document_results")

    normalized_message = _normalize_text(message)
    if not normalized_message:
        return DocumentReferenceResolution(status="unresolved", reason="empty_message")

    if _has_case_reference_without_document_reference(normalized_message):
        return DocumentReferenceResolution(status="unresolved", reason="case_reference_not_document_reference")

    position = _extract_position(normalized_message)
    if position is not None:
        if 1 <= position <= len(results):
            return DocumentReferenceResolution(
                status="resolved",
                result=results[position - 1],
                reason="resolved_by_rank",
            )
        return DocumentReferenceResolution(status="ambiguous", candidates=results, reason="rank_out_of_range")

    if _looks_like_deictic_document_reference(normalized_message):
        if len(results) == 1:
            return DocumentReferenceResolution(status="resolved", result=results[0], reason="single_document_reference")
        return DocumentReferenceResolution(status="ambiguous", candidates=results, reason="deictic_document_reference")

    matched_by_id = _match_by_identifier(normalized_message, results)
    if len(matched_by_id) == 1:
        return DocumentReferenceResolution(status="resolved", result=matched_by_id[0], reason="resolved_by_identifier")
    if len(matched_by_id) > 1:
        return DocumentReferenceResolution(status="ambiguous", candidates=matched_by_id, reason="identifier_ambiguous")

    if _looks_like_new_document_search_query(normalized_message):
        return DocumentReferenceResolution(status="unresolved", reason="new_document_search_query")

    if not _looks_like_document_detail_request(normalized_message):
        return DocumentReferenceResolution(status="unresolved", reason="not_a_document_reference")

    matched_by_title = _match_by_title_or_metadata(normalized_message, results)
    if len(matched_by_title) == 1:
        return DocumentReferenceResolution(status="resolved", result=matched_by_title[0], reason="resolved_by_title")
    if len(matched_by_title) > 1:
        return DocumentReferenceResolution(status="ambiguous", candidates=matched_by_title, reason="title_ambiguous")

    return DocumentReferenceResolution(status="ambiguous", candidates=results, reason="document_reference_not_resolved")


def build_document_reference_clarification(search_results: list[dict]) -> str:
    lines = ["Уточните, какой документ из последней выдачи открыть:"]
    for idx, result in enumerate(search_results[:5], start=1):
        metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
        document_id = metadata.get("document_id") or metadata.get("doc_id") or result.get("source_id")
        title = result.get("title") or metadata.get("document_title") or document_id
        lines.append(f"{idx}. {document_id} — {title}")
    return "\n".join(lines)


def build_document_details(
    *,
    search_result: dict,
    document_text: str | None,
    case_summary: str | None = None,
) -> dict[str, Any]:
    metadata = search_result.get("metadata") if isinstance(search_result.get("metadata"), dict) else {}
    title = str(search_result.get("title") or metadata.get("document_title") or metadata.get("document_id") or "Документ")
    document_id = str(metadata.get("document_id") or metadata.get("doc_id") or search_result.get("source_id") or "")
    snippet = str(search_result.get("snippet") or "").strip()
    body_text = _extract_body_text(document_text) or snippet
    key_provisions = _sentences(body_text, limit=3, max_length=320)
    decision_support = _to_list(metadata.get("decision_support"))
    keywords = _to_list(metadata.get("keywords"))
    relevance_reasons = _to_list(metadata.get("similarity_reasons"))
    if not relevance_reasons:
        relevance_reasons = _build_relevance_reasons(metadata, snippet, case_summary)

    source_url = metadata.get("source_url") or metadata.get("source_storage_url") or metadata.get("storage_url")
    source = _first_non_empty(metadata.get("source"), metadata.get("source_status"), _issuer_from_title(title))
    document_type = _first_non_empty(metadata.get("document_type"), metadata.get("doc_type"), _document_type_from_title(title))

    return {
        "document_id": document_id,
        "title": title,
        "document_type": document_type,
        "source": source,
        "source_url": source_url,
        "storage_url": metadata.get("storage_url"),
        "section": metadata.get("section"),
        "topic": metadata.get("topic") or metadata.get("article"),
        "purpose": _document_purpose(title, metadata),
        "relevance": relevance_reasons[:3],
        "key_provisions": key_provisions,
        "supported_checks": (decision_support or keywords)[:4],
        "to_verify": _build_to_verify(metadata),
        "citations": _build_document_citations(search_result, metadata, key_provisions),
    }


def build_document_details_message(details: dict[str, Any]) -> str:
    title = details.get("title") or "документ"
    document_id = details.get("document_id")
    if document_id:
        return f"Показываю структурированную информацию по документу {document_id}: {title}."
    return f"Показываю структурированную информацию по документу: {title}."


def _extract_position(normalized_message: str) -> int | None:
    digit_match = re.search(r"(?:^|\s|#)([1-5])(?:\s|$)", normalized_message)
    if digit_match and any(marker in normalized_message for marker in ("документ", "перв", "втор", "трет", "четвер", "пят", "открой", "покажи")):
        return int(digit_match.group(1))

    ordinal_markers = [
        (1, ("перв", "first")),
        (2, ("втор", "second")),
        (3, ("трет", "third")),
        (4, ("четвер", "fourth")),
        (5, ("пят", "fifth")),
    ]
    for index, markers in ordinal_markers:
        if any(marker in normalized_message for marker in markers):
            return index
    return None


def _match_by_identifier(normalized_message: str, results: list[dict]) -> list[dict]:
    matches = []
    compact_message = re.sub(r"[^0-9a-zа-яё]+", "", normalized_message)
    for result in results:
        metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
        identifiers = [
            result.get("source_id"),
            metadata.get("document_id"),
            metadata.get("doc_id"),
            metadata.get("chunk_id"),
        ]
        for identifier in identifiers:
            normalized_identifier = re.sub(r"[^0-9a-zа-яё]+", "", _normalize_text(str(identifier or "")))
            if normalized_identifier and normalized_identifier in compact_message:
                matches.append(result)
                break
    return matches


def _match_by_title_or_metadata(normalized_message: str, results: list[dict]) -> list[dict]:
    message_tokens = _significant_tokens(normalized_message)
    matches: list[dict] = []
    for result in results:
        metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
        haystack = " ".join(
            str(value or "")
            for value in (
                result.get("title"),
                metadata.get("document_title"),
                metadata.get("topic"),
                metadata.get("section"),
                metadata.get("insurance_type"),
                metadata.get("source"),
            )
        )
        title_tokens = _significant_tokens(_normalize_text(haystack))
        common = message_tokens & title_tokens
        if len(common) >= 2 or (len(common) == 1 and any(len(token) >= 7 for token in common)):
            matches.append(result)
    return matches


def _looks_like_document_detail_request(normalized_message: str) -> bool:
    markers = [
        "покажи",
        "открой",
        "подробнее",
        "подробно",
        "расскажи",
        "что в документ",
        "что важно",
        "информация по",
        "приведи",
        "дай",
        "документ",
        "норматив",
        "фз",
        "закон",
        "положение",
        "правила",
    ]
    return any(marker in normalized_message for marker in markers)


def _looks_like_new_document_search_query(normalized_message: str) -> bool:
    return any(
        marker in normalized_message
        for marker in (
            "поищи документ",
            "найди документ",
            "найти документ",
            "какие документы",
            "какие норматив",
            "нормативная база",
            "релевантные документы",
            "поиск документ",
        )
    )


def _has_case_reference_without_document_reference(normalized_message: str) -> bool:
    case_markers = ("кейс", "случай", "дело")
    document_markers = ("документ", "норматив", "закон", "фз", "положение", "правил")
    return any(item in normalized_message for item in case_markers) and not any(
        item in normalized_message for item in document_markers
    )


def _looks_like_deictic_document_reference(normalized_message: str) -> bool:
    return any(
        marker in normalized_message
        for marker in (
            "этот документ",
            "тот документ",
            "по этому документ",
            "по найденному документ",
            "открой его",
            "покажи его",
        )
    )


def _normalize_text(text: str) -> str:
    return " ".join(re.sub(r"[^0-9a-zA-Zа-яА-ЯёЁ№#-]+", " ", (text or "").lower()).split())


def _significant_tokens(normalized_text: str) -> set[str]:
    stopwords = {
        "документ",
        "документы",
        "покажи",
        "открой",
        "подробнее",
        "расскажи",
        "информация",
        "этому",
        "этот",
        "первый",
        "второй",
        "третий",
        "четвертый",
        "пятый",
        "про",
        "для",
        "что",
        "важно",
        "найденный",
    }
    tokens: set[str] = set()
    for token in normalized_text.split():
        if token in {"фз", "омс", "дмс"}:
            tokens.add(token)
            continue
        if len(token) < 3 or token in stopwords:
            continue
        tokens.add(token)
        if "фз" in token:
            tokens.add("фз")
        if "osago" in token:
            tokens.add("осаго")
        if "oms" in token:
            tokens.add("омс")
        if "dms" in token:
            tokens.add("дмс")
    return tokens


def _to_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [item.strip() for item in re.split(r"[;\n]+", value) if item.strip()]
    return []


def _sentences(text: str, *, limit: int, max_length: int) -> list[str]:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    result = []
    for part in parts:
        value = part.strip(" -")
        if not value:
            continue
        if len(value) > max_length:
            value = value[:max_length].rsplit(" ", 1)[0].rstrip(" ,;.") + "..."
        result.append(value)
        if len(result) >= limit:
            break
    return result


def _extract_body_text(document_text: str | None) -> str:
    if not document_text:
        return ""
    lines = [line.strip() for line in document_text.splitlines()]
    body_started = False
    body_lines: list[str] = []
    for line in lines:
        if not line:
            body_started = True
            continue
        if not body_started:
            continue
        if line.startswith("- "):
            continue
        if line.endswith(":"):
            continue
        body_lines.append(line)
    return " ".join(body_lines).strip()


def _document_type_from_title(title: str) -> str:
    normalized = _normalize_text(title)
    if "федеральный закон" in normalized or "фз" in normalized:
        return "нормативный акт"
    if "положение" in normalized:
        return "положение / регуляторный документ"
    if "правила" in normalized:
        return "правила страхования"
    if "кодекс" in normalized:
        return "кодекс"
    return "документ"


def _issuer_from_title(title: str) -> str:
    normalized = _normalize_text(title)
    if "банк россии" in normalized:
        return "Банк России"
    if "федеральный закон" in normalized or "фз" in normalized:
        return "федеральное законодательство"
    if "гк" in normalized or "гражданский кодекс" in normalized:
        return "Гражданский кодекс РФ"
    return "база нормативных документов"


def _document_purpose(title: str, metadata: dict) -> str:
    insurance_type = metadata.get("insurance_type")
    topic = metadata.get("topic") or metadata.get("section")
    parts = []
    if insurance_type:
        parts.append(f"используется для проверки вопросов по направлению {insurance_type}")
    if topic:
        parts.append(f"фокус фрагмента: {topic}")
    if parts:
        return "; ".join(parts) + "."
    return f"помогает сопоставить обстоятельства кейса с требованиями документа «{title}»."


def _build_relevance_reasons(metadata: dict, snippet: str, case_summary: str | None) -> list[str]:
    candidates = [
        metadata.get("topic"),
        metadata.get("section"),
        metadata.get("insurance_type"),
        snippet,
    ]
    if case_summary:
        candidates.append("найден по контексту текущего страхового случая")
    return _unique_short_items(candidates, limit=2)


def _build_to_verify(metadata: dict) -> list[str]:
    items = []
    topic = metadata.get("topic") or metadata.get("section")
    if topic:
        items.append(f"сопоставить факты кейса с блоком «{topic}»")
    source_url = metadata.get("source_url")
    if source_url:
        items.append("при необходимости сверить актуальную редакцию источника")
    if not items:
        items.append("проверить, какие факты кейса подтверждают применимость документа")
    return items


def _build_document_citations(search_result: dict, metadata: dict, key_provisions: list[str]) -> list[dict]:
    citation = {
        "source_id": metadata.get("chunk_id") or search_result.get("source_id"),
        "title": search_result.get("title") or metadata.get("document_title"),
        "snippet": key_provisions[0] if key_provisions else search_result.get("snippet"),
        "storage_url": metadata.get("storage_url"),
        "source_url": metadata.get("source_url"),
    }
    return [{key: value for key, value in citation.items() if value}]


def _unique_short_items(values: list[Any], *, limit: int) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = " ".join(str(value or "").split())
        if not text:
            continue
        if len(text) > 180:
            text = text[:180].rsplit(" ", 1)[0].rstrip(" ,;.") + "..."
        key = _normalize_text(text)
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
        if len(result) >= limit:
            break
    return result


def _first_non_empty(*values: Any) -> str | None:
    for value in values:
        if value not in (None, "", []):
            return str(value)
    return None
