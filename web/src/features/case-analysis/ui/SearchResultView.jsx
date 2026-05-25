import { CASE_SEARCH, DOCUMENT_SEARCH } from "../../../shared/config/scenarios.js";

export function SearchResultView({ scenario, searchResults, message }) {
  const title = scenario === CASE_SEARCH ? "Похожие страховые случаи" : "Релевантные документы";
  const visibleResults = scenario === CASE_SEARCH || scenario === DOCUMENT_SEARCH ? searchResults.slice(0, 5) : searchResults;

  return (
    <div className="analysis-result-view">
      <section className="answer-section" aria-labelledby="search-answer-title">
        <h2 id="search-answer-title">Ответ</h2>
        <p>{message}</p>
      </section>

      <section className="search-results-section" aria-labelledby="search-results-title">
        <h2 id="search-results-title">{title}</h2>
        <div className="search-results-list">
          {visibleResults.map((item, index) =>
            scenario === CASE_SEARCH ? (
              <CaseSearchPreview item={item} index={index} key={item.source_id} />
            ) : (
              <DocumentSearchPreview item={item} index={index} key={item.source_id} />
            ),
          )}
        </div>
      </section>
    </div>
  );
}

function CaseSearchPreview({ item, index }) {
  const metadata = item.metadata || {};
  const rank = metadata.rank || index + 1;
  const caseNumber = metadata.case_number || metadata.case_id || item.source_id;
  const productLine = [metadata.insurance_product, metadata.scenario || metadata.scenario_type].filter(Boolean).join(" · ");
  const decision = metadata.expected_decision_label || metadata.decision_label;
  const reasons = toList(metadata.similarity_reasons);
  const flags = [...toList(metadata.red_flags), ...toList(metadata.evidence_gaps)].slice(0, 2);

  return (
    <article className="search-result-item">
      <div className="search-result-heading">
        <h3>
          #{rank} {caseNumber}
        </h3>
        <span className="search-result-score">{Math.round((item.score || 0) * 100)}%</span>
      </div>
      <p className="search-result-title">{item.title}</p>
      {productLine ? <p className="search-result-meta">{productLine}</p> : null}
      <div className="search-result-badges">
        {decision ? <span>{decision}</span> : null}
        {metadata.risk_level ? <span>Риск: {metadata.risk_level}</span> : null}
      </div>
      {reasons.length ? <SearchResultDetail label="Ключевое" items={reasons} /> : <p>{item.snippet}</p>}
      <SearchResultDetail label="Красные флаги / пробелы" items={flags.length ? flags : ["отсутствуют"]} />
    </article>
  );
}

function DocumentSearchPreview({ item, index }) {
  const metadata = item.metadata || {};
  const rank = metadata.rank || index + 1;
  const documentId = metadata.document_id || metadata.doc_id || item.source_id;
  const meta = [metadata.document_type || item.source_type, metadata.source, metadata.insurance_type].filter(Boolean).join(" · ");
  const reasons = toList(metadata.similarity_reasons);

  return (
    <article className="search-result-item">
      <div className="search-result-heading">
        <h3>
          #{rank} {documentId}
        </h3>
        <span className="search-result-score">{Math.round((item.score || 0) * 100)}%</span>
      </div>
      <p className="search-result-title">{item.title}</p>
      {meta ? <p className="search-result-meta">{meta}</p> : null}
      <p>{item.snippet}</p>
      {reasons.length ? <SearchResultDetail label="Почему релевантен" items={reasons.slice(0, 2)} /> : null}
    </article>
  );
}

export function DocumentDetailsView({ details, message }) {
  if (!details) {
    return null;
  }

  return (
    <div className="analysis-result-view document-details-view">
      <section className="answer-section" aria-labelledby="document-details-title">
        <h2 id="document-details-title">Ответ</h2>
        {message ? <p>{message}</p> : null}
      </section>

      <section className="search-results-section" aria-labelledby="document-details-name">
        <h2 id="document-details-name">{details.title || "Документ"}</h2>
        <div className="search-result-item">
          <div className="search-result-badges">
            {details.document_id ? <span>{details.document_id}</span> : null}
            {details.document_type ? <span>{details.document_type}</span> : null}
            {details.source ? <span>{details.source}</span> : null}
          </div>
          {details.purpose ? <SearchResultDetail label="Назначение" items={[details.purpose]} /> : null}
          <SearchResultDetail label="Почему релевантен" items={toList(details.relevance)} />
          <SearchResultDetail label="Ключевые положения" items={toList(details.key_provisions)} />
          <SearchResultDetail label="Поддерживает проверки" items={toList(details.supported_checks)} />
          <SearchResultDetail label="Что проверить" items={toList(details.to_verify)} />
          {Array.isArray(details.citations) && details.citations.length ? (
            <SearchResultDetail
              label="Цитаты / ссылки"
              items={details.citations.map((citation) => citation.snippet || citation.source_url || citation.storage_url).filter(Boolean)}
            />
          ) : null}
        </div>
      </section>
    </div>
  );
}

function SearchResultDetail({ label, items }) {
  if (!items.length) {
    return null;
  }

  return (
    <div className="search-result-detail">
      <strong>{label}</strong>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

function toList(value) {
  if (Array.isArray(value)) {
    return value.filter(Boolean);
  }
  if (typeof value === "string" && value.trim()) {
    return value
      .split(";")
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return [];
}
