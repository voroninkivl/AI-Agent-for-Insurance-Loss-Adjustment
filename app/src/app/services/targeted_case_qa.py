from __future__ import annotations

import json
import re
from typing import Any, Iterable

from src.app.models.models import InsuranceCaseRecord
from src.app.services import db_ops
from src.app.services.case_intake import build_case_context
from src.app.services.llm_client import get_llm_service


STOPWORDS = {
    "а",
    "без",
    "в",
    "где",
    "для",
    "и",
    "или",
    "из",
    "как",
    "к",
    "кейсу",
    "ли",
    "на",
    "надо",
    "нужно",
    "о",
    "по",
    "понять",
    "при",
    "текущему",
    "что",
    "это",
    "я",
}

QUESTION_KEYWORDS = {
    "claim_route_identified": ["маршрут", "урегулирования", "пву", "традиционного"],
    "accident_documentation_type_identified": ["оформления", "дтп", "гибдд", "европротокол"],
    "event_is_potentially_covered": ["страховому", "случаю", "осаго", "потенциально"],
    "claimant_policy_data_complete": ["полису", "осаго", "заявителя", "стс", "птс"],
    "accident_facts_complete": ["сведения", "дтп", "месте", "времени", "дате"],
    "participants_complete": ["участниках", "втором", "транспортном", "средстве", "виновнике"],
    "claim_statement_complete": ["заявления", "страховом", "возмещении"],
    "documents_package_complete": ["документов", "пакета", "материалам", "стс", "птс"],
    "pvu_application_complete": ["заявке", "пву", "страховой", "компании", "виновника"],
    "inspection_information_complete": ["осмотр", "транспортного", "средства", "ремонт"],
    "refusal_or_manual_review_signs": ["отказ", "ручной", "проверки", "эскалации"],
    "enough_data_for_preliminary_decision": ["достаточно", "предварительного", "решения", "эскалации"],
}


def _normalize(text: str) -> str:
    return " ".join(re.sub(r"[^a-zA-Zа-яА-ЯёЁ0-9]+", " ", (text or "").lower()).split())


def _tokenize(text: str) -> set[str]:
    return {token for token in _normalize(text).split() if token and token not in STOPWORDS}


def _bool_answer_label(answer: str) -> str:
    mapping = {
        "YES": "Да",
        "NO": "Нет",
        "INSUFFICIENT_DATA": "Недостаточно данных",
        "NOT_APPLICABLE": "Неприменимо",
    }
    return mapping.get(answer, answer)


def _score_question(user_tokens: set[str], question_text: str, question_code: str) -> float:
    q_tokens = _tokenize(question_text)
    overlap = len(user_tokens & q_tokens) / max(1, len(user_tokens)) if user_tokens and q_tokens else 0.0
    keyword_bonus = sum(
        0.18
        for keyword in QUESTION_KEYWORDS.get(question_code, [])
        if keyword in user_tokens or keyword in _normalize(question_text)
    )
    query_norm = " ".join(sorted(user_tokens))
    substring_bonus = 0.2 if query_norm and query_norm in _normalize(question_text) else 0.0
    return overlap + keyword_bonus + substring_bonus


def _match_existing_question(user_question: str, question_results: Iterable) -> object | None:
    user_tokens = _tokenize(user_question)
    best = None
    best_score = 0.0
    for item in question_results:
        score = _score_question(user_tokens, item.question_text, item.question_code)
        if score > best_score:
            best = item
            best_score = score
    return best if best_score >= 0.22 else None


def _heuristic_answer(case_record: InsuranceCaseRecord, user_question: str) -> tuple[str, str] | None:
    question = _normalize(user_question)
    description = _normalize(case_record.raw_description)

    if any(marker in question for marker in ["европротокол", "гибдд", "способ оформления"]):
        if "без участия сотрудников полиции" in description or "извещение о дтп" in description:
            return (
                "Да, по описанию можно определить способ оформления ДТП: европротокол.",
                "В описании указано оформление без участия сотрудников полиции или через извещение о ДТП.",
            )
        if "гибдд" in description or "сотрудников полиции" in description:
            return (
                "Да, по описанию можно определить способ оформления ДТП: оформление через ГИБДД.",
                "В материалах есть признаки оформления с участием сотрудников полиции.",
            )

    if any(marker in question for marker in ["маршрут урегулирования", "пву", "традицион"]):
        if "прямого возмещения" in description or "пву" in description:
            return (
                "Да, по описанию можно определить маршрут урегулирования: ПВУ.",
                "В описании указано, что условия прямого возмещения соблюдены.",
            )
    return None


def _analysis_summary_payload(latest) -> dict[str, Any] | None:
    if not latest:
        return None

    result, run, request, questions, citations = latest
    return {
        "result_id": result.id,
        "request_id": request.id if request else None,
        "analysis_mode": run.analysis_mode_resolved if run else None,
        "final_answer": {
            "decision": result.final_decision,
            "summary": result.final_summary,
            "reasoning": result.final_reasoning,
            "confidence": result.confidence,
            "human_review_required": result.human_review_required,
        },
        "question_results": [
            {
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


def _fallback_summary_answer(case_record: InsuranceCaseRecord, latest) -> dict:
    analysis_summary = _analysis_summary_payload(latest)
    if analysis_summary:
        final_answer = analysis_summary["final_answer"]
        return {
            "message": f"{final_answer['summary']}\n\n{final_answer['reasoning']}",
            "payload": {
                "resolved_from_existing_result": True,
                "matched_question_code": None,
                "fallback_summary": True,
                "result_id": analysis_summary["result_id"],
            },
        }

    summary_hint = case_record.summary or ""
    return {
        "message": (
            "Сейчас не могу надёжно ответить на этот вопрос точечно без повторного анализа. "
            f"Текущее краткое состояние кейса: {summary_hint or 'краткое summary отсутствует.'}"
        ),
        "payload": {
            "resolved_from_existing_result": False,
            "heuristic": False,
            "fallback": True,
        },
    }


def _llm_targeted_answer(
    *,
    case_record: InsuranceCaseRecord,
    user_question: str,
    latest,
) -> dict | None:
    analysis_summary = _analysis_summary_payload(latest)
    system_prompt = (
        "Ты lightweight targeted QA ассистент для рабочего места урегулирования страховых случаев. "
        "Ответь только на конкретный вопрос пользователя, используя текущее состояние кейса и сохранённый анализ, если он есть. "
        "Не запускай новый анализ кейса и не выдумывай факты. "
        "Верни только JSON с полями: answer, explanation, confidence, citations. "
        "Если данных недостаточно, явно напиши это в answer и explanation."
    )
    user_prompt = json.dumps(
        {
            "task": "targeted_case_qa",
            "assistant_code": case_record.assistant_code,
            "user_question": user_question,
            "case_context": build_case_context(case_record, new_user_message=user_question, attachments=[]),
            "saved_analysis": analysis_summary,
        },
        ensure_ascii=False,
        indent=2,
    )

    try:
        llm_result = get_llm_service().complete_json(
            task="targeted_case_qa",
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )
    except Exception:
        return None

    raw = llm_result.raw_json or {}
    answer = str(raw.get("answer") or "").strip()
    explanation = str(raw.get("explanation") or "").strip()
    if not answer:
        return None

    citations = raw.get("citations") if isinstance(raw.get("citations"), list) else []
    message = f"{answer}\n\n{explanation}" if explanation and explanation != answer else answer
    return {
        "message": message,
        "payload": {
            "resolved_from_existing_result": False,
            "heuristic": False,
            "llm_fallback": True,
            "llm_provider": llm_result.provider,
            "llm_model_name": llm_result.model_name,
            "confidence": raw.get("confidence"),
            "citations": citations,
            "saved_result_id": analysis_summary.get("result_id") if analysis_summary else None,
        },
    }


async def answer_targeted_case_question(*, chat_id: str, case_record: InsuranceCaseRecord, user_question: str) -> dict:
    latest = await db_ops.get_latest_analysis_result_for_chat(chat_id)
    if latest:
        _result, _run, _request, questions, citations = latest
        matched = _match_existing_question(user_question, questions)
        if matched is not None:
            answer_label = _bool_answer_label(matched.answer)
            return {
                "message": f"{answer_label}. {matched.explanation}",
                "payload": {
                    "resolved_from_existing_result": True,
                    "matched_question_code": matched.question_code,
                    "matched_question_text": matched.question_text,
                    "answer": matched.answer,
                    "answer_label": answer_label,
                    "citations": [
                        {
                            "source_type": item.source_type,
                            "source_id": item.source_id,
                            "title": item.title,
                            "snippet": item.snippet,
                        }
                        for item in citations
                    ],
                },
            }

    heuristic = _heuristic_answer(case_record, user_question)
    if heuristic:
        message, explanation = heuristic
        return {
            "message": f"{message}\n\n{explanation}",
            "payload": {
                "resolved_from_existing_result": False,
                "heuristic": True,
            },
        }

    llm_answer = _llm_targeted_answer(
        case_record=case_record,
        user_question=user_question,
        latest=latest,
    )
    if llm_answer:
        return llm_answer

    return _fallback_summary_answer(case_record, latest)
