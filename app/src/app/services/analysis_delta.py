from __future__ import annotations

import re
from typing import Any

from src.app.models.models import InsuranceCaseRecord
from src.app.services.case_intake import normalize_case_text


PATCH_AWARE_REANALYSIS = "PATCH_AWARE_REANALYSIS"


AUTO_QUESTION_FIELD_DEPENDENCIES: dict[str, set[str]] = {
    "claim_route_identified": {"auto_claim", "auto_claim.pvu_status", "raw_description"},
    "accident_documentation_type_identified": {"documents", "auto_claim.documents_status", "raw_description"},
    "event_is_potentially_covered": {"incident_date", "vehicle", "participants", "policy", "raw_description"},
    "policyholder_policy_data_consistent": {
        "client",
        "policy",
        "policy.policy_number",
        "auto_claim.applicant_insurer",
    },
    "accident_information_complete": {"incident_date", "incident_description", "raw_description"},
    "participants_data_complete": {
        "participants",
        "vehicle",
        "vehicle.plate",
        "auto_claim.liable_insurer",
        "policy",
    },
    "claim_application_data_complete": {"client", "auto_claim", "documents", "auto_claim.documents_status"},
    "provided_documents_complete": {"documents", "auto_claim.documents_status", "raw_description"},
    "pvu_application_consistent": {
        "auto_claim.pvu_status",
        "auto_claim.applicant_insurer",
        "auto_claim.liable_insurer",
        "policy",
    },
    "vehicle_inspection_requirements_satisfied": {
        "auto_claim.inspection_status",
        "auto_claim.repair_before_inspection",
        "vehicle",
    },
    "signs_of_exclusion_or_denial": {
        "conflicts",
        "auto_claim.repair_before_inspection",
        "auto_claim.vehicle_use_purpose",
        "raw_description",
    },
    "enough_data_for_preliminary_decision": {"*"},
}


MEDICAL_QUESTION_FIELD_DEPENDENCIES: dict[str, set[str]] = {
    "medical_scenario_identified": {"medical", "policy", "raw_description"},
    "insurance_contour_identified": {"policy", "medical", "raw_description"},
    "request_pattern_identified": {"medical", "documents", "raw_description"},
    "oms_access_criteria_checked": {"medical", "documents", "raw_description"},
    "oms_reimbursement_criteria_checked": {"medical", "documents", "raw_description"},
    "dms_access_criteria_checked": {"policy", "medical", "documents", "raw_description"},
    "dms_reimbursement_criteria_checked": {"policy", "medical", "documents", "raw_description"},
    "medical_service_and_necessity_described": {"medical.service", "medical.diagnosis_or_reason", "medical"},
    "medical_documents_complete": {"documents", "medical", "policy"},
    "emergency_or_urgent_care_relevant": {"medical", "raw_description"},
    "preauthorization_or_route_status_known": {"medical", "policy", "documents", "raw_description"},
    "exclusion_or_escalation_signs": {"conflicts", "medical", "raw_description"},
    "enough_data_for_medical_decision": {"*"},
}


QUESTION_FIELD_DEPENDENCIES_BY_ASSISTANT = {
    "AUTO_INSURANCE_AGENT": AUTO_QUESTION_FIELD_DEPENDENCIES,
    "MEDICAL_INSURANCE_AGENT": MEDICAL_QUESTION_FIELD_DEPENDENCIES,
}


def build_analysis_delta(
    *,
    assistant_code: str,
    existing_case: InsuranceCaseRecord,
    incoming_patch: dict[str, Any],
    user_message: str,
) -> dict[str, Any]:
    changed_fields = changed_case_fields(
        existing_case=existing_case,
        incoming_patch=incoming_patch,
        user_message=user_message,
    )
    return {
        "mode": PATCH_AWARE_REANALYSIS,
        "assistant_code": assistant_code,
        "changed_fields": changed_fields,
        "incoming_patch": incoming_patch or {},
        "user_message": user_message,
    }


def changed_case_fields(
    *,
    existing_case: InsuranceCaseRecord,
    incoming_patch: dict[str, Any],
    user_message: str,
) -> list[str]:
    current_values = _current_values(existing_case)
    changed: list[str] = []

    for field, incoming_value in _flatten_patch_values(incoming_patch).items():
        if incoming_value in (None, "", []):
            continue
        current_value = current_values.get(field)
        if current_value in (None, "", []) or _normalize_value(current_value) != _normalize_value(incoming_value):
            changed.append(field)

    if not changed:
        changed.extend(_infer_fields_from_message(user_message))

    if not changed and normalize_case_text(user_message):
        changed.append("raw_description")

    return _dedupe(changed)


def affected_question_codes(
    *,
    assistant_code: str,
    changed_fields: list[str],
    question_payloads: list[dict],
    previous_analysis_result: dict | None = None,
) -> list[str]:
    all_codes = [item["question_code"] for item in question_payloads]
    if not changed_fields:
        return all_codes

    dependencies = QUESTION_FIELD_DEPENDENCIES_BY_ASSISTANT.get(assistant_code, {})
    affected: list[str] = []
    for code in all_codes:
        field_patterns = dependencies.get(code)
        if not field_patterns:
            affected.append(code)
            continue
        if "*" in field_patterns or _fields_overlap(changed_fields, field_patterns):
            affected.append(code)

    previous_codes = {
        item.get("code")
        for item in (previous_analysis_result or {}).get("question_results", [])
        if isinstance(item, dict)
    }
    affected.extend(code for code in all_codes if code not in previous_codes)
    return _dedupe([code for code in affected if code in all_codes])


def build_delta_metadata(
    *,
    assistant_code: str,
    analysis_delta: dict[str, Any] | None,
    question_payloads: list[dict],
    previous_analysis_result: dict | None,
) -> dict[str, Any] | None:
    if not analysis_delta or analysis_delta.get("mode") != PATCH_AWARE_REANALYSIS:
        return None

    affected = affected_question_codes(
        assistant_code=assistant_code,
        changed_fields=list(analysis_delta.get("changed_fields") or []),
        question_payloads=question_payloads,
        previous_analysis_result=previous_analysis_result,
    )
    all_codes = [item["question_code"] for item in question_payloads]
    return {
        **analysis_delta,
        "affected_question_codes": affected,
        "unchanged_question_codes": [code for code in all_codes if code not in set(affected)],
        "previous_result_id": (previous_analysis_result or {}).get("result_id"),
    }


def _current_values(case_record: InsuranceCaseRecord) -> dict[str, Any]:
    client_data = case_record.client_data_json or {}
    values: dict[str, Any] = {}
    if case_record.incident_date:
        values["incident_date"] = case_record.incident_date
    for key in (
        "last_name",
        "first_name",
        "middle_name",
        "birth_date",
        "phone",
        "email",
        "full_name",
        "policy_number",
        "vehicle_plate",
        "vin",
        "vehicle",
        "service_date",
        "medical_provider",
        "diagnosis_or_reason",
        "medical_service",
        "applicant_insurer",
        "liable_insurer",
        "pvu_status",
        "vehicle_inspection_status",
        "repair_before_inspection",
        "vehicle_use_purpose",
        "documents_status",
    ):
        if client_data.get(key) not in (None, "", []):
            values[_client_data_key_to_patch_field(key)] = client_data[key]
    return values


def _client_data_key_to_patch_field(key: str) -> str:
    mapping = {
        "policy_number": "policy.policy_number",
        "vehicle_plate": "vehicle.plate",
        "vin": "vehicle.vin",
        "vehicle": "vehicle.vehicle",
        "service_date": "medical.service_date",
        "medical_provider": "medical.provider",
        "diagnosis_or_reason": "medical.diagnosis_or_reason",
        "medical_service": "medical.service",
        "applicant_insurer": "auto_claim.applicant_insurer",
        "liable_insurer": "auto_claim.liable_insurer",
        "pvu_status": "auto_claim.pvu_status",
        "vehicle_inspection_status": "auto_claim.inspection_status",
        "repair_before_inspection": "auto_claim.repair_before_inspection",
        "vehicle_use_purpose": "auto_claim.vehicle_use_purpose",
        "documents_status": "auto_claim.documents_status",
    }
    return mapping.get(key, f"client.{key}")


def _flatten_patch_values(value: Any, prefix: str = "") -> dict[str, Any]:
    if not isinstance(value, dict):
        return {prefix: value} if prefix else {}
    flattened: dict[str, Any] = {}
    for key, item in value.items():
        item_key = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(item, dict):
            flattened.update(_flatten_patch_values(item, item_key))
        elif item not in (None, "", []):
            flattened[item_key] = item
    return flattened


def _infer_fields_from_message(message: str) -> list[str]:
    normalized = normalize_case_text(message)
    fields: list[str] = []
    markers = [
        (r"\b(?:ск|страховщик|страховая компания)\b.*\b(?:заявител|потерпевш|своя)\b", "auto_claim.applicant_insurer"),
        (r"\b(?:ск|страховщик|страховая компания)\b.*\b(?:виновник|второго участник)\b", "auto_claim.liable_insurer"),
        (r"\bпву\b|прямое возмещение|статус заявки", "auto_claim.pvu_status"),
        (r"осмотр|предостав.*тс|предостав.*автомоб", "auto_claim.inspection_status"),
        (r"ремонт|отремонт|восстанов", "auto_claim.repair_before_inspection"),
        (r"цель использования|такси|коммерческ|личн", "auto_claim.vehicle_use_purpose"),
        (r"документ|заявление|паспорт|стс|птс|извещение|фотограф|реквизит", "documents"),
        (r"полис", "policy.policy_number"),
        (r"гос номер|госномер|vin|автомоб|тс", "vehicle"),
        (r"дтп|происшествие|место|дата", "incident_description"),
        (r"омс|дмс|врач|диагноз|клиник|лечение|услуг", "medical"),
    ]
    for pattern, field in markers:
        if re.search(pattern, normalized):
            fields.append(field)
    return _dedupe(fields)


def _fields_overlap(changed_fields: list[str], field_patterns: set[str]) -> bool:
    for changed in changed_fields:
        for pattern in field_patterns:
            if (
                changed == pattern
                or changed.startswith(f"{pattern}.")
                or pattern.startswith(f"{changed}.")
                or changed.split(".", 1)[0] == pattern
            ):
                return True
    return False


def _normalize_value(value: Any) -> str:
    return normalize_case_text(str(value))


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(item for item in values if item))
