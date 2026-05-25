import { getAnalysisRequest, getAnalysisResult } from "../../../shared/api/analysis.js";
import { CASE_ANALYSIS } from "../../../shared/config/scenarios.js";
import { waitForAnalysis } from "../../../shared/lib/polling.js";

const COMPLETED = "COMPLETED";
const FAILED = "FAILED";
const ASYNC_STATUSES = new Set(["ACCEPTED", "RUNNING"]);

function analysisFailureMessage(status) {
  const detail = status?.error_message || status?.error_code || status?.message;
  return detail ? `Не удалось выполнить анализ: ${detail}` : "Не удалось выполнить анализ страхового случая.";
}

export async function resolveCaseAnalysisResult(response) {
  if (response.scenario !== CASE_ANALYSIS) {
    return { type: "skipped" };
  }

  if (response.status === FAILED) {
    return {
      type: "failed",
      requestId: response.request_id,
      message: analysisFailureMessage(response),
    };
  }

  if (response.status === COMPLETED && response.result_id && !response.request_id) {
    return {
      type: "existing",
      resultId: response.result_id,
      result: response.analysis_result || (await getAnalysisResult(response.result_id)),
    };
  }

  if (response.status === COMPLETED && response.result_id) {
    return {
      type: "completed",
      requestId: response.request_id,
      resultId: response.result_id,
      result: await getAnalysisResult(response.result_id),
    };
  }

  if (ASYNC_STATUSES.has(response.status) && response.request_id) {
    const finalStatus = await waitForAnalysis(response.request_id, { getAnalysisRequest });

    if (!finalStatus) {
      return {
        type: "failed",
        requestId: response.request_id,
        message: "Не удалось дождаться завершения анализа. Обновите чат позже.",
      };
    }

    if (finalStatus.status === FAILED) {
      return {
        type: "failed",
        requestId: response.request_id,
        message: analysisFailureMessage(finalStatus),
      };
    }

    if (finalStatus.status === COMPLETED && finalStatus.result_id) {
      return {
        type: "completed",
        requestId: response.request_id,
        resultId: finalStatus.result_id,
        result: await getAnalysisResult(finalStatus.result_id),
      };
    }

    return {
      type: "failed",
      requestId: response.request_id,
      message: "Анализ завершился без идентификатора результата.",
    };
  }

  return { type: "skipped" };
}
