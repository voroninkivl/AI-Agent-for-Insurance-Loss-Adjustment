import { apiFormRequest } from "./client.js";

export function uploadDocument({ file }) {
  const formData = new FormData();
  formData.append("file", file);
  return apiFormRequest("/api/v1/uploads/documents", formData);
}

export function uploadProfilePhoto({ file }) {
  const formData = new FormData();
  formData.append("file", file);
  return apiFormRequest("/api/v1/users/me/profile-photo", formData);
}
