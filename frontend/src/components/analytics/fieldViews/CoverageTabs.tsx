import './coverage.css';
import type { CoverageTab } from '../passRush/coverageModel';

interface Props {
  tabs: CoverageTab[];
  selected: string;
  onSelect: (id: string) => void;
  ariaLabel?: string;
}

/** Presentational coverage tab row. No data access. */
export function CoverageTabs({ tabs, selected, onSelect, ariaLabel = 'Coverage' }: Props) {
  return (
    <div className="cov-tabs" role="group" aria-label={ariaLabel}>
      {tabs.map((t) => {
        const on = t.id === selected;
        return (
          <button
            key={t.id}
            type="button"
            className={`cov-tab${on ? ' cov-tab--on' : ''}`}
            aria-pressed={on}
            onClick={() => {
              if (!on) onSelect(t.id);
            }}
          >
            <span className="cov-tab-name">{t.label}</span>
            {t.usageText != null ? <span className="cov-tab-usage num">{t.usageText}</span> : null}
          </button>
        );
      })}
    </div>
  );
}
