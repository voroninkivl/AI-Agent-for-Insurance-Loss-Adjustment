import { apiRequest } from "./client.js";

export function getAgentScenarios() {
  return apiRequest("/api/v1/agent/scenarios");
}

export function runAgentScenario({ scenario, message, assistantCode, chatId, attachments = [] }) {
  return apiRequest("/api/v1/agent/scenario-runs", {
    method: "POST",
    body: JSON.stringify({
      scenario,
      message,
      assistant_code: assistantCode,
      chat_id: chatId,
      attachments,
    }),
  });
}
