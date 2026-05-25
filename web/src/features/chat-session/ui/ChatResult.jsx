import { CASE_ANALYSIS } from "../../../shared/config/scenarios.js";
import { AnalysisResultView } from "../../case-analysis/ui/AnalysisResultView.jsx";
import { AssistantMessageView } from "../../case-analysis/ui/AssistantMessageView.jsx";
import { SearchResultView } from "../../case-analysis/ui/SearchResultView.jsx";
import { ChatTurn } from "./ChatTurn.jsx";

export function ChatResult({
  title,
  scenario,
  analysisResult,
  searchResults,
  assistantMessage,
  messages,
  analysisResultsById,
  errorMessage,
}) {
  return (
    <div className="chat-result">
      <h1 id="workspace-title">{title}</h1>

      {messages.length ? (
        <div className="message-list" aria-live="polite">
          {messages.map((message) => (
            <ChatTurn
              key={message.id}
              message={message}
              fallbackScenario={scenario}
              analysisResultsById={analysisResultsById}
            />
          ))}
        </div>
      ) : null}

      {!messages.length && errorMessage ? <AssistantMessageView tone="error" message={errorMessage} /> : null}

      {!messages.length && !errorMessage && scenario === CASE_ANALYSIS && analysisResult ? <AnalysisResultView result={analysisResult} /> : null}

      {!messages.length && !errorMessage && scenario !== CASE_ANALYSIS && searchResults.length ? (
        <SearchResultView scenario={scenario} searchResults={searchResults} message={assistantMessage} />
      ) : null}

      {!messages.length && !errorMessage && (!analysisResult || scenario !== CASE_ANALYSIS) && !searchResults.length ? (
        <AssistantMessageView message={assistantMessage} />
      ) : null}
    </div>
  );
}
