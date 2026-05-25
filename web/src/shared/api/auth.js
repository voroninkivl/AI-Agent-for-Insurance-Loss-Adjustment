import { apiRequest, clearAccessToken, setAccessToken } from "./client.js";

export async function login({ username, password }) {
  const payload = await apiRequest("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  setAccessToken(payload.access_token);
  return payload;
}

export function getCurrentUser() {
  return apiRequest("/api/v1/auth/me");
}

export function logout() {
  clearAccessToken();
}
