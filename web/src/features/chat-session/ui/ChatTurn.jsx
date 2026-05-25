import { AnalysisResultView } from "../../case-analysis/ui/AnalysisResultView.jsx";
import { AssistantMessageView } from "../../case-analysis/ui/AssistantMessageView.jsx";
import { DocumentDetailsView, SearchResultView } from "../../case-analysis/ui/SearchResultView.jsx";

const TITLELESS_ASSISTANT_MESSAGE_CLASSES = new Set(["DUPLICATE_CASE_INPUT"]);

export function ChatTurn({ message, fallbackScenario, analysisResultsById }) {
  const payload = message.payload || {};

  if (message.role === "user") {
    return (
      <article className="chat-turn user">
        <p>{message.content}</p>
      </article>
    );
  }

  const result = payload.result_id ? analysisResultsById[payload.result_id] || payload.analysis_result : payload.analysis_result || null;
  const inlineResult = !result ? payload.inline_analysis_result || null : null;
  const scenario = payload.scenario || fallbackScenario;
  const showAssistantTitle = !TITLELESS_ASSISTANT_MESSAGE_CLASSES.has(payload.message_class);
  const documentDetails = !result && payload.message_class === "REFERENCED_DOCUMENT_DETAILS" ? payload.document_details : null;

  return (
    <article className={`chat-turn assistant ${payload.pending ? "pending" : ""} ${payload.error ? "error" : ""}`}>
      {result ? <AnalysisResultView result={result} /> : null}
      {documentDetails ? <DocumentDetailsView details={documentDetails} message={message.content} /> : null}
      {!result && Array.isArray(payload.search_results) && payload.search_results.length ? (
        <SearchResultView scenario={scenario} searchResults={payload.search_results} message={message.content} />
      ) : null}
      {!result && !documentDetails && (!Array.isArray(payload.search_results) || !payload.search_results.length) ? (
        <AssistantMessageView tone={payload.error ? "error" : "default"} message={message.content} showTitle={showAssistantTitle} />
      ) : null}
      {inlineResult ? <AnalysisResultView result={inlineResult} /> : null}
    </article>
  );
}
