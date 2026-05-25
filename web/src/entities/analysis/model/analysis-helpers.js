import { getAnalysisResult } from "../../../shared/api/analysis.js";

export async function loadAnalysisResultsForMessages(messages) {
  const embeddedEntries = messages
    .map((message) => message.payload?.analysis_result)
    .filter((result) => result?.result_id)
    .map((result) => [result.result_id, result]);

  const embeddedById = Object.fromEntries(embeddedEntries);
  const resultIds = [
    ...new Set(
      messages
        .map((message) => message.payload?.result_id)
        .filter((resultId) => resultId && !embeddedById[resultId]),
    ),
  ];

  const entries = await Promise.all(
    resultIds.map(async (resultId) => {
      try {
        return [resultId, await getAnalysisResult(resultId)];
      } catch {
        return null;
      }
    }),
  );

  return {
    ...embeddedById,
    ...Object.fromEntries(entries.filter(Boolean)),
  };
}

export function capitalize(value) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : "";
}
