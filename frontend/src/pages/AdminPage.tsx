import { useRef } from 'react';
import type { KeyboardEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import '../styles/Admin.css';
import { IdReviewPanel } from '../components/admin/IdReviewPanel';
import { ModelPublishingPanel } from '../components/admin/ModelPublishingPanel';
import { MismatchPanel } from '../components/admin/MismatchPanel';
import { ProviderHealthPanel } from '../components/admin/ProviderHealthPanel';
import { RolesPanel } from '../components/admin/RolesPanel';

const TABS = [
  { id: 'ids', label: 'ID review' },
  { id: 'mismatches', label: 'Mismatches' },
  { id: 'providers', label: 'Provider health' },
  { id: 'roles', label: 'Roles' },
  { id: 'publishing', label: 'Model publishing' },
] as const;

type PanelId = (typeof TABS)[number]['id'];

function parsePanel(v: string | null): PanelId {
  return TABS.find((t) => t.id === v)?.id ?? 'ids';
}

function ActivePanel({ panel }: { panel: PanelId }) {
  if (panel === 'mismatches') return <MismatchPanel />;
  if (panel === 'providers') return <ProviderHealthPanel />;
  if (panel === 'roles') return <RolesPanel />;
  if (panel === 'publishing') return <ModelPublishingPanel />;
  return <IdReviewPanel />;
}

export function AdminPage() {
  const [sp, setSp] = useSearchParams();
  const panel = parsePanel(sp.get('panel'));
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  const select = (id: PanelId) => {
    if (id === panel) return;
    // Clear the previous panel's params; only `panel` survives a tab switch.
    setSp(id === 'ids' ? {} : { panel: id });
  };

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    const i = TABS.findIndex((t) => t.id === panel);
    let next = -1;
    if (e.key === 'ArrowRight') next = (i + 1) % TABS.length;
    else if (e.key === 'ArrowLeft') next = (i - 1 + TABS.length) % TABS.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = TABS.length - 1;
    if (next < 0) return;
    e.preventDefault();
    const id = TABS[next].id;
    select(id);
    tabRefs.current[id]?.focus();
  };

  return (
    <main className="admin-page">
      <h1 className="admin-title">Admin</h1>
      <p className="admin-intro">
        Review data links, settlement mismatches, provider health, user roles and model publishing.
      </p>
      <div role="tablist" aria-label="Admin sections" className="admin-tabs">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`admin-tab-${t.id}`}
            aria-selected={t.id === panel}
            aria-controls={`admin-panel-${t.id}`}
            tabIndex={t.id === panel ? 0 : -1}
            className="admin-tab"
            ref={(el) => {
              tabRefs.current[t.id] = el;
            }}
            onClick={() => select(t.id)}
            onKeyDown={onKeyDown}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`admin-panel-${panel}`}
        aria-labelledby={`admin-tab-${panel}`}
      >
        <ActivePanel panel={panel} />
      </div>
    </main>
  );
}
