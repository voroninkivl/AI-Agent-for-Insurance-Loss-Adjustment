const ACTIVE_CHAT_STORAGE_PREFIX = "loss-adjustment-analyzer.active-chat";

function activeChatStorageKey(userId) {
  return `${ACTIVE_CHAT_STORAGE_PREFIX}.${userId}`;
}

export function readStoredActiveChatId(userId) {
  try {
    return window.localStorage.getItem(activeChatStorageKey(userId));
  } catch {
    return null;
  }
}

export function persistActiveChatId(userId, chatId) {
  try {
    const key = activeChatStorageKey(userId);
    if (!chatId) {
      window.localStorage.removeItem(key);
      return;
    }
    window.localStorage.setItem(key, chatId);
  } catch {
    // ignore storage failures
  }
}

export function clearStoredActiveChatId(userId) {
  persistActiveChatId(userId, null);
}
