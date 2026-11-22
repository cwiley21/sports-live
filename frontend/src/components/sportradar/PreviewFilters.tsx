import { useEffect, useState } from 'react';
import type { MetricOption, SeasonOption } from '../../api/sportradarPreview';

export interface PreviewFilterValue {
  period_key: string | undefined;
  entity_type: 'team' | 'player';
  metric_key: string | undefined;
  q: string;
}

export interface PreviewFiltersProps {
  seasonOptions: SeasonOption[];
  metricOptions: MetricOption[];
  value: PreviewFilterValue;
  onChange: (next: PreviewFilterValue) => void;
  onRefresh: () => void;
  refreshing: boolean;
}

export function PreviewFilters({
  seasonOptions,
  metricOptions,
  value,
  onChange,
  onRefresh,
  refreshing,
}: PreviewFiltersProps) {
  const [qDraft, setQDraft] = useState(value.q);
  useEffect(() => setQDraft(value.q), [value.q]);

  useEffect(() => {
    if (qDraft === value.q) return;
    const t = setTimeout(() => onChange({ ...value, q: qDraft }), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qDraft]);

  const metrics = metricOptions.filter((m) => m.entity_type === value.entity_type);

  return (
    <div className="admin-filters">
      <div className="admin-field">
        <label htmlFor="sr-season">Season</label>
        <select
          id="sr-season"
          className="admin-select"
          value={value.period_key ?? ''}
          onChange={(e) => onChange({ ...value, period_key: e.target.value || undefined })}
        >
          {seasonOptions.map((s) => (
            <option key={s.period_key} value={s.period_key}>
              {s.label}
            </option>
          ))}
        </select>
      </div>
      <div className="admin-field">
        <label htmlFor="sr-entity">Entity</label>
        <select
          id="sr-entity"
          className="admin-select"
          value={value.entity_type}
          onChange={(e) => {
            const entity_type = e.target.value as 'team' | 'player';
            const first = metricOptions.find((m) => m.entity_type === entity_type);
            onChange({ ...value, entity_type, metric_key: first?.metric_key, q: '' });
          }}
        >
          <option value="team">Teams</option>
          <option value="player">Players</option>
        </select>
      </div>
      <div className="admin-field">
        <label htmlFor="sr-metric">Metric</label>
        <select
          id="sr-metric"
          className="admin-select"
          value={value.metric_key ?? ''}
          onChange={(e) => onChange({ ...value, metric_key: e.target.value || undefined })}
        >
          {metrics.map((m) => (
            <option key={m.metric_key} value={m.metric_key}>
              {m.label}
            </option>
          ))}
        </select>
      </div>
      {value.entity_type === 'player' ? (
        <div className="admin-field">
          <label htmlFor="sr-q">Player name</label>
          <input
            id="sr-q"
            type="search"
            className="admin-input"
            value={qDraft}
            onChange={(e) => setQDraft(e.target.value)}
          />
        </div>
      ) : null}
      <button
        type="button"
        className="admin-btn admin-btn--link"
        style={{ marginLeft: 'auto' }}
        onClick={onRefresh}
        disabled={refreshing}
      >
        {refreshing ? 'Refreshing...' : 'Refresh status'}
      </button>
    </div>
  );
}
