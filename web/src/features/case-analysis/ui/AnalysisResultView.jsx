import { capitalize } from "../../../entities/analysis/model/analysis-helpers.js";

export function AnalysisResultView({ result }) {
  return (
    <div className="analysis-result-view">
      <section className="answer-section" aria-labelledby="answer-title">
        <h2 id="answer-title">Ответ</h2>
        <p>{result.final_answer.summary}</p>
        <p>{result.final_answer.reasoning}</p>
      </section>

      <section className="questions-section" aria-labelledby="questions-title">
        <h2 id="questions-title">Вопросы</h2>
        <div className="questions-table" role="table" aria-label="Вопросы анализа">
          <div className="questions-row questions-head" role="row">
            <span role="columnheader">Номер</span>
            <span role="columnheader">Вопрос</span>
            <span role="columnheader">Ответ</span>
            <span role="columnheader">Расшифровка ответа</span>
          </div>
          {result.question_results.map((item) => (
            <div className="questions-row" role="row" key={item.code}>
              <span role="cell">{item.order}</span>
              <span role="cell">{item.question}</span>
              <span role="cell">{capitalize(item.answer_label)}</span>
              <span role="cell">{item.explanation}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
