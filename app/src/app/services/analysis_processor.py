from __future__ import annotations

import logging
from dataclasses import dataclass

from pydantic import ValidationError

from src.app.core.enums import AnalysisMode, QuestionAnswer
from src.app.schemas.api import LlmStructuredResponse
from src.app.services import db_ops
from src.app.services.analysis_delta import PATCH_AWARE_REANALYSIS, build_delta_metadata
from src.app.services.llm_client import get_llm_service
from src.app.services.minio_service import MinioService
from src.app.services.prompt_builder import (
    build_system_prompt,
    build_user_prompt,
    derive_question_templates_from_prompt_assets,
)
from src.app.services.retriever import Retriever

logger = logging.getLogger(__name__)


def _normalize_question_text(value: str) -> str:
    return " ".join((value or "").split())


def _question_payloads_for_delta(question_payloads: list[dict], delta_metadata: dict | None) -> list[dict]:
    if not delta_metadata:
        return question_payloads
    affected_codes = set(delta_metadata.get("affected_question_codes") or [])
    if not affected_codes:
        return question_payloads
    selected = [item for item in question_payloads if item["question_code"] in affected_codes]
    return selected or question_payloads


def _previous_analysis_for_prompt(previous_analysis_result: dict | None) -> dict | None:
    if not previous_analysis_result:
        return None
    return {
        "result_id": previous_analysis_result.get("result_id"),
        "final_answer": previous_analysis_result.get("final_answer"),
        "question_results": previous_analysis_result.get("question_results") or [],
    }


def _merge_delta_question_results(
    *,
    question_payloads: list[dict],
    updated_results: list[dict],
    previous_analysis_result: dict | None,
    delta_metadata: dict | None,
) -> list[dict]:
    if not delta_metadata or not previous_analysis_result:
        return updated_results

    affected_codes = set(delta_metadata.get("affected_question_codes") or [])
    updated_by_code = {item["code"]: item for item in updated_results}
    previous_by_code = {
        item.get("code"): item
        for item in previous_analysis_result.get("question_results", [])
        if isinstance(item, dict) and item.get("code")
    }
    merged: list[dict] = []
    for question in question_payloads:
        code = question["question_code"]
        if code in affected_codes and code in updated_by_code:
            merged.append(updated_by_code[code])
            continue
        previous = previous_by_code.get(code)
        if previous:
            merged.append(
                {
                    "order": int(question["question_order"]),
                    "code": code,
                    "question": question["question_text"],
                    "answer": previous["answer"],
                    "answer_label": previous.get("answer_label") or previous["answer"],
                    "explanation": previous["explanation"],
                }
            )
            continue
        if code in updated_by_code:
            merged.append(updated_by_code[code])

    return merged


@dataclass(slots=True)
class ExecutionPlan:
    use_prompt_assets: bool
    use_question_templates: bool
    use_rag: bool


class AnalysisProcessor:
    def __init__(self) -> None:
        self._minio = MinioService()
        self._retriever: Retriever | None = None
        self._llm = get_llm_service()

    @property
    def retriever(self) -> Retriever:
        if self._retriever is None:
            self._retriever = Retriever()
        return self._retriever

    async def process_request(self, request_id: str) -> None:
        request = await db_ops.get_request(request_id)
        if request is None:
            raise RuntimeError(f"Request not found: {request_id}")

        resolved = await db_ops.resolve_default_assistant_version(request.assistant_code)
        if not resolved:
            raise RuntimeError(f"Assistant version not found for code={request.assistant_code}")
        assistant, assistant_version = resolved

        execution_plan = self._build_execution_plan(request.requested_analysis_mode)
        run = await db_ops.create_run(
            analysis_request_id=request.id,
            assistant_version_id=assistant_version.id,
            analysis_mode=request.requested_analysis_mode,
            execution_plan={
                "use_prompt_assets": execution_plan.use_prompt_assets,
                "use_question_templates": execution_plan.use_question_templates,
                "use_rag": execution_plan.use_rag,
            },
        )

        try:
            prompt_assets = []
            prompt_asset_payloads: list[dict] = []
            if execution_plan.use_prompt_assets:
                prompt_assets = await db_ops.load_prompt_assets_for_version(assistant_version.id)
                for asset in prompt_assets:
                    content = self._minio.read_text(asset.storage_bucket, asset.storage_key)
                    prompt_asset_payloads.append(
                        {
                            "asset_code": asset.asset_code,
                            "content": content,
                            "sort_order": asset.sort_order,
                        }
                    )

            question_templates = []
            if execution_plan.use_question_templates:
                question_templates = await db_ops.load_question_templates_for_version(assistant_version.id)

            retrieval_hits: list[dict] = []
            if execution_plan.use_rag:
                kb_bundle = await db_ops.load_kb_for_version(assistant_version.id)
                if kb_bundle:
                    kb, kb_mapping = kb_bundle
                    retrieval_hits = self.retriever.search(
                        collection_name=kb.collection_name,
                        query=request.case_payload_json["description"],
                        assistant_scope=kb.assistant_scope,
                        product_line=kb.product_line,
                        top_k=kb_mapping.top_k,
                        top_k_raw=kb_mapping.top_k_raw,
                        max_chunks_per_document=kb_mapping.max_chunks_per_document,
                    )

            fallback_question_payloads = [
                {
                    "question_order": q.question_order,
                    "question_code": q.question_code,
                    "question_text": q.question_text,
                }
                for q in question_templates
            ]
            question_payloads = derive_question_templates_from_prompt_assets(
                assistant_code=request.assistant_code,
                prompt_assets=prompt_asset_payloads,
                fallback_question_templates=fallback_question_payloads,
            )
            analysis_delta = request.case_payload_json.get("analysis_delta") or None
            previous_analysis_payload = None
            if (
                isinstance(analysis_delta, dict)
                and analysis_delta.get("mode") == PATCH_AWARE_REANALYSIS
                and request.case_payload_json.get("case_record_id")
            ):
                previous_bundle = await db_ops.get_latest_analysis_result_for_case(
                    str(request.case_payload_json["case_record_id"]),
                    assistant_code=request.assistant_code,
                )
                previous_analysis_payload = (
                    db_ops.analysis_result_bundle_to_payload(previous_bundle)
                    if previous_bundle
                    else None
                )
            delta_metadata = build_delta_metadata(
                assistant_code=request.assistant_code,
                analysis_delta=analysis_delta if isinstance(analysis_delta, dict) else None,
                question_payloads=question_payloads,
                previous_analysis_result=previous_analysis_payload,
            )
            llm_question_payloads = _question_payloads_for_delta(question_payloads, delta_metadata)
            previous_prompt_payload = _previous_analysis_for_prompt(previous_analysis_payload)

            system_prompt = build_system_prompt(
                prompt_asset_payloads,
                allow_empty_assets=not execution_plan.use_prompt_assets,
            )
            user_prompt = build_user_prompt(
                case_description=request.case_payload_json["description"],
                question_templates=llm_question_payloads,
                retrieved_chunks=retrieval_hits if execution_plan.use_rag else None,
                uses_prompt_assets=execution_plan.use_prompt_assets,
                analysis_delta=delta_metadata,
                previous_analysis_result=previous_prompt_payload,
            )

            llm_call = self._llm.generate(
                assistant_code=request.assistant_code,
                case_description=request.case_payload_json["description"],
                questions=llm_question_payloads,
                retrieval_hits=retrieval_hits,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=0.0,
            )

            structured = self._validate_response(
                raw_json=llm_call.raw_json,
                question_payloads=llm_question_payloads,
            )

            question_results = _merge_delta_question_results(
                question_payloads=question_payloads,
                updated_results=[
                    {
                        "order": item.order,
                        "code": item.code,
                        "question": item.question,
                        "answer": item.answer,
                        "answer_label": self._to_answer_label(item.answer),
                        "explanation": item.explanation,
                    }
                    for item in structured.question_results
                ],
                previous_analysis_result=previous_analysis_payload,
                delta_metadata=delta_metadata,
            )
            result_payload = {
                "final_answer": structured.final_answer.model_dump(),
                "question_results": question_results,
                "citations": [
                    {
                        "source_type": "knowledge_chunk",
                        "source_id": hit["chunk_id"],
                        "title": hit.get("title") or hit.get("document_title") or "",
                        "snippet": hit.get("text", ""),
                    }
                    for hit in retrieval_hits
                ],
                **({"analysis_delta": delta_metadata} if delta_metadata else {}),
            }

            await db_ops.save_analysis_success(
                analysis_request_id=request.id,
                analysis_run_id=run.id,
                assistant_version=assistant_version,
                prompt_assets=prompt_assets,
                retrieval_hits=retrieval_hits,
                llm_provider=llm_call.provider,
                llm_model_name=llm_call.model_name,
                llm_payload_meta={
                    "analysis_mode": request.requested_analysis_mode,
                    "prompt_asset_count": len(prompt_assets),
                    "prompt_asset_codes": [asset.asset_code for asset in prompt_assets],
                    "retrieval_hit_count": len(retrieval_hits),
                    "question_source": "prompt_assets" if prompt_asset_payloads else "db_templates",
                    "question_count": len(question_payloads),
                    "question_codes": [item["question_code"] for item in question_payloads],
                    "llm_question_count": len(llm_question_payloads),
                    "llm_question_codes": [item["question_code"] for item in llm_question_payloads],
                    "temperature": 0.0,
                    **({"analysis_delta": delta_metadata} if delta_metadata else {}),
                },
                llm_raw_json=llm_call.raw_json,
                llm_raw_text=llm_call.raw_text,
                llm_usage=llm_call.usage,
                result_payload=result_payload,
            )
            logger.info("Analysis completed: request_id=%s run_id=%s", request.id, run.id)
        except Exception as exc:
            logger.exception("Analysis failed: request_id=%s", request.id)
            await db_ops.save_analysis_failure(
                analysis_request_id=request.id,
                analysis_run_id=run.id,
                assistant_code=request.assistant_code,
                error_code="ANALYSIS_FAILED",
                error_message=str(exc),
            )
            raise

    def _build_execution_plan(self, analysis_mode: str) -> ExecutionPlan:
        if analysis_mode == AnalysisMode.PROMPTS_ONLY.value:
            return ExecutionPlan(True, True, False)
        if analysis_mode == AnalysisMode.RAG_ONLY.value:
            return ExecutionPlan(False, True, True)
        if analysis_mode == AnalysisMode.PROMPTS_RAG.value:
            return ExecutionPlan(True, True, True)
        raise RuntimeError(f"Unsupported analysis mode: {analysis_mode}")

    def _validate_response(
            self,
            *,
            raw_json: dict,
            question_payloads: list[dict],
    ) -> LlmStructuredResponse:
        try:
            structured = LlmStructuredResponse.model_validate(raw_json)
        except ValidationError as exc:
            raise RuntimeError(f"LLM response validation failed: {exc}") from exc

        expected_codes = [q["question_code"] for q in question_payloads]
        got_codes = [q.code for q in structured.question_results]

        duplicates = {code for code in got_codes if got_codes.count(code) > 1}
        if duplicates:
            raise RuntimeError(f"Duplicate question codes: {sorted(duplicates)}")

        missing = [code for code in expected_codes if code not in got_codes]
        if missing:
            raise RuntimeError(f"Missing required question codes: {missing}")

        extra = [code for code in got_codes if code not in expected_codes]
        if extra:
            raise RuntimeError(f"Unexpected question codes: {extra}")

        if got_codes != expected_codes:
            raise RuntimeError(
                f"Question result order mismatch: expected {expected_codes}, got {got_codes}"
            )

        expected_by_code = {item["question_code"]: item for item in question_payloads}
        for item in structured.question_results:
            expected = expected_by_code[item.code]
            expected_order = int(expected["question_order"])
            if item.order != expected_order:
                raise RuntimeError(
                    f"Question order mismatch for code={item.code}: expected {expected_order}, got {item.order}"
                )
            expected_question = _normalize_question_text(expected["question_text"])
            got_question = _normalize_question_text(item.question)
            if got_question != expected_question:
                raise RuntimeError(f"Question text mismatch for code={item.code}")

        return structured

    @staticmethod
    def _to_answer_label(answer: str) -> str:
        mapping = {
            QuestionAnswer.YES.value: "да",
            QuestionAnswer.NO.value: "нет",
            QuestionAnswer.INSUFFICIENT_DATA.value: "недостаточно данных",
            QuestionAnswer.NOT_APPLICABLE.value: "не применимо",
        }
        return mapping.get(answer, answer)
