import { apiRequest } from "./client.js";

export function getChats() {
  return apiRequest("/api/v1/chats");
}

export function getChat({ chatId }) {
  return apiRequest(`/api/v1/chats/${encodeURIComponent(chatId)}`);
}
