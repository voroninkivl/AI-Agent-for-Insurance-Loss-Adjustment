function delay(ms) {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

export async function waitForAnalysis(requestId, { getAnalysisRequest, attempts = 120, intervalMs = 1500 } = {}) {
  if (!requestId || typeof getAnalysisRequest !== "function") {
    return null;
  }

  for (let attempt = 0; attempt < attempts; attempt += 1) {
    await delay(intervalMs);
    const status = await getAnalysisRequest(requestId);

    if (status.status === "COMPLETED" || status.status === "FAILED") {
      return status;
    }
  }

  return null;
}
