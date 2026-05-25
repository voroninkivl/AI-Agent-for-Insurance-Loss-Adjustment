import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { persistActiveChatId, readStoredActiveChatId } from "../../../entities/chat/model/active-chat-storage.js";
import { titleForDraft } from "../../../entities/chat/model/chat-helpers.js";
import { createLocalMessage } from "../../../entities/message/model/message-helpers.js";
import { runAgentScenario } from "../../../shared/api/scenarios.js";
import { uploadDocument } from "../../../shared/api/uploads.js";
import { CASE_ANALYSIS, fallbackScenarios } from "../../../shared/config/scenarios.js";
import { resolveCaseAnalysisResult } from "./workspace-analysis.js";
import { loadChatConversation, loadWorkspaceChats, loadWorkspaceScenarios } from "./workspace-api.js";
import { buildVisibleUserMessage, findScenarioByCode } from "./workspace-helpers.js";

const ANALYSIS_DONE_MESSAGE = "Анализ страхового случая выполнен.";

function updateAnalysisMessage(messages, { content, pendingAssistantId, requestId, resultId, status, error = false }) {
  let wasUpdated = false;
  const nextMessages = messages.map((message) => {
    const payload = message.payload || {};
    const matchesRequest = requestId && payload.request_id === requestId;
    const matchesPending = pendingAssistantId && message.id === pendingAssistantId;
    if (message.role !== "assistant" || (!matchesRequest && !matchesPending)) {
      return message;
    }

    wasUpdated = true;
    return {
      ...message,
      content,
      payload: {
        ...payload,
        scenario: payload.scenario || CASE_ANALYSIS,
        ...(requestId ? { request_id: requestId } : {}),
        ...(resultId ? { result_id: resultId } : {}),
        status,
        pending: false,
        error,
      },
    };
  });

  if (wasUpdated) {
    return nextMessages;
  }

  return [
    ...nextMessages,
    createLocalMessage("assistant", content, {
      scenario: CASE_ANALYSIS,
      ...(requestId ? { request_id: requestId } : {}),
      ...(resultId ? { result_id: resultId } : {}),
      status,
      pending: false,
      error,
    }),
  ];
}

function attachInlineAnalysisToLatestAssistant(messages, { pendingAssistantId, resultId, result }) {
  const targetIndex = [...messages]
    .reverse()
    .findIndex((message) => {
      if (message.role !== "assistant") {
        return false;
      }
      if (pendingAssistantId && message.id === pendingAssistantId) {
        return true;
      }
      const payload = message.payload || {};
      return payload.message_class === "DUPLICATE_CASE_INPUT" || payload.message_class === "EXISTING_CASE_ANALYSIS";
    });
  if (targetIndex < 0) {
    return messages;
  }

  const index = messages.length - 1 - targetIndex;
  return messages.map((message, currentIndex) => {
    if (currentIndex !== index) {
      return message;
    }
    return {
      ...message,
      payload: {
        ...(message.payload || {}),
        inline_result_id: resultId,
        inline_analysis_result: result,
        pending: false,
      },
    };
  });
}

export function useWorkspacePage({ user }) {
  const [inputValue, setInputValue] = useState("");
  const [attachments, setAttachments] = useState([]);
  const [isUploadingAttachment, setIsUploadingAttachment] = useState(false);
  const [isProfileOpen, setIsProfileOpen] = useState(false);
  const [scenarios, setScenarios] = useState(fallbackScenarios);
  const [selectedScenario, setSelectedScenario] = useState(fallbackScenarios[0]);
  const [chats, setChats] = useState([]);
  const [activeChatId, setActiveChatId] = useState(null);
  const [activeTitle, setActiveTitle] = useState("");
  const [activeScenario, setActiveScenario] = useState(null);
  const [activeAssistantCode, setActiveAssistantCode] = useState(user.default_assistant_code);
  const [analysisResult, setAnalysisResult] = useState(null);
  const [searchResults, setSearchResults] = useState([]);
  const [assistantMessage, setAssistantMessage] = useState("");
  const [chatMessages, setChatMessages] = useState([]);
  const [analysisResultsById, setAnalysisResultsById] = useState({});
  const [errorMessage, setErrorMessage] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const chatViewportRef = useRef(null);
  const hasRestoredActiveChatRef = useRef(false);
  const scenariosRef = useRef(fallbackScenarios);

  const loadUserChats = useCallback(async () => {
    try {
      const nextChats = await loadWorkspaceChats();
      setChats(nextChats);
      return nextChats;
    } catch {
      setChats([]);
      return [];
    }
  }, []);

  const resetChat = useCallback(() => {
    setInputValue("");
    setAttachments([]);
    setActiveChatId(null);
    setActiveTitle("");
    setActiveScenario(null);
    setActiveAssistantCode(user.default_assistant_code);
    setAnalysisResult(null);
    setSearchResults([]);
    setAssistantMessage("");
    setChatMessages([]);
    setAnalysisResultsById({});
    setErrorMessage("");
  }, [user.default_assistant_code]);

  const openChat = useCallback(
    async (chat) => {
      setErrorMessage("");
      setInputValue("");
      setAttachments([]);
      setActiveChatId(chat.id);
      setActiveTitle(chat.title);
      setActiveScenario(chat.scenario);
      setActiveAssistantCode(chat.assistant_code || user.default_assistant_code);
      setSelectedScenario(findScenarioByCode(scenariosRef.current, chat.scenario, fallbackScenarios[0]));
      setAnalysisResult(null);
      setSearchResults([]);
      setAssistantMessage(chat.last_message || "");
      setChatMessages([]);
      setAnalysisResultsById({});

      try {
        const conversation = await loadChatConversation(chat);
        setChatMessages(conversation.messages);
        setAnalysisResultsById(conversation.analysisResultsById);
        setAssistantMessage(conversation.assistantMessage);
        setAnalysisResult(conversation.analysisResult);
        setSearchResults(conversation.searchResults);
        return true;
      } catch (requestError) {
        setErrorMessage(`Не удалось открыть чат: ${requestError.message}`);
        return false;
      }
    },
    [user.default_assistant_code],
  );

  useEffect(() => {
    let isCancelled = false;
    hasRestoredActiveChatRef.current = false;

    loadWorkspaceScenarios()
      .then((nextScenarios) => {
        if (isCancelled) {
          return;
        }
        scenariosRef.current = nextScenarios;
        setScenarios(nextScenarios);
        setSelectedScenario((current) => findScenarioByCode(nextScenarios, current.scenario, nextScenarios[0]));
      })
      .catch(() => {
        if (!isCancelled) {
          scenariosRef.current = fallbackScenarios;
          setScenarios(fallbackScenarios);
        }
      });

    loadUserChats().then(async (nextChats) => {
      if (isCancelled) {
        return;
      }

      const storedChatId = readStoredActiveChatId(user.id);
      if (!storedChatId) {
        hasRestoredActiveChatRef.current = true;
        return;
      }

      const storedChat = nextChats.find((chat) => chat.id === storedChatId) || { id: storedChatId };
      const wasOpened = await openChat(storedChat);
      if (!wasOpened) {
        persistActiveChatId(user.id, null);
      }
      hasRestoredActiveChatRef.current = true;
    });

    return () => {
      isCancelled = true;
    };
  }, [loadUserChats, openChat, user.id]);

  useEffect(() => {
    if (!hasRestoredActiveChatRef.current) {
      return;
    }
    persistActiveChatId(user.id, activeChatId);
  }, [activeChatId, user.id]);

  const submitAgentMessage = useCallback(async () => {
    const normalized = inputValue.trim();
    if ((!normalized && !attachments.length) || isSubmitting || isUploadingAttachment) {
      return;
    }
    const currentAttachments = attachments;
    const visibleMessage = buildVisibleUserMessage(normalized, currentAttachments);
    const outboundMessage = normalized || "Проанализируй прикрепленный документ";

    setIsSubmitting(true);
    setErrorMessage("");
    setAssistantMessage("Обрабатываю запрос...");
    if (selectedScenario.scenario !== CASE_ANALYSIS) {
      setAnalysisResult(null);
    }
    setSearchResults([]);
    setActiveScenario(selectedScenario.scenario);
    setInputValue("");
    setAttachments([]);
    const pendingAssistantId = `pending-${Date.now()}`;
    setChatMessages((current) => [
      ...current,
      createLocalMessage("user", visibleMessage, { attachments: currentAttachments }),
      createLocalMessage("assistant", "Обрабатываю запрос...", { pending: true }, pendingAssistantId),
    ]);

    let submittedRequestId = null;
    try {
      const response = await runAgentScenario({
        scenario: selectedScenario.scenario,
        message: outboundMessage,
        assistantCode: activeAssistantCode || user.default_assistant_code,
        chatId: activeChatId,
        attachments: currentAttachments,
      });
      submittedRequestId = response.request_id || null;

      setAssistantMessage(response.assistant_message || response.message);

      if (response.chat) {
        setActiveChatId(response.chat.id);
        setActiveTitle(response.chat.title);
        setActiveAssistantCode(response.chat.assistant_code || activeAssistantCode || user.default_assistant_code);
        await loadUserChats();
        const conversation = await loadChatConversation(response.chat);
        setChatMessages(conversation.messages);
        setAnalysisResultsById(conversation.analysisResultsById);
        setAnalysisResult(conversation.analysisResult);
        setSearchResults(conversation.searchResults);
        setAssistantMessage(conversation.assistantMessage);
      } else if (!activeTitle && response.status !== "FAILED") {
        setActiveTitle(titleForDraft(selectedScenario.scenario, visibleMessage));
      } else {
        setChatMessages((current) =>
          current.map((message) =>
            message.id === pendingAssistantId
              ? {
                  ...message,
                  content: response.assistant_message || response.message,
                  payload: { status: response.status, scenario: response.scenario },
                }
              : message,
          ),
        );
      }

      if (response.scenario === CASE_ANALYSIS) {
        const analysisOutcome = await resolveCaseAnalysisResult(response);
        if (analysisOutcome.type === "completed") {
          setAssistantMessage(ANALYSIS_DONE_MESSAGE);
          setAnalysisResult(analysisOutcome.result);
          setAnalysisResultsById((current) => ({ ...current, [analysisOutcome.resultId]: analysisOutcome.result }));
          setChatMessages((current) =>
            updateAnalysisMessage(current, {
              content: ANALYSIS_DONE_MESSAGE,
              pendingAssistantId,
              requestId: analysisOutcome.requestId,
              resultId: analysisOutcome.resultId,
              status: "COMPLETED",
            }),
          );
        }
        if (analysisOutcome.type === "existing") {
          setAnalysisResult(analysisOutcome.result);
          setAnalysisResultsById((current) => ({ ...current, [analysisOutcome.resultId]: analysisOutcome.result }));
          setChatMessages((current) =>
            attachInlineAnalysisToLatestAssistant(current, {
              pendingAssistantId,
              resultId: analysisOutcome.resultId,
              result: analysisOutcome.result,
            }),
          );
        }
        if (analysisOutcome.type === "failed") {
          setAssistantMessage("");
          setErrorMessage(analysisOutcome.message);
          setChatMessages((current) =>
            updateAnalysisMessage(current, {
              content: analysisOutcome.message,
              pendingAssistantId,
              requestId: analysisOutcome.requestId,
              status: "FAILED",
              error: true,
            }),
          );
        }
      } else {
        setSearchResults(response.search_results || []);
      }
    } catch (requestError) {
      setAssistantMessage("");
      const message = `Ошибка API: ${requestError.message}`;
      setErrorMessage(message);
      setChatMessages((current) =>
        updateAnalysisMessage(current, {
          content: message,
          pendingAssistantId,
          requestId: submittedRequestId,
          status: "FAILED",
          error: true,
        }),
      );
    } finally {
      setIsSubmitting(false);
    }
  }, [
    activeAssistantCode,
    activeChatId,
    activeTitle,
    attachments,
    inputValue,
    isSubmitting,
    isUploadingAttachment,
    loadUserChats,
    selectedScenario.scenario,
    user.default_assistant_code,
  ]);

  const handleAttachmentUpload = useCallback(
    async (file) => {
      if (!file || isUploadingAttachment) {
        return;
      }

      setIsUploadingAttachment(true);
      setErrorMessage("");
      try {
        const uploaded = await uploadDocument({ file });
        setAttachments((current) => [...current, uploaded]);
      } catch (requestError) {
        setErrorMessage(`Не удалось загрузить документ: ${requestError.message}`);
      } finally {
        setIsUploadingAttachment(false);
      }
    },
    [isUploadingAttachment],
  );

  const removeAttachment = useCallback((objectKey) => {
    setAttachments((current) => current.filter((item) => item.object_key !== objectKey));
  }, []);

  const openProfile = useCallback(() => setIsProfileOpen(true), []);
  const closeProfile = useCallback(() => setIsProfileOpen(false), []);

  const hasStarted = Boolean(activeScenario || activeTitle || assistantMessage || errorMessage || chatMessages.length);
  const title = hasStarted ? activeTitle || "Новый чат" : `Опишите страховой случай, ${user.display_name}`;

  useEffect(() => {
    if (!hasStarted || !chatViewportRef.current) {
      return;
    }

    chatViewportRef.current.scrollTo({
      top: chatViewportRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [analysisResult, chatMessages.length, errorMessage, hasStarted, searchResults.length]);

  const composerProps = useMemo(
    () => ({
      inputValue,
      selectedScenario,
      scenarios,
      attachments,
      onInputChange: setInputValue,
      onAttachmentUpload: handleAttachmentUpload,
      onAttachmentRemove: removeAttachment,
      onScenarioChange: setSelectedScenario,
      onSubmit: submitAgentMessage,
      isSubmitting,
      isUploadingAttachment,
    }),
    [
      attachments,
      handleAttachmentUpload,
      inputValue,
      isSubmitting,
      isUploadingAttachment,
      removeAttachment,
      scenarios,
      selectedScenario,
      submitAgentMessage,
    ],
  );

  return {
    chatViewportRef,
    chats,
    activeChatId,
    activeScenario,
    analysisResult,
    searchResults,
    assistantMessage,
    chatMessages,
    analysisResultsById,
    errorMessage,
    hasStarted,
    title,
    isProfileOpen,
    composerProps,
    resetChat,
    openChat,
    openProfile,
    closeProfile,
  };
}
