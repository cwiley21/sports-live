import { useRef, type KeyboardEvent } from 'react';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsHub.css';
import '../../styles/AnalyticsSections.css';

export interface SectionTab<T extends string> {
  id: T;
  label: string;
}

interface AxSectionTabsProps<T extends string> {
  tabs: SectionTab<T>[];
  active: T;
  onChange: (id: T) => void;
  idPrefix: string;
}

export const tabId = (prefix: string, id: string) => `${prefix}-tab-${id}`;
export const panelId = (prefix: string, id: string) => `${prefix}-panel-${id}`;

/** ARIA tabs (automatic activation): arrows move and select, Home/End jump. */
export function AxSectionTabs<T extends string>({ tabs, active, onChange, idPrefix }: AxSectionTabsProps<T>) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});

  const go = (idx: number) => {
    const t = tabs[(idx + tabs.length) % tabs.length];
    onChange(t.id);
    refs.current[t.id]?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    if (e.key === 'ArrowRight') go(idx + 1);
    else if (e.key === 'ArrowLeft') go(idx - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(tabs.length - 1);
    else return;
    e.preventDefault();
  };

  return (
    <div className="ax-hub hub-tabs-wrap">
      <div className="ax-toggle hub-tabs" role="tablist" aria-label="Analytics sections">
        {tabs.map((t, i) => {
          const selected = t.id === active;
          return (
            <button
              key={t.id}
              ref={(el) => {
                refs.current[t.id] = el;
              }}
              type="button"
              role="tab"
              id={tabId(idPrefix, t.id)}
              aria-selected={selected}
              aria-controls={panelId(idPrefix, t.id)}
              tabIndex={selected ? 0 : -1}
              className={`ax-toggle__btn hub-tab${selected ? ' is-selected' : ''}`}
              onClick={() => onChange(t.id)}
              onKeyDown={(e) => onKeyDown(e, i)}
            >
              {t.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}
