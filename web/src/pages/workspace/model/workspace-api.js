import { loadAnalysisResultsForMessages } from "../../../entities/analysis/model/analysis-helpers.js";
import { getChat, getChats } from "../../../shared/api/chats.js";
import { getAgentScenarios } from "../../../shared/api/scenarios.js";
import { fallbackScenarios } from "../../../shared/config/scenarios.js";

export async function loadWorkspaceScenarios() {
  const payload = await getAgentScenarios();
  return payload.scenarios.length ? payload.scenarios : fallbackScenarios;
}

export async function loadWorkspaceChats() {
  const payload = await getChats();
  return payload.chats || [];
}

export async function loadChatConversation(chat) {
  const detail = await getChat({ chatId: chat.id });
  const messages = detail.messages || [];
  const lastAssistant = [...messages].reverse().find((message) => message.role === "assistant");
  const analysisResultsById = await loadAnalysisResultsForMessages(messages);
  const lastAnalysisAssistant = [...messages]
    .reverse()
    .find((message) => message.role === "assistant" && (message.payload?.result_id || message.payload?.analysis_result));
  const payload = lastAnalysisAssistant?.payload || {};
  const analysisResult = payload.result_id ? analysisResultsById[payload.result_id] || payload.analysis_result || null : payload.analysis_result || null;

  return {
    messages,
    analysisResultsById,
    analysisResult,
    searchResults: Array.isArray(payload.search_results) ? payload.search_results : [],
    assistantMessage: lastAssistant?.content || chat.last_message || "",
  };
}
