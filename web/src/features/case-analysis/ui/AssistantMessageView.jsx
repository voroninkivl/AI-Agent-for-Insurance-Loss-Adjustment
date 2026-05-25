export function AssistantMessageView({ message, tone = "default", showTitle = true }) {
  if (!message) {
    return null;
  }

  return (
    <section className={`assistant-message ${tone}`} aria-live="polite">
      {showTitle ? <h2>Ответ</h2> : null}
      <p>{message}</p>
    </section>
  );
}
