from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from src.app.core.config import settings
from src.app.core.enums import Decision, QuestionAnswer


@dataclass
class LLMCallResult:
    provider: str
    model_name: str
    raw_json: dict
    raw_text: str
    usage: dict


class MockLlmClient:
    provider_name = "mock"

    def complete(
        self,
        assistant_code: str,
        case_description: str,
        questions: list[dict],
        retrieval_hits: list[dict],
        temperature: float | None = None,
    ) -> LLMCallResult:
        lowered = case_description.lower()

        if "test_fail_llm" in lowered:
            raise RuntimeError("Mocked LLM timeout/failure")
        if "test_invalid_json" in lowered:
            bad = {"unexpected": "shape"}
            return LLMCallResult(
                provider=self.provider_name,
                model_name="mock-llm",
                raw_json=bad,
                raw_text=json.dumps(bad, ensure_ascii=False),
                usage={"prompt_tokens": 100, "completion_tokens": 20, "latency_ms": 10},
            )

        question_results = []
        need_more_info = False
        any_positive = False

        for q in questions:
            code = q["question_code"]
            question = q["question_text"]
            answer = QuestionAnswer.INSUFFICIENT_DATA.value
            explanation = "В описании недостаточно данных для уверенного ответа."

            if assistant_code == "AUTO_INSURANCE_AGENT":
                if code == "claim_route_identified":
                    if any(word in lowered for word in ["пву", "прямое возмещение", "в свою страховую", "свою страховую"]) or any(word in lowered for word in ["страховую виновника", "традицион", "виновник", "виновная сторона"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "В описании есть признаки, позволяющие предварительно определить маршрут урегулирования."
                elif code == "accident_documentation_type_identified":
                    if any(word in lowered for word in ["европротокол", "извещение о дтп"]) or any(word in lowered for word in ["гибдд", "гаи", "справка о дтп", "протокол", "постановлен", "схема дтп"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "В описании есть признаки, позволяющие определить способ оформления ДТП."
                elif code == "event_is_potentially_covered":
                    if any(word in lowered for word in ["дтп", "столкнов", "поврежден", "авар", "ущерб", "осаго"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "Описание содержит признаки события, которое потенциально относится к страховому случаю по ОСАГО."
                    else:
                        answer = QuestionAnswer.NO.value
                        explanation = "В описании нет явных признаков страхового события по ОСАГО."
                elif code in {"policyholder_policy_data_consistent", "accident_information_complete", "participants_data_complete", "claim_application_data_complete", "provided_documents_complete", "pvu_application_consistent", "vehicle_inspection_requirements_satisfied"}:
                    if any(word in lowered for word in ["не хватает", "недостаточно", "нет данных", "неизвестно", "нет документов", "неполный пакет"]):
                        answer = QuestionAnswer.INSUFFICIENT_DATA.value
                        explanation = "В описании есть признаки нехватки сведений для выполнения соответствующей проверки по сценарной политике."
                    elif any(word in lowered for word in ["полис", "дтп", "заявител", "документ", "извещение", "осмотр", "европротокол", "гибдд"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "В описании есть данные, позволяющие выполнить соответствующую проверку по сценарной политике на базовом уровне."
                elif code == "signs_of_exclusion_or_denial":
                    if any(word in lowered for word in ["алкогол", "опьян", "умышлен", "скрылся", "без полиса", "не страховой случай"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "Есть признаки обстоятельств, которые могут повлечь отказ или как минимум ручную проверку."
                    else:
                        answer = QuestionAnswer.NO.value
                        explanation = "Явных признаков прямых оснований для отказа в описании не выявлено."
                elif code == "missing_documents_or_data":
                    if any(word in lowered for word in ["не хватает", "недостаточно", "нет данных", "неизвестно", "нет документов", "неполный пакет"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "В описании есть указание на нехватку сведений или документов."
                    else:
                        answer = QuestionAnswer.NO.value
                        explanation = "Явных указаний на неполноту данных или документов не выявлено."
                elif code == "enough_data_for_preliminary_decision":
                    if any(word in lowered for word in ["не хватает", "недостаточно", "нет данных", "неизвестно", "неполный пакет"]):
                        answer = QuestionAnswer.NO.value
                        explanation = "В тексте есть признаки нехватки данных для уверенного предварительного решения."
                    elif any(word in lowered for word in ["дтп", "столкнов", "осаго"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "Описание содержит минимально достаточный фактический контур для предварительного решения."
            else:
                if code == "case_is_emergency":
                    if any(word in lowered for word in ["экстр", "срочно", "неотложн"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "Описание содержит признаки экстренной помощи."
                    else:
                        answer = QuestionAnswer.NO.value
                        explanation = "Признаков экстренного случая не выявлено."
                elif code == "service_in_program":
                    if any(word in lowered for word in ["вне программы", "не входит", "планов"]):
                        answer = QuestionAnswer.NO.value
                        explanation = "Есть признаки, что услуга может не входить в программу страхования."
                elif code == "enough_medical_data":
                    if any(word in lowered for word in ["диагноз", "врач", "лечение"]):
                        answer = QuestionAnswer.YES.value
                        explanation = "В описании присутствуют основные медицинские сведения."

            if answer == QuestionAnswer.YES.value:
                any_positive = True
            if answer in {QuestionAnswer.NO.value, QuestionAnswer.INSUFFICIENT_DATA.value} and (code.endswith("enough_data_for_decision") or code == "enough_medical_data" or code == "enough_data_for_preliminary_decision"):
                need_more_info = True

            question_results.append(
                {
                    "order": q["question_order"],
                    "code": code,
                    "question": question,
                    "answer": answer,
                    "explanation": explanation,
                }
            )

        if need_more_info:
            decision = Decision.REQUEST_MORE_INFO.value
            summary = "Для окончательного вывода недостаточно данных."
            reasoning = "По одному или нескольким ключевым вопросам не удалось получить достаточное подтверждение."
            confidence = 0.62
            human_review_required = True
        elif any(item["answer"] == QuestionAnswer.YES.value and item["code"] in {"signs_of_exclusion", "signs_of_exclusion_or_denial"} for item in question_results):
            decision = Decision.ESCALATE.value
            summary = "Обнаружены признаки, требующие ручной проверки."
            reasoning = "Выявлены возможные исключающие обстоятельства."
            confidence = 0.75
            human_review_required = True
        elif any_positive:
            decision = Decision.APPROVED.value
            summary = "Случай предварительно соответствует условиям для положительного решения."
            reasoning = "Ключевые вопросы в основном подтверждены на основе описания случая."
            confidence = 0.81
            human_review_required = False
        else:
            decision = Decision.DENIED.value
            summary = "Случай не подтверждает оснований для положительного решения."
            reasoning = "Описание не содержит достаточных признаков покрываемого события."
            confidence = 0.7
            human_review_required = True

        response = {
            "final_answer": {
                "decision": decision,
                "summary": summary,
                "reasoning": reasoning,
                "confidence": confidence,
                "human_review_required": human_review_required,
            },
            "question_results": question_results,
        }
        return LLMCallResult(
            provider=self.provider_name,
            model_name="mock-llm",
            raw_json=response,
            raw_text=json.dumps(response, ensure_ascii=False),
            usage={"prompt_tokens": 450, "completion_tokens": 180, "latency_ms": 30},
        )


    def complete_json(
        self,
        *,
        task: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> LLMCallResult:
        lowered = user_prompt.lower()
        if task == "targeted_case_qa":
            answer = "Не удалось уверенно ответить на вопрос по текущему кейсу."
            explanation = answer
            if "европротокол" in lowered or "гибдд" in lowered or "способ оформления" in lowered:
                if "без участия сотрудников полиции" in lowered or "извещение о дтп" in lowered or "европротокол" in lowered:
                    answer = "Да, по текущему кейсу можно определить, что ДТП оформлено по европротоколу."
                    explanation = "В контексте кейса указано оформление без участия сотрудников полиции и использование извещения о ДТП."
                else:
                    answer = "Недостаточно данных, чтобы уверенно определить способ оформления ДТП."
                    explanation = "В имеющемся контексте нет явного указания на европротокол или оформление с участием сотрудников полиции."
            elif "достаточны" in lowered and "сведения о дтп" in lowered:
                answer = "Да, базовые сведения о ДТП в текущем кейсе присутствуют, но итоговая проверка зависит и от других блоков данных."
                explanation = "В кейсе обычно есть дата, время, место, обстоятельства и признаки способа оформления, однако для полного решения ещё могут требоваться документы и сведения об участниках."
            elif "ручн" in lowered or "эскалац" in lowered:
                answer = "Ручная проверка требуется, если в текущем кейсе отсутствуют критичные сведения или есть противоречия."
                explanation = "Такая эскалация обычно связана с нехваткой данных по участникам, документам, заявке ПВУ или конфликтами в ключевых полях."
            raw = {
                "answer": answer,
                "explanation": explanation,
                "confidence": 0.83,
                "citations": [],
            }
            return LLMCallResult(
                provider=self.provider_name,
                model_name="mock-llm",
                raw_json=raw,
                raw_text=json.dumps(raw, ensure_ascii=False),
                usage={"prompt_tokens": 180, "completion_tokens": 90, "latency_ms": 15},
            )

        if task == "benchmark_summary_judge":
            raw = {
                "scores": {
                    "factual_grounding": 4,
                    "coverage_of_key_facts": 4,
                    "decision_alignment": 4,
                    "risk_and_gap_reflection": 4,
                    "clarity": 4,
                },
                "overall_score": 4.0,
                "pass": True,
                "issues": [],
                "major_omissions": [],
                "invented_facts": [],
                "decision_conflict": False,
                "risk_gap_misses": [],
                "short_rationale": "Mock judge returned a stable passing score for benchmark smoke tests.",
            }
            return LLMCallResult(
                provider=self.provider_name,
                model_name="mock-llm",
                raw_json=raw,
                raw_text=json.dumps(raw, ensure_ascii=False),
                usage={"prompt_tokens": 220, "completion_tokens": 80, "latency_ms": 10},
            )

        if task in {"benchmark_case_search_detail_judge", "benchmark_document_detail_judge"}:
            raw = {
                "scores": {
                    "target_correctness": 4,
                    "groundedness": 4,
                    "key_fact_coverage": 4,
                    "practical_usefulness": 4,
                    "clarity": 4,
                },
                "overall_score": 4.0,
                "pass": True,
                "wrong_target": False,
                "invented_facts": [],
                "major_omissions": [],
                "issues": [],
                "short_rationale": "Mock judge returned a stable passing score for search benchmark smoke tests.",
            }
            return LLMCallResult(
                provider=self.provider_name,
                model_name="mock-llm",
                raw_json=raw,
                raw_text=json.dumps(raw, ensure_ascii=False),
                usage={"prompt_tokens": 240, "completion_tokens": 90, "latency_ms": 10},
            )

        raw = {
            "answer": "Задача не поддерживается mock-провайдером.",
            "explanation": "Mock LLM не знает, как обработать этот JSON-task.",
            "confidence": 0.0,
            "citations": [],
        }
        return LLMCallResult(
            provider=self.provider_name,
            model_name="mock-llm",
            raw_json=raw,
            raw_text=json.dumps(raw, ensure_ascii=False),
            usage={"prompt_tokens": 80, "completion_tokens": 40, "latency_ms": 10},
        )


class GigaChatTokenManager:
    def __init__(self) -> None:
        self._token: str | None = None
        self._expires_at: datetime | None = None

    def get_access_token(self) -> str:
        import httpx

        if self._token and self._expires_at and datetime.now(timezone.utc) < self._expires_at:
            return self._token
        if not settings.gigachat_auth_key:
            raise RuntimeError("GIGACHAT_AUTH_KEY must be set for GigaChat fallback")

        response = httpx.post(
            settings.gigachat_auth_url,
            headers={
                "Authorization": f"Basic {settings.gigachat_auth_key}",
                "RqUID": str(uuid.uuid4()),
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            data={"scope": settings.gigachat_scope},
            proxy=settings.llm_proxy_url or None,
            timeout=settings.llm_timeout_seconds,
            verify=settings.gigachat_verify_ssl,
        )
        response.raise_for_status()
        data = response.json()
        token = data.get("access_token")
        if not token:
            raise RuntimeError(f"GigaChat OAuth response does not contain access_token: {data}")

        expires_at = data.get("expires_at")
        if expires_at:
            # API usually returns timestamp in ms. subtract a small safety window.
            self._expires_at = datetime.fromtimestamp(int(expires_at) / 1000, tz=timezone.utc) - timedelta(minutes=1)
        else:
            self._expires_at = datetime.now(timezone.utc) + timedelta(minutes=29)

        self._token = token
        return token


def _extract_json(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return json.loads(text)


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        provider_name: str,
        base_url: str,
        model_name: str,
        api_key_factory,
        supports_response_format: bool = True,
    ) -> None:
        self.provider_name = provider_name
        self.base_url = base_url.rstrip("/") + "/"
        self.model_name = model_name
        self.api_key_factory = api_key_factory
        self.supports_response_format = supports_response_format

    def with_model(self, model_name: str) -> "OpenAICompatibleProvider":
        return OpenAICompatibleProvider(
            provider_name=self.provider_name,
            base_url=self.base_url,
            model_name=model_name,
            api_key_factory=self.api_key_factory,
            supports_response_format=self.supports_response_format,
        )

    def complete(self, system_prompt: str, user_prompt: str, temperature: float | None = None) -> LLMCallResult:
        from openai import DefaultHttpxClient, OpenAI

        api_key = self.api_key_factory()
        http_client = (
            DefaultHttpxClient(proxy=settings.llm_proxy_url, timeout=settings.llm_timeout_seconds)
            if settings.llm_proxy_url
            else None
        )
        client = OpenAI(
            api_key=api_key,
            base_url=self.base_url,
            http_client=http_client,
            timeout=settings.llm_timeout_seconds,
        )

        request_kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": settings.llm_temperature if temperature is None else temperature,
        }
        if self.supports_response_format:
            request_kwargs["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        response = client.chat.completions.create(**request_kwargs)
        latency_ms = int((time.perf_counter() - started) * 1000)
        content = response.choices[0].message.content or ""
        raw_json = _extract_json(content)
        usage = response.usage

        return LLMCallResult(
            provider=self.provider_name,
            model_name=self.model_name,
            raw_json=raw_json,
            raw_text=content,
            usage={
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
                "latency_ms": latency_ms,
            },
        )


class LLMService:
    def __init__(self) -> None:
        self.token_manager = GigaChatTokenManager()
        self.mock_client = MockLlmClient()
        self.gemini_provider = OpenAICompatibleProvider(
            provider_name="gemini",
            base_url=settings.gemini_base_url,
            model_name=settings.gemini_model,
            api_key_factory=lambda: self._require(settings.gemini_api_key, "GEMINI_API_KEY"),
            supports_response_format=True,
        )
        self.gigachat_provider = OpenAICompatibleProvider(
            provider_name="gigachat",
            base_url=settings.gigachat_base_url,
            model_name=settings.gigachat_model,
            api_key_factory=self.token_manager.get_access_token,
            supports_response_format=False,
        )

    @staticmethod
    def _require(value: str | None, name: str) -> str:
        if not value:
            raise RuntimeError(f"{name} must be set")
        return value

    def generate(
        self,
        *,
        assistant_code: str,
        case_description: str,
        questions: list[dict],
        retrieval_hits: list[dict],
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> LLMCallResult:
        if settings.llm_primary_provider == "mock":
            return self.mock_client.complete(
                assistant_code=assistant_code,
                case_description=case_description,
                questions=questions,
                retrieval_hits=retrieval_hits,
                temperature=temperature,
            )

        providers = self._resolve_provider_chain(model_fallback=settings.llm_analysis_fallback_model)
        failures: list[str] = []
        for provider in providers:
            attempts = 2
            for attempt in range(1, attempts + 1):
                try:
                    return provider.complete(system_prompt=system_prompt, user_prompt=user_prompt, temperature=temperature)
                except Exception as exc:  # noqa: BLE001
                    failures.append(f"{provider.provider_name} attempt {attempt}: {exc}")
                    if attempt >= attempts:
                        break

        raise RuntimeError("All LLM providers failed: " + " | ".join(failures))


    def complete_json(
        self,
        *,
        task: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> LLMCallResult:
        if settings.llm_primary_provider == "mock":
            return self.mock_client.complete_json(
                task=task,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
            )

        providers = self._resolve_provider_chain(model_fallback=settings.llm_judge_fallback_model)
        failures: list[str] = []
        for provider in providers:
            attempts = 2
            for attempt in range(1, attempts + 1):
                try:
                    return provider.complete(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=temperature,
                    )
                except Exception as exc:  # noqa: BLE001
                    failures.append(f"{provider.provider_name} attempt {attempt}: {exc}")
                    if attempt >= attempts:
                        break

        raise RuntimeError(f"All LLM providers failed for task {task}: " + " | ".join(failures))

    def _resolve_provider_chain(self, model_fallback: str | None = None) -> list[OpenAICompatibleProvider]:
        chain: list[OpenAICompatibleProvider] = []
        primary = settings.llm_primary_provider.lower()
        fallback = settings.llm_fallback_provider.lower()

        if primary == "gemini":
            primary_provider = self.gemini_provider
        elif primary == "gigachat":
            primary_provider = self.gigachat_provider
        else:
            raise RuntimeError(f"Unsupported primary LLM provider: {settings.llm_primary_provider}")
        chain.append(primary_provider)
        if model_fallback and model_fallback != primary_provider.model_name:
            chain.append(primary_provider.with_model(model_fallback))

        if fallback and fallback != primary:
            if fallback == "gemini":
                chain.append(self.gemini_provider)
            elif fallback == "gigachat":
                chain.append(self.gigachat_provider)
            else:
                raise RuntimeError(f"Unsupported fallback LLM provider: {settings.llm_fallback_provider}")
        return chain


def get_llm_service() -> LLMService:
    return LLMService()
