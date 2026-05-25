import { apiRequest } from "./client.js";

export function getAssistants() {
  return apiRequest("/api/v1/assistants");
}

export function createAnalysisRequest({ assistantCode, analysisMode, description }) {
  return apiRequest("/api/v1/analysis-requests", {
    method: "POST",
    body: JSON.stringify({
      assistant_code: assistantCode,
      analysis_mode: analysisMode,
      case: {
        description,
      },
    }),
  });
}

export function getAnalysisRequest(requestId) {
  return apiRequest(`/api/v1/analysis-requests/${requestId}`);
}

export function getAnalysisResult(resultId) {
  return apiRequest(`/api/v1/analysis-results/${resultId}`);
}
