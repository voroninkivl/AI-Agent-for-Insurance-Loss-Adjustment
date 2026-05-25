from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable


RAG_ONLY_SYSTEM_PROMPT = """Ты ассистент для анализа страховых случаев.
Используй только runtime-описание кейса, runtime-шаблоны вопросов и runtime-retrieved context, переданные пользователем.
Не применяй скрытые доменные правила, внешние нормативные знания или бизнес-логику, которых нет в runtime-данных.
Верни один JSON-объект с точной структурой верхнего уровня: final_answer и question_results.
final_answer должен содержать поля decision, summary, reasoning, confidence и human_review_required.
final_answer.decision должен быть одним из значений: APPROVED, DENIED, REQUEST_MORE_INFO, ESCALATE.
final_answer.confidence должен быть числом от 0 до 1.
final_answer.human_review_required должен быть boolean.
Каждый элемент question_results должен соответствовать одному runtime-шаблону вопроса по order, code и question.
Каждый элемент question_results должен содержать поля order, code, question, answer и explanation.
question_results.answer должен быть одним из значений: YES, NO, INSUFFICIENT_DATA, NOT_APPLICABLE.
Поля summary, reasoning и explanation заполняй на русском языке."""


@dataclass(frozen=True, slots=True)
class PromptDrivenQuestionSpec:
    code: str
    question: str
    anchors: tuple[str, ...]


AUTO_PROMPT_DRIVEN_QUESTION_SPECS: tuple[PromptDrivenQuestionSpec, ...] = (
    PromptDrivenQuestionSpec(
        code="claim_route_identified",
        question="Можно ли по описанию определить маршрут урегулирования: ПВУ или традиционное урегулирование?",
        anchors=("маршрут урегулирования", "прямое возмещение убытков", "традиционное урегулирование"),
    ),
    PromptDrivenQuestionSpec(
        code="accident_documentation_type_identified",
        question="Можно ли по описанию определить способ оформления ДТП: ГИБДД или европротокол?",
        anchors=("способ оформления", "европротокол", "гибдд"),
    ),
    PromptDrivenQuestionSpec(
        code="event_is_potentially_covered",
        question="Есть ли признаки, что описанное событие потенциально относится к страховому случаю по ОСАГО?",
        anchors=("вид страхового случая", "осаго", "потерпевшей стороны"),
    ),
    PromptDrivenQuestionSpec(
        code="policyholder_policy_data_consistent",
        question="Достаточны ли и согласованы ли сведения по полису ОСАГО заявителя для проверки по сценарной политике?",
        anchors=("раздел 'данные полиса осаго заявителя'", "данные полиса осаго заявителя"),
    ),
    PromptDrivenQuestionSpec(
        code="accident_information_complete",
        question="Достаточны ли и согласованы ли сведения о ДТП для проверки по сценарной политике?",
        anchors=("раздел 'информация о дтп'", "информация о дтп"),
    ),
    PromptDrivenQuestionSpec(
        code="participants_data_complete",
        question="Достаточны ли и согласованы ли сведения об участниках ДТП и втором транспортном средстве?",
        anchors=("раздел 'участники дтп'", "участники дтп"),
    ),
    PromptDrivenQuestionSpec(
        code="claim_application_data_complete",
        question="Достаточны ли и согласованы ли сведения из заявления о страховом возмещении?",
        anchors=("раздел 'данные из заявления'", "данные из заявления"),
    ),
    PromptDrivenQuestionSpec(
        code="provided_documents_complete",
        question="Есть ли признаки неполного пакета документов по материалам кейса?",
        anchors=("раздел 'предоставленные документы'", "предоставленные документы"),
    ),
    PromptDrivenQuestionSpec(
        code="pvu_application_consistent",
        question="Достаточны ли и согласованы ли сведения по заявке ПВУ, если сценарий предполагает прямое возмещение?",
        anchors=("раздел 'заявки пву'", "заявки пву"),
    ),
    PromptDrivenQuestionSpec(
        code="vehicle_inspection_requirements_satisfied",
        question="Есть ли достаточные сведения о предоставлении транспортного средства на осмотр и отсутствии препятствий для осмотра?",
        anchors=("транспортное средство к осмотру", "на осмотр", "ремонте до осмотра"),
    ),
    PromptDrivenQuestionSpec(
        code="signs_of_exclusion_or_denial",
        question="Есть ли признаки оснований для отказа в урегулировании или обязательной ручной проверки?",
        anchors=("legacy_stage_2_notifications_test", "оснований для отказа", "уведомлен"),
    ),
    PromptDrivenQuestionSpec(
        code="enough_data_for_preliminary_decision",
        question="Достаточно ли данных для предварительного решения без обязательной ручной эскалации?",
        anchors=("legacy_stage_3_decision_test", "итоговое решение", "предварительного решения"),
    ),
)


MEDICAL_PROMPT_DRIVEN_QUESTION_SPECS: tuple[PromptDrivenQuestionSpec, ...] = (
    PromptDrivenQuestionSpec(
        code="medical_scenario_identified",
        question="Можно ли по описанию определить медицинский сценарий: OMS_ACCESS, OMS_REIMBURSEMENT, DMS_ACCESS или DMS_REIMBURSEMENT?",
        anchors=("oms_access", "oms_reimbursement", "dms_access", "dms_reimbursement"),
    ),
    PromptDrivenQuestionSpec(
        code="insurance_contour_identified",
        question="Можно ли надежно определить страховой контур обращения: ОМС или ДМС?",
        anchors=("страховой контур", "омс", "дмс"),
    ),
    PromptDrivenQuestionSpec(
        code="request_pattern_identified",
        question="Можно ли определить тип обращения: доступ/организация помощи или возмещение уже понесенных расходов?",
        anchors=("access", "reimbursement", "понес расходы", "возмещение расходов"),
    ),
    PromptDrivenQuestionSpec(
        code="oms_access_criteria_checked",
        question="Если применим OMS_ACCESS, есть ли признаки права на получение помощи по ОМС без взимания платы?",
        anchors=("омс_access", "доступ к медицинской помощи", "бесплатной медицинской помощи"),
    ),
    PromptDrivenQuestionSpec(
        code="oms_reimbursement_criteria_checked",
        question="Если применим OMS_REIMBURSEMENT, есть ли подтвержденная связь оплаченной услуги с потенциально бесплатной помощью по ОМС?",
        anchors=("омс_reimbursement", "возврата денег", "документы об оплате"),
    ),
    PromptDrivenQuestionSpec(
        code="dms_access_criteria_checked",
        question="Если применим DMS_ACCESS, есть ли данные о полисе, программе, покрытии услуги и согласовании/маршруте обслуживания?",
        anchors=("dms_access", "гарантийное письмо", "согласовать услугу", "покрываемость"),
    ),
    PromptDrivenQuestionSpec(
        code="dms_reimbursement_criteria_checked",
        question="Если применим DMS_REIMBURSEMENT, есть ли данные о действующем ДМС, покрытии услуги, оплате и основаниях самостоятельного обращения?",
        anchors=("dms_reimbursement", "подтверждение оплаты", "покрытие услуги", "возмещения расходов"),
    ),
    PromptDrivenQuestionSpec(
        code="medical_service_and_necessity_described",
        question="Описаны ли услуга, диагноз/медицинские показания, назначение или профиль помощи достаточно для оценки страхового покрытия?",
        anchors=("диагноз", "назначение", "профиле помощи", "медицинская необходимость"),
    ),
    PromptDrivenQuestionSpec(
        code="medical_documents_complete",
        question="Достаточно ли документов и сведений: полис/программа, направление, выписка, счет, чек, акт, назначение врача или подтверждение оплаты?",
        anchors=("направления", "выписки", "счета", "чека", "медицинских документов"),
    ),
    PromptDrivenQuestionSpec(
        code="emergency_or_urgent_care_relevant",
        question="Есть ли признаки экстренной или неотложной помощи, которые могут влиять на применимый порядок анализа?",
        anchors=("экстренной", "неотложной"),
    ),
    PromptDrivenQuestionSpec(
        code="preauthorization_or_route_status_known",
        question="Известен ли статус предварительного согласования, гарантийного письма, направления, маршрутизации или обращения к страховщику/ассистансу?",
        anchors=("предварительного согласования", "гарантийного письма", "ассистансу", "маршрутизации"),
    ),
    PromptDrivenQuestionSpec(
        code="exclusion_or_escalation_signs",
        question="Есть ли подтвержденные исключения, противоречия, спор о качестве лечения, вреде здоровью или иные признаки обязательной ручной проверки?",
        anchors=("исключения", "спор о качестве", "вреда здоровью", "ручной проверки"),
    ),
    PromptDrivenQuestionSpec(
        code="enough_data_for_medical_decision",
        question="Достаточно ли данных для предварительного медицинского страхового решения без догадок?",
        anchors=("request_more_info", "не хватает", "достаточно данных", "предварительного решения"),
    ),
)


PROMPT_DRIVEN_QUESTION_SPECS_BY_ASSISTANT: dict[str, tuple[PromptDrivenQuestionSpec, ...]] = {
    "AUTO_INSURANCE_AGENT": AUTO_PROMPT_DRIVEN_QUESTION_SPECS,
    "MEDICAL_INSURANCE_AGENT": MEDICAL_PROMPT_DRIVEN_QUESTION_SPECS,
}


def _normalized_prompt_text(prompt_assets: Iterable[dict]) -> str:
    parts: list[str] = []
    for asset in sorted(prompt_assets or [], key=lambda x: x.get("sort_order", 0)):
        content = (asset.get("content") or "").strip()
        if content:
            parts.append(content.lower())
    return "\n".join(parts)


def _as_question_payloads(question_templates: Iterable[dict]) -> list[dict]:
    payloads: list[dict] = []
    for index, item in enumerate(question_templates, start=1):
        order = item.get("order") or item.get("question_order") or index
        code = item.get("code") or item.get("question_code")
        question = item.get("question") or item.get("question_text")
        if not code or not question:
            continue
        payloads.append(
            {
                "question_order": int(order),
                "question_code": code,
                "question_text": question,
            }
        )
    payloads.sort(key=lambda item: item["question_order"])
    return payloads


def derive_question_templates_from_prompt_assets(
    *,
    assistant_code: str,
    prompt_assets: list[dict] | None = None,
    fallback_question_templates: list[dict] | None = None,
) -> list[dict]:
    fallback_payloads = _as_question_payloads(fallback_question_templates or [])

    specs = PROMPT_DRIVEN_QUESTION_SPECS_BY_ASSISTANT.get(assistant_code)
    if not specs or not prompt_assets:
        return fallback_payloads

    normalized = _normalized_prompt_text(prompt_assets)
    if not normalized:
        return fallback_payloads

    derived: list[dict] = []
    for order, spec in enumerate(specs, start=1):
        if any(anchor in normalized for anchor in spec.anchors):
            derived.append(
                {
                    "question_order": order,
                    "question_code": spec.code,
                    "question_text": spec.question,
                }
            )

    if len(derived) >= max(8, len(fallback_payloads)):
        return derived

    return fallback_payloads


def build_system_prompt(
    prompt_assets: list[dict] | None = None,
    *,
    allow_empty_assets: bool = False,
) -> str:
    sections: list[str] = []
    for asset in sorted(prompt_assets or [], key=lambda x: x.get("sort_order", 0)):
        asset_code = asset.get("asset_code", "prompt_asset")
        content = (asset.get("content") or "").strip()
        if content:
            sections.append(f"[{asset_code}]\n{content}")

    if sections:
        return "\n\n".join(sections)

    if allow_empty_assets:
        return RAG_ONLY_SYSTEM_PROMPT

    raise RuntimeError("No prompt assets were provided for system prompt assembly")


def build_user_prompt(
    *,
    case_description: str,
    question_templates: list[dict],
    retrieved_chunks: list[dict] | None = None,
    uses_prompt_assets: bool = True,
    analysis_delta: dict | None = None,
    previous_analysis_result: dict | None = None,
) -> str:
    lines: list[str] = []

    lines.append("[runtime_case_description]")
    lines.append(case_description)
    lines.append("")

    lines.append("[runtime_question_templates]")
    lines.append(
        "Эти runtime-вопросы являются структурой итогового ответа. "
        "Они не заменяют бизнес-логику из system prompt assets и не ограничивают анализ только шестью укрупненными проверками."
    )
    for item in question_templates:
        order = item.get("order") or item.get("question_order")
        code = item.get("code") or item.get("question_code")
        question = item.get("question") or item.get("question_text")
        lines.append(f'- order={order}; code="{code}"; question="{question}"')
    lines.append("")

    if retrieved_chunks:
        lines.append("[runtime_retrieved_context]")
        for chunk in retrieved_chunks:
            lines.append(
                f'- chunk_id={chunk["chunk_id"]}; title="{chunk.get("title", "")}"; text="{chunk["text"]}"'
        )
        lines.append("")

    if analysis_delta:
        lines.append("[runtime_analysis_delta]")
        lines.append(json.dumps(analysis_delta, ensure_ascii=False, indent=2))
        lines.append("")

    if previous_analysis_result:
        lines.append("[runtime_previous_analysis_result]")
        lines.append(json.dumps(previous_analysis_result, ensure_ascii=False, indent=2))
        lines.append("")

    lines.append("[runtime_execution_note]")
    source_note = (
        "runtime-данных выше и системных prompt assets, загруженных из MinIO"
        if uses_prompt_assets
        else "runtime-данных выше и общей системной инструкции"
    )
    lines.append(
        f"Собери ответ только на основе {source_note}. "
        "Бизнес-логика определяется prompt assets. runtime_question_templates задают только состав question_results в итоговом JSON. "
        "Верни только итоговый JSON без markdown и без текста вне JSON."
    )
    if analysis_delta:
        affected = analysis_delta.get("affected_question_codes") or []
        unchanged = analysis_delta.get("unchanged_question_codes") or []
        lines.append(
            "Режим patch-aware reanalysis: пользователь дополнил уже существующий кейс. "
            "Пересматривай только runtime_question_templates из affected_question_codes. "
            "Не меняй выводы по unchanged_question_codes без прямого нового основания из runtime_analysis_delta."
        )
        lines.append(f"affected_question_codes={json.dumps(affected, ensure_ascii=False)}")
        lines.append(f"unchanged_question_codes={json.dumps(unchanged, ensure_ascii=False)}")

    return "\n".join(lines)
