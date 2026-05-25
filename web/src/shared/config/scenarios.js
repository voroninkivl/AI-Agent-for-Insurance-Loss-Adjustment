export const CASE_ANALYSIS = "case_analysis";
export const DOCUMENT_SEARCH = "document_search";
export const CASE_SEARCH = "case_search";

export const fallbackScenarios = [
  {
    scenario: CASE_ANALYSIS,
    display_name: "Анализ страхового случая",
    default_analysis_mode: "PROMPTS_ONLY",
    input_placeholder: "Опишите страховой случай",
  },
  {
    scenario: CASE_SEARCH,
    display_name: "Поиск похожих случаев",
    default_analysis_mode: "RAG_ONLY",
    input_placeholder: "Что именно сравнить по текущему кейсу",
  },
  {
    scenario: DOCUMENT_SEARCH,
    display_name: "Поиск по документам",
    default_analysis_mode: "RAG_ONLY",
    input_placeholder: "Документ, реквизит или фрагмент текста",
  },
];
