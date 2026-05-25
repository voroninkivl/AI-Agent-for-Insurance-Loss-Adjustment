import { useEffect, useRef, useState } from "react";
import { ChevronDown, ClipboardCheck, FileSearch, Search } from "lucide-react";
import { CASE_ANALYSIS, DOCUMENT_SEARCH } from "../../../shared/config/scenarios.js";

export function ScenarioSelect({ value, scenarios, onChange }) {
  const [isOpen, setIsOpen] = useState(false);
  const rootRef = useRef(null);

  useEffect(() => {
    if (!isOpen) {
      return undefined;
    }

    const onPointerDown = (event) => {
      if (!rootRef.current?.contains(event.target)) {
        setIsOpen(false);
      }
    };

    window.addEventListener("pointerdown", onPointerDown);
    return () => window.removeEventListener("pointerdown", onPointerDown);
  }, [isOpen]);

  return (
    <div className="mode-select scenario-select" ref={rootRef}>
      <button
        className="mode-trigger"
        type="button"
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        onClick={() => setIsOpen((current) => !current)}
      >
        <ScenarioIcon scenario={value.scenario} size={18} />
        <span>{value.display_name}</span>
        <ChevronDown size={22} aria-hidden="true" />
      </button>

      {isOpen ? (
        <div className="mode-menu scenario-menu" role="listbox" aria-label="Сценарий работы агента">
          {scenarios.map((scenario) => (
            <button
              className={scenario.scenario === value.scenario ? "mode-option selected" : "mode-option"}
              key={scenario.scenario}
              type="button"
              role="option"
              data-scenario={scenario.scenario}
              aria-selected={scenario.scenario === value.scenario}
              onClick={() => {
                onChange(scenario);
                setIsOpen(false);
              }}
            >
              <ScenarioIcon scenario={scenario.scenario} size={18} />
              <span>{scenario.display_name}</span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function ScenarioIcon({ scenario, size }) {
  if (scenario === CASE_ANALYSIS) {
    return <ClipboardCheck size={size} aria-hidden="true" />;
  }
  if (scenario === DOCUMENT_SEARCH) {
    return <FileSearch size={size} aria-hidden="true" />;
  }
  return <Search size={size} aria-hidden="true" />;
}
