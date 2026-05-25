import { CASE_ANALYSIS, CASE_SEARCH } from "../../../shared/config/scenarios.js";
import { API_BASE_URL } from "../../../shared/api/client.js";

export function titleForDraft(scenario, value) {
  if (scenario === CASE_ANALYSIS) {
    const compact = value.trim().replace(/\s+/g, " ");
    return `Страховой случай: ${compact.slice(0, 42)}${compact.length > 42 ? "..." : ""}`;
  }
  if (scenario === CASE_SEARCH) {
    return "Поиск похожих случаев";
  }
  return "Поиск по документам";
}

export function formatDepartment(code) {
  if (code === "medical_claims") {
    return "медицинское страхование";
  }
  if (code === "auto_claims") {
    return "автострахование";
  }
  return code || "";
}

export function profilePhotoSrc(user) {
  if (!user?.profile_photo_url) {
    return "";
  }
  if (/^https?:\/\//.test(user.profile_photo_url)) {
    return user.profile_photo_url;
  }
  return `${API_BASE_URL}${user.profile_photo_url}`;
}
