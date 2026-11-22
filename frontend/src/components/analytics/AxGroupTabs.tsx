import { useRef } from 'react';
import type { KeyboardEvent } from 'react';
import '../../styles/Analytics.css';

export interface AxGroupTab {
  id: string;
  long: string;
  short: string;
  count: number;
}

interface AxGroupTabsProps {
  label: string;
  tabs: AxGroupTab[];
  active: string;
  onChange: (id: string) => void;
  /** Id of the shared tabpanel element. */
  panelId: string;
}

/** ARIA tabs (automatic activation, roving tabindex). */
export function AxGroupTabs({ label, tabs, active, onChange, panelId }: AxGroupTabsProps) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});

  const go = (i: number) => {
    const next = tabs[(i + tabs.length) % tabs.length];
    if (!next) return;
    onChange(next.id);
    refs.current[next.id]?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    switch (e.key) {
      case 'ArrowRight':
        e.preventDefault();
        go(i + 1);
        break;
      case 'ArrowLeft':
        e.preventDefault();
        go(i - 1);
        break;
      case 'Home':
        e.preventDefault();
        go(0);
        break;
      case 'End':
        e.preventDefault();
        go(tabs.length - 1);
        break;
      default:
    }
  };

  return (
    <div role="tablist" aria-label={label} className="tabs ax-tabs">
      {tabs.map((t, i) => (
        <button
          key={t.id}
          ref={(el) => {
            refs.current[t.id] = el;
          }}
          type="button"
          role="tab"
          id={`ax-tab-${t.id}`}
          aria-selected={active === t.id}
          aria-controls={panelId}
          tabIndex={active === t.id ? 0 : -1}
          className={`tab${active === t.id ? ' active' : ''}`}
          aria-label={`${t.long}, ${t.count} ${t.count === 1 ? 'metric' : 'metrics'}`}
          onClick={() => onChange(t.id)}
          onKeyDown={(e) => onKeyDown(e, i)}
        >
          <span className="ax-tab__long">{t.long}</span>
          <span className="ax-tab__short">{t.short}</span>
        </button>
      ))}
    </div>
  );
}
