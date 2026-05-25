export function buildVisibleUserMessage(message, attachments = []) {
  const text = message.trim() || "Проанализируй прикрепленный документ";
  if (!attachments.length) {
    return text;
  }
  return `${text}\n\nПрикреплено: ${attachments.map((item) => item.filename).join(", ")}`;
}

export function findScenarioByCode(scenarios, scenarioCode, fallbackScenario) {
  return scenarios.find((item) => item.scenario === scenarioCode) || fallbackScenario;
}
