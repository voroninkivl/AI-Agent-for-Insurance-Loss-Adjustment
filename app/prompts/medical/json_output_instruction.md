Сформируй JSON с полями:
- final_answer: decision, summary, reasoning, confidence, human_review_required
- question_results: массив объектов с полями order, code, question, answer, explanation
- citations: массив объектов, если во входе был retrieved context и есть релевантные ссылки на него

Допустимые значения answer:
YES, NO, INSUFFICIENT_DATA, NOT_APPLICABLE

Допустимые значения decision:
APPROVED, DENIED, REQUEST_MORE_INFO, ESCALATE

Правила формирования результата:
1. Решение в final_answer должно основываться прежде всего на доменных правилах prompt assets по медицинскому страхованию, а не только на списке runtime-вопросов.
2. Если кейс выглядит потенциально обоснованным, но не хватает программы, направления, счета, полиса, медицинских документов или иных ключевых данных, предпочитай REQUEST_MORE_INFO.
3. Для сложных медицинских, правовых и экспертных споров предпочитай ESCALATE.
4. Не выводи текст вне JSON.
