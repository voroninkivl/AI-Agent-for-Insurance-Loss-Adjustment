import { useEffect, useRef } from "react";
import { ArrowUp, FileText, Paperclip, Upload, X } from "lucide-react";
import { ScenarioSelect } from "./ScenarioSelect.jsx";

export function AgentComposer({
  inputValue,
  selectedScenario,
  scenarios,
  attachments = [],
  onInputChange,
  onAttachmentUpload,
  onAttachmentRemove,
  onScenarioChange,
  onSubmit,
  isSubmitting,
  isUploadingAttachment = false,
  compact = false,
}) {
  const textareaRef = useRef(null);
  const fileInputRef = useRef(null);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) {
      return;
    }
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 250)}px`;
  }, [inputValue]);

  return (
    <form
      className={compact ? "case-panel compact" : "case-panel"}
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <div className="case-input-row">
        <input
          ref={fileInputRef}
          type="file"
          accept=".txt,.md,.csv,.tsv,.json,.xml,.html,.htm,.log,.rtf,.yaml,.yml,.pdf,.docx,text/*,application/pdf,application/json,application/xml"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) {
              onAttachmentUpload?.(file);
            }
            event.target.value = "";
          }}
          hidden
        />
        <button
          className="icon-button ghost"
          type="button"
          aria-label="Прикрепить файл"
          onClick={() => fileInputRef.current?.click()}
          disabled={isSubmitting || isUploadingAttachment}
        >
          <Paperclip size={25} />
        </button>
        <textarea
          ref={textareaRef}
          aria-label={selectedScenario.input_placeholder}
          value={inputValue}
          onChange={(event) => onInputChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.nativeEvent?.isComposing) {
              return;
            }
            if (event.key === "Enter" && !event.shiftKey) {
              const hasContent = Boolean(inputValue.trim() || attachments.length);
              if (!isSubmitting && !isUploadingAttachment && hasContent) {
                event.preventDefault();
                onSubmit();
              }
            }
          }}
          placeholder={compact ? "Дополнить текущий страховой случай" : selectedScenario.input_placeholder}
        />
        <button
          className="icon-button send"
          type="submit"
          aria-label="Отправить"
          disabled={isSubmitting || isUploadingAttachment || (!inputValue.trim() && !attachments.length)}
        >
          <ArrowUp size={24} />
        </button>
      </div>

      {attachments.length || isUploadingAttachment ? (
        <div className="attachment-list" aria-live="polite">
          {attachments.map((attachment) => (
            <span className="attachment-chip" key={attachment.object_key}>
              <FileText size={16} aria-hidden="true" />
              <span>{attachment.filename}</span>
              <button type="button" onClick={() => onAttachmentRemove?.(attachment.object_key)} aria-label={`Убрать ${attachment.filename}`}>
                <X size={14} />
              </button>
            </span>
          ))}
          {isUploadingAttachment ? (
            <span className="attachment-chip muted">
              <Upload size={16} aria-hidden="true" />
              <span>Загружаю документ</span>
            </span>
          ) : null}
        </div>
      ) : null}

      <div className="case-actions-row">
        <ScenarioSelect value={selectedScenario} scenarios={scenarios} onChange={onScenarioChange} />
      </div>
    </form>
  );
}
