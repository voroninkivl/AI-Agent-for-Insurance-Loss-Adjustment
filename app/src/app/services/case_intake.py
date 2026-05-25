from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from src.app.models.models import InsuranceCaseRecord

BOUNDARY_SAME_CASE = "same_case"
BOUNDARY_NEW_CASE = "new_case"
BOUNDARY_AMBIGUOUS = "ambiguous"
DUPLICATE_CASE_INPUT = "DUPLICATE_CASE_INPUT"
REANALYZE_REQUEST = "REANALYZE_REQUEST"

STRONG_ANCHOR_FIELDS = {
    "incident_date",
    "service_date",
    "full_name",
    "phone",
    "email",
    "vehicle_plate",
    "vin",
    "medical_provider",
}


@dataclass(frozen=True, slots=True)
class CaseBoundaryDecision:
    decision: str
    reason: str
    conflicts: list[dict[str, str]]
    extracted_patch: dict[str, Any]

    @property
    def is_blocking(self) -> bool:
        return self.decision in {BOUNDARY_NEW_CASE, BOUNDARY_AMBIGUOUS}


def evaluate_case_boundary(
    *,
    existing_case: InsuranceCaseRecord | None,
    new_message: str,
    insurance_type: str,
) -> CaseBoundaryDecision:
    patch = extract_case_patch(new_message, insurance_type=insurance_type)
    if existing_case is None:
        return CaseBoundaryDecision(
            decision=BOUNDARY_SAME_CASE,
            reason="new_chat",
            conflicts=[],
            extracted_patch=patch,
        )

    if _explicitly_starts_new_case(new_message):
        return CaseBoundaryDecision(
            decision=BOUNDARY_NEW_CASE,
            reason="message_explicitly_mentions_new_case",
            conflicts=[],
            extracted_patch=patch,
        )

    current_anchors = _case_anchors(existing_case)
    new_anchors = patch_to_anchors(patch)
    conflicts = _anchor_conflicts(current_anchors, new_anchors)
    strong_conflicts = [item for item in conflicts if item["field"] in STRONG_ANCHOR_FIELDS]

    if len(strong_conflicts) >= 2:
        return CaseBoundaryDecision(
            decision=BOUNDARY_NEW_CASE,
            reason="multiple_identity_conflicts",
            conflicts=strong_conflicts,
            extracted_patch=patch,
        )

    if strong_conflicts:
        return CaseBoundaryDecision(
            decision=BOUNDARY_AMBIGUOUS,
            reason="single_identity_conflict",
            conflicts=strong_conflicts,
            extracted_patch=patch,
        )

    if not _looks_like_complete_case_fragment(new_message):
        return CaseBoundaryDecision(
            decision=BOUNDARY_SAME_CASE,
            reason="message_looks_like_follow_up",
            conflicts=[],
            extracted_patch=patch,
        )

    overlapping = set(current_anchors) & set(new_anchors)
    if not overlapping and len(new_anchors) >= 3 and _looks_like_complete_case_fragment(new_message):
        return CaseBoundaryDecision(
            decision=BOUNDARY_AMBIGUOUS,
            reason="new_message_has_independent_case_anchors",
            conflicts=[],
            extracted_patch=patch,
        )

    return CaseBoundaryDecision(
        decision=BOUNDARY_SAME_CASE,
        reason="no_case_boundary_conflicts",
        conflicts=[],
        extracted_patch=patch,
    )


def extract_case_patch(text: str, *, insurance_type: str) -> dict[str, Any]:
    client = _extract_client(text)
    policy = _extract_policy(text)
    patch: dict[str, Any] = {
        "client": client,
        "policy": policy,
    }

    incident_date = _extract_incident_date(text)
    if incident_date:
        patch["incident_date"] = incident_date

    if insurance_type == "medical":
        medical = _extract_medical(text)
        if medical:
            patch["medical"] = medical
        if medical.get("service_date") and not incident_date:
            patch["incident_date"] = medical["service_date"]
    else:
        vehicle = _extract_vehicle(text)
        if vehicle:
            patch["vehicle"] = vehicle
        auto_claim = _extract_auto_claim(text)
        if auto_claim:
            patch["auto_claim"] = auto_claim

    return _prune_empty(patch)


def merge_patch_into_client_data(client_data: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    merged = dict(client_data or {})

    client = patch.get("client") or {}
    for key in ("last_name", "first_name", "middle_name", "birth_date", "phone", "email"):
        if client.get(key):
            _merge_client_value(merged, key, client[key], f"client.{key}")
    if client.get("full_name"):
        _merge_client_value(merged, "full_name", client["full_name"], "client.full_name")

    policy = patch.get("policy") or {}
    if policy.get("policy_number"):
        _merge_client_value(merged, "policy_number", policy["policy_number"], "policy.policy_number")

    vehicle = patch.get("vehicle") or {}
    for source_key, target_key in (
        ("plate", "vehicle_plate"),
        ("vin", "vin"),
        ("vehicle", "vehicle"),
    ):
        if vehicle.get(source_key):
            _merge_client_value(merged, target_key, vehicle[source_key], f"vehicle.{source_key}")

    medical = patch.get("medical") or {}
    for source_key, target_key in (
        ("service_date", "service_date"),
        ("provider", "medical_provider"),
        ("diagnosis_or_reason", "diagnosis_or_reason"),
        ("service", "medical_service"),
    ):
        if medical.get(source_key):
            _merge_client_value(merged, target_key, medical[source_key], f"medical.{source_key}")

    auto_claim = patch.get("auto_claim") or {}
    for source_key, target_key in (
        ("applicant_insurer", "applicant_insurer"),
        ("liable_insurer", "liable_insurer"),
        ("pvu_status", "pvu_status"),
        ("inspection_status", "vehicle_inspection_status"),
        ("repair_before_inspection", "repair_before_inspection"),
        ("vehicle_use_purpose", "vehicle_use_purpose"),
        ("documents_status", "documents_status"),
    ):
        if auto_claim.get(source_key):
            _merge_client_value(merged, target_key, auto_claim[source_key], f"auto_claim.{source_key}")

    return {key: value for key, value in merged.items() if value not in (None, "", [])}


def normalize_case_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "").lower().replace("ё", "е")
    normalized = re.sub(r"[\u200b-\u200f\ufeff]", "", normalized)
    normalized = re.sub(r"[«»“”„\"'`´]", "", normalized)
    normalized = re.sub(r"[‐‑‒–—―]", "-", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    normalized = re.sub(r"[^\w\s@.+/-]+", " ", normalized, flags=re.UNICODE)
    return " ".join(normalized.split())


def build_case_input_fingerprint(text: str) -> str:
    normalized = normalize_case_text(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest() if normalized else ""


def accepted_case_fingerprints(case_record: InsuranceCaseRecord) -> list[str]:
    values = list(getattr(case_record, "accepted_case_fingerprints_json", None) or [])
    last_hash = getattr(case_record, "last_accepted_case_hash", None)
    if last_hash:
        values.append(last_hash)
    return list(dict.fromkeys(str(item) for item in values if item))


def append_case_input_fingerprint(
    case_record: InsuranceCaseRecord | None,
    message: str,
) -> tuple[str | None, list[str]]:
    fingerprint = build_case_input_fingerprint(message)
    values = accepted_case_fingerprints(case_record) if case_record is not None else []
    if fingerprint and fingerprint not in values:
        values.append(fingerprint)
    return fingerprint or None, values


def is_duplicate_case_input(case_record: InsuranceCaseRecord, message: str) -> bool:
    normalized = normalize_case_text(message)
    if not normalized:
        return False

    fingerprint = build_case_input_fingerprint(message)
    if fingerprint and fingerprint in accepted_case_fingerprints(case_record):
        return True

    current_description = normalize_case_text(case_record.raw_description or "")
    if not current_description:
        return False
    if normalized == current_description:
        return True

    return len(normalized) >= 80 and normalized in current_description


def case_patch_has_new_facts(
    *,
    existing_case: InsuranceCaseRecord,
    patch: dict[str, Any],
    message: str,
) -> bool:
    if _patch_has_new_values(existing_case, patch):
        return True

    normalized = normalize_case_text(message)
    if not normalized:
        return False

    current_description = normalize_case_text(existing_case.raw_description or "")
    if normalized == current_description or normalized in current_description:
        return False

    return len(normalized) >= 20


def _merge_client_value(merged: dict[str, Any], target_key: str, incoming_value: Any, source: str) -> None:
    if incoming_value in (None, "", []):
        return

    current_value = merged.get(target_key)
    if current_value in (None, "", []):
        merged[target_key] = incoming_value
        return

    if _normalize_anchor(current_value) == _normalize_anchor(incoming_value):
        return

    conflicts = list(merged.get("conflicts") or [])
    conflict = {
        "field": target_key,
        "current": current_value,
        "incoming": incoming_value,
        "source": source,
    }
    if conflict not in conflicts:
        conflicts.append(conflict)
    merged["conflicts"] = conflicts


def safe_merge_llm_patch(
    *,
    existing_case: InsuranceCaseRecord,
    llm_case_intake: dict[str, Any],
) -> dict[str, Any]:
    boundary = (llm_case_intake.get("case_boundary") or llm_case_intake.get("boundary") or BOUNDARY_SAME_CASE).lower()
    if boundary not in {BOUNDARY_SAME_CASE, "same"}:
        return {}

    raw_patch = llm_case_intake.get("case_patch") or llm_case_intake.get("patch") or {}
    if not isinstance(raw_patch, dict):
        return {}

    patch = normalize_llm_patch(raw_patch)
    current_anchors = _case_anchors(existing_case)
    patch_anchors = patch_to_anchors(patch)
    conflicts = _anchor_conflicts(current_anchors, patch_anchors)
    if any(item["field"] in STRONG_ANCHOR_FIELDS for item in conflicts):
        client_data = dict(existing_case.client_data_json or {})
        client_data.setdefault("conflicts", [])
        client_data["conflicts"] = [
            *client_data.get("conflicts", []),
            {
                "source": "llm_case_intake",
                "conflicts": conflicts,
            },
        ]
        return {"client_data": client_data}

    client_data = merge_patch_into_client_data(existing_case.client_data_json or {}, patch)
    updates: dict[str, Any] = {}
    if client_data != (existing_case.client_data_json or {}):
        updates["client_data"] = client_data

    incident_date = patch.get("incident_date") or (patch.get("medical") or {}).get("service_date")
    if incident_date and not existing_case.incident_date:
        updates["incident_date"] = incident_date

    return updates


def normalize_llm_patch(raw_patch: dict[str, Any]) -> dict[str, Any]:
    patch = dict(raw_patch)
    client = dict(patch.get("client") or {})
    vehicle = dict(patch.get("vehicle") or {})
    policy = dict(patch.get("policy") or {})
    medical = dict(patch.get("medical") or {})

    for source_key, target in (
        ("full_name", client),
        ("fio", client),
        ("claimant", client),
        ("phone", client),
        ("email", client),
        ("birth_date", client),
    ):
        if patch.get(source_key) and source_key not in target:
            target[source_key if source_key != "fio" else "full_name"] = patch[source_key]

    for source_key, target_key in (
        ("policy_number", "policy_number"),
        ("policy", "policy_number"),
    ):
        if patch.get(source_key) and not policy.get(target_key):
            policy[target_key] = patch[source_key]

    for source_key, target_key in (
        ("vehicle_plate", "plate"),
        ("plate", "plate"),
        ("vin", "vin"),
        ("vehicle", "vehicle"),
    ):
        if patch.get(source_key) and not vehicle.get(target_key):
            vehicle[target_key] = patch[source_key]

    for source_key, target_key in (
        ("service_date", "service_date"),
        ("medical_provider", "provider"),
        ("provider", "provider"),
        ("diagnosis", "diagnosis_or_reason"),
        ("diagnosis_or_reason", "diagnosis_or_reason"),
        ("service", "service"),
    ):
        if patch.get(source_key) and not medical.get(target_key):
            medical[target_key] = patch[source_key]

    normalized: dict[str, Any] = {
        "client": client,
        "vehicle": vehicle,
        "policy": policy,
        "medical": medical,
    }
    if patch.get("incident_date"):
        normalized["incident_date"] = _normalize_date(str(patch["incident_date"]))
    return _prune_empty(normalized)


def build_case_context(
    case_record: InsuranceCaseRecord,
    *,
    new_user_message: str = "",
    attachments: list | None = None,
) -> dict[str, Any]:
    client_data = case_record.client_data_json or {}
    context = {
        "case_id": case_record.id,
        "case_number": case_record.case_number,
        "title": case_record.title,
        "assistant_code": case_record.assistant_code,
        "department_code": case_record.department_code,
        "insurance_type": case_record.insurance_type,
        "current_state": {
            "incident_date": case_record.incident_date,
            "incident_description": _shorten(case_record.incident_description or case_record.raw_description, 1600),
            "summary": case_record.summary,
            "client": _client_context(client_data),
            "policy": _pick(client_data, ["policy_number"]),
            "vehicle": _pick(client_data, ["vehicle", "vehicle_plate", "vin"]),
            "auto_claim": _pick(
                client_data,
                [
                    "applicant_insurer",
                    "liable_insurer",
                    "pvu_status",
                    "vehicle_inspection_status",
                    "repair_before_inspection",
                    "vehicle_use_purpose",
                    "documents_status",
                ],
            ),
            "medical": _pick(client_data, ["service_date", "medical_provider", "medical_service", "diagnosis_or_reason"]),
            "participants": case_record.participants_json or [],
            "conflicts": client_data.get("conflicts", []),
        },
        "new_user_message": _shorten(new_user_message, 3000),
        "attachments": [
            {
                "filename": getattr(item, "filename", ""),
                "content_type": getattr(item, "content_type", None),
                "size_bytes": getattr(item, "size_bytes", 0),
                "extracted_text_preview": _shorten(getattr(item, "extracted_text", "") or "", 1200),
            }
            for item in attachments or []
        ],
    }
    return _prune_empty(context)


def build_case_snapshot(case_record: InsuranceCaseRecord) -> dict[str, Any]:
    context = build_case_context(case_record, new_user_message="", attachments=None)
    current_state = context.get("current_state", {})
    return _prune_empty({
        "case_id": context.get("case_id"),
        "case_number": context.get("case_number"),
        "title": context.get("title"),
        "assistant_code": context.get("assistant_code"),
        "department_code": context.get("department_code"),
        "insurance_type": context.get("insurance_type"),
        "incident_date": current_state.get("incident_date"),
        "summary": current_state.get("summary"),
        "client": current_state.get("client"),
        "policy": current_state.get("policy"),
        "vehicle": current_state.get("vehicle"),
        "auto_claim": current_state.get("auto_claim"),
        "medical": current_state.get("medical"),
        "participants": current_state.get("participants"),
        "conflicts": current_state.get("conflicts"),
    })


def case_context_to_text(context: dict[str, Any]) -> str:
    return json.dumps(context, ensure_ascii=False, indent=2)


def build_context_query(case_record: InsuranceCaseRecord, user_message: str) -> str:
    context = build_case_context(case_record, new_user_message=user_message)
    parts = [
        context.get("title"),
        context.get("current_state", {}).get("summary"),
        context.get("current_state", {}).get("incident_description"),
        user_message.strip() if user_message.strip() else None,
    ]
    return "\n".join(str(part) for part in parts if part)


def patch_to_anchors(patch: dict[str, Any]) -> dict[str, str]:
    anchors: dict[str, str] = {}
    if patch.get("incident_date"):
        anchors["incident_date"] = _normalize_anchor(patch["incident_date"])

    client = patch.get("client") or {}
    for key in ("full_name", "phone", "email"):
        if client.get(key):
            anchors[key] = _normalize_anchor(client[key])

    policy = patch.get("policy") or {}
    if policy.get("policy_number"):
        anchors["policy_number"] = _normalize_anchor(policy["policy_number"])

    vehicle = patch.get("vehicle") or {}
    if vehicle.get("plate"):
        anchors["vehicle_plate"] = _normalize_anchor(vehicle["plate"])
    if vehicle.get("vin"):
        anchors["vin"] = _normalize_anchor(vehicle["vin"])

    medical = patch.get("medical") or {}
    if medical.get("service_date"):
        anchors["service_date"] = _normalize_anchor(medical["service_date"])
    if medical.get("provider"):
        anchors["medical_provider"] = _normalize_anchor(medical["provider"])

    return anchors


def _case_anchors(case_record: InsuranceCaseRecord) -> dict[str, str]:
    client_data = case_record.client_data_json or {}
    patch = extract_case_patch(case_record.raw_description or "", insurance_type=case_record.insurance_type)
    if case_record.incident_date:
        patch["incident_date"] = case_record.incident_date

    client = patch.setdefault("client", {})
    for key in ("full_name", "phone", "email"):
        if client_data.get(key):
            client[key] = client_data[key]
    if client_data.get("last_name") and client_data.get("first_name") and not client.get("full_name"):
        client["full_name"] = " ".join(
            part
            for part in [
                client_data.get("last_name"),
                client_data.get("first_name"),
                client_data.get("middle_name"),
            ]
            if part
        )

    policy = patch.setdefault("policy", {})
    if client_data.get("policy_number"):
        policy["policy_number"] = client_data["policy_number"]

    vehicle = patch.setdefault("vehicle", {})
    if client_data.get("vehicle_plate"):
        vehicle["plate"] = client_data["vehicle_plate"]
    if client_data.get("vin"):
        vehicle["vin"] = client_data["vin"]

    medical = patch.setdefault("medical", {})
    if client_data.get("service_date"):
        medical["service_date"] = client_data["service_date"]
    if client_data.get("medical_provider"):
        medical["provider"] = client_data["medical_provider"]

    return patch_to_anchors(patch)


def _patch_has_new_values(case_record: InsuranceCaseRecord, patch: dict[str, Any]) -> bool:
    if not patch:
        return False

    current = _current_case_values(case_record)
    for key, incoming_value in _flatten_patch_values(patch).items():
        if incoming_value in (None, "", []):
            continue
        current_value = current.get(key)
        if current_value in (None, "", []):
            return True
        if _normalize_anchor(current_value) != _normalize_anchor(incoming_value):
            return True
    return False


def _current_case_values(case_record: InsuranceCaseRecord) -> dict[str, Any]:
    values = _flatten_patch_values(
        extract_case_patch(case_record.raw_description or "", insurance_type=case_record.insurance_type)
    )
    client_data = case_record.client_data_json or {}
    if case_record.incident_date:
        values["incident_date"] = case_record.incident_date

    for key in ("last_name", "first_name", "middle_name", "birth_date", "phone", "email", "full_name"):
        if client_data.get(key):
            values[f"client.{key}"] = client_data[key]
    if client_data.get("last_name") and client_data.get("first_name") and not values.get("client.full_name"):
        values["client.full_name"] = " ".join(
            part
            for part in [
                client_data.get("last_name"),
                client_data.get("first_name"),
                client_data.get("middle_name"),
            ]
            if part
        )

    mapped_keys = {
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
    for source_key, target_key in mapped_keys.items():
        if client_data.get(source_key):
            values[target_key] = client_data[source_key]
    return values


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


def _anchor_conflicts(current: dict[str, str], new: dict[str, str]) -> list[dict[str, str]]:
    conflicts: list[dict[str, str]] = []
    for field, new_value in new.items():
        current_value = current.get(field)
        if current_value and new_value and current_value != new_value:
            conflicts.append(
                {
                    "field": field,
                    "current": current_value,
                    "incoming": new_value,
                }
            )
    return conflicts


def _extract_client(text: str) -> dict[str, str]:
    data: dict[str, str] = {}
    full_name = _first_match(
        text,
        [
            r"(?:заявитель|клиент|страхователь|потерпевший|застрахованный)\s+([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ][а-яё-]+)",
        ],
        groups=True,
    )
    if full_name:
        data["last_name"], data["first_name"], data["middle_name"] = full_name
        data["full_name"] = " ".join(full_name)

    birth_date = _first_match(text, [r"(?:дата рождения|др|родил(?:ся|ась))[:\s]+(\d{2}[./-]\d{2}[./-]\d{4})"])
    if birth_date:
        data["birth_date"] = _normalize_date(birth_date)

    phone = _first_match(text, [r"(\+7[\s(]?\d{3}[\s)]?[\d\s-]{7,})", r"(8[\s(]?\d{3}[\s)]?[\d\s-]{7,})"])
    if phone:
        data["phone"] = _normalize_phone(phone)

    email = _first_match(text, [r"([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})"])
    if email:
        data["email"] = email.lower()

    return data


def _extract_policy(text: str) -> dict[str, str]:
    policy_number = _first_match(
        text,
        [
            r"(?:полис(?:а)?|номер полиса|серия и номер полиса)[^\n:;,.]{0,40}[:\s]+([A-ZА-ЯЁ0-9 -]{5,30})",
            r"\b(?:ОСАГО|КАСКО|ДМС)[^\n:;,.]{0,30}([A-ZА-ЯЁ]{1,6}[- ]?\d{5,16})\b",
        ],
    )
    return {"policy_number": _compact_identifier(policy_number)} if policy_number else {}


def _extract_vehicle(text: str) -> dict[str, str]:
    data: dict[str, str] = {}
    plate = _first_match(text, [r"\b([АВЕКМНОРСТУХABEKMHOPCTYX]\d{3}[АВЕКМНОРСТУХABEKMHOPCTYX]{2}\d{2,3})\b"])
    if plate:
        data["plate"] = _compact_identifier(plate)

    vin = _first_match(text, [r"\b([A-HJ-NPR-Z0-9]{17})\b"])
    if vin:
        data["vin"] = vin.upper()

    vehicle = _first_match(
        text,
        [
            r"(?:автомобиль|тс|транспортное средство)\s+([A-Za-zА-ЯЁа-яё0-9 -]{3,40})(?:,|\.|;|\n|$)",
            r"\b(Toyota|Kia|Hyundai|Lada|ВАЗ|BMW|Mercedes|Audi|Renault|Volkswagen|Skoda|Nissan|Ford|Mazda|Honda)[A-Za-zА-ЯЁа-яё0-9 -]{0,30}",
        ],
    )
    if vehicle:
        data["vehicle"] = _clean_value(vehicle)
    return data


def _extract_auto_claim(text: str) -> dict[str, str]:
    data: dict[str, str] = {}

    applicant_insurer = _first_match(
        text,
        [
            r"(?:страховая компания заявителя|страховщик заявителя|ск заявителя|своя страховая компания)[:\s-]+([A-Za-zА-ЯЁа-яё0-9 \"'«».-]{2,80})(?:,|\.|;|\n|$)",
            r"(?:заявитель обратился|обращение)\s+в\s+(?:страховую компанию|ск)\s+([A-Za-zА-ЯЁа-яё0-9 \"'«».-]{2,80})(?:,|\.|;|\n|$)",
        ],
    )
    if applicant_insurer:
        data["applicant_insurer"] = _clean_value(applicant_insurer)

    liable_insurer = _first_match(
        text,
        [
            r"(?:страховая компания виновника|страховщик виновника|ск виновника|страховая компания второго участника|страховщик второго участника)[:\s-]+([A-Za-zА-ЯЁа-яё0-9 \"'«».-]{2,80})(?:,|\.|;|\n|$)",
        ],
    )
    if liable_insurer:
        data["liable_insurer"] = _clean_value(liable_insurer)

    pvu_status = _first_match(
        text,
        [
            r"(?:статус заявки пву|заявка пву)[:\s-]+([A-Za-zА-ЯЁа-яё0-9 \"'«».-]{2,80})(?:,|\.|;|\n|$)",
        ],
    )
    lowered = text.lower()
    if not pvu_status:
        if "пву" in lowered and any(marker in lowered for marker in ["акцепт", "принят", "одобрен"]):
            pvu_status = "акцептована"
        elif "пву" in lowered and any(marker in lowered for marker in ["отказ", "отклон"]):
            pvu_status = "отказано"
    if pvu_status:
        data["pvu_status"] = _clean_value(pvu_status)

    if any(marker in lowered for marker in ["осмотр провед", "тс предоставлено на осмотр", "предоставил тс на осмотр", "автомобиль предоставлен на осмотр"]):
        data["inspection_status"] = "осмотр проведен"
    elif any(marker in lowered for marker in ["не предоставил тс на осмотр", "не предоставлено на осмотр", "уклонился от осмотра"]):
        data["inspection_status"] = "ТС не предоставлено на осмотр"

    if any(marker in lowered for marker in ["ремонт до осмотра не провод", "до осмотра ремонт не провод", "не ремонтировался до осмотра"]):
        data["repair_before_inspection"] = "нет"
    elif any(marker in lowered for marker in ["ремонт до осмотра", "отремонтирован до осмотра", "восстановлен до осмотра"]):
        data["repair_before_inspection"] = "да"

    vehicle_use_purpose = _first_match(
        text,
        [
            r"(?:цель использования тс|использование тс|тс используется)[:\s-]+([A-Za-zА-ЯЁа-яё0-9 \"'«».-]{2,80})(?:,|\.|;|\n|$)",
        ],
    )
    if vehicle_use_purpose:
        data["vehicle_use_purpose"] = _clean_value(vehicle_use_purpose)

    if any(marker in lowered for marker in ["представлены:", "представлены документы", "пакет документов представлен"]):
        data["documents_status"] = "документы представлены"
    elif any(marker in lowered for marker in ["не хватает документов", "неполный пакет документов", "документы не представлены"]):
        data["documents_status"] = "неполный пакет документов"

    return data


def _extract_medical(text: str) -> dict[str, str]:
    data: dict[str, str] = {}
    service_date = _first_match(text, [r"(?:дата услуги|услуга оказана|обращение|при[её]м|госпитализация)[^\d]{0,40}(\d{2}[./-]\d{2}[./-]\d{4})"])
    if service_date:
        data["service_date"] = _normalize_date(service_date)

    provider = _first_match(text, [r"(?:клиника|медицинская организация|лпу|провайдер)[:\s]+([A-Za-zА-ЯЁа-яё0-9 \"'«».-]{3,80})(?:,|\.|;|\n|$)"])
    if provider:
        data["provider"] = _clean_value(provider)

    diagnosis = _first_match(text, [r"(?:диагноз|причина обращения)[:\s]+([A-Za-zА-ЯЁа-яё0-9 \"'«».,-]{3,120})(?:\.|;|\n|$)"])
    if diagnosis:
        data["diagnosis_or_reason"] = _clean_value(diagnosis)

    service = _first_match(text, [r"(?:услуга|лечение|оказана услуга)[:\s]+([A-Za-zА-ЯЁа-яё0-9 \"'«».,-]{3,100})(?:\.|;|\n|$)"])
    if service:
        data["service"] = _clean_value(service)
    return data


def _extract_incident_date(text: str) -> str | None:
    value = _first_match(
        text,
        [
            r"(?:ДТП|происшествие|событие|случай)\s*(?:произошло|произошел|произошёл|от)?\s*(\d{2}[./-]\d{2}[./-]\d{4})",
            r"\b(\d{2}[./-]\d{2}[./-]\d{4})\b",
        ],
    )
    return _normalize_date(value) if value else None


def _explicitly_starts_new_case(text: str) -> bool:
    lowered = text.lower()
    markers = [
        "новый страховой случай",
        "новый кейс",
        "другой страховой случай",
        "другой кейс",
        "по другому случаю",
        "по новому случаю",
    ]
    return any(marker in lowered for marker in markers)


def _looks_like_complete_case_fragment(text: str) -> bool:
    lowered = text.lower().strip()
    if len(lowered) < 80:
        return False
    keywords = [
        "дтп",
        "произош",
        "повреж",
        "заявитель",
        "клиент",
        "полис",
        "автомобиль",
        "госномер",
        "vin",
        "лечение",
        "врач",
        "диагноз",
        "клиника",
        "госпитал",
    ]
    return sum(1 for keyword in keywords if keyword in lowered) >= 2


def _client_context(client_data: dict[str, Any]) -> dict[str, Any]:
    return _pick(
        client_data,
        [
            "full_name",
            "last_name",
            "first_name",
            "middle_name",
            "birth_date",
            "phone",
            "email",
            "document_country",
            "document_type",
            "document_series",
            "document_number",
            "registration_address",
            "actual_address",
        ],
    )


def _pick(source: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    return {key: source[key] for key in keys if source.get(key) not in (None, "", [])}


def _prune_empty(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: cleaned for key, item in value.items() if (cleaned := _prune_empty(item)) not in (None, "", [], {})}
    if isinstance(value, list):
        return [cleaned for item in value if (cleaned := _prune_empty(item)) not in (None, "", [], {})]
    return value


def _first_match(text: str, patterns: list[str], *, groups: bool = False):
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            if groups:
                return tuple(_clean_value(item) for item in match.groups())
            return _clean_value(match.group(1))
    return None


def _clean_value(value: str) -> str:
    return " ".join(str(value).strip(" ,;.\n\t").split())


def _normalize_date(value: str) -> str:
    return _clean_value(value).replace("/", ".").replace("-", ".")


def _normalize_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if digits.startswith("8") and len(digits) == 11:
        digits = "7" + digits[1:]
    return f"+{digits}" if digits.startswith("7") else digits


def _compact_identifier(value: str | None) -> str:
    return re.sub(r"[\s-]+", "", value or "").upper()


def _normalize_anchor(value: Any) -> str:
    if value is None:
        return ""
    text = _clean_value(str(value)).upper()
    text = text.replace("Ё", "Е")
    return re.sub(r"[^0-9A-ZА-Я]+", "", text)


def _shorten(value: str | None, limit: int) -> str | None:
    if not value:
        return None
    compact = " ".join(value.split())
    return compact if len(compact) <= limit else f"{compact[:limit - 3]}..."
