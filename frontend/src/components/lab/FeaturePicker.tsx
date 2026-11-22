import type { CatalogFeature } from '../../api/labClient';

const FAMILY_ORDER = ['Ratings', 'Form', 'Schedule', 'Weather', 'Market', 'Availability', 'Other'];

interface FeaturePickerProps {
  id: string;
  features: CatalogFeature[];
  selected: string[];
  max: number;
  invalid: boolean;
  describedBy?: string;
  onToggle: (key: string) => void;
}

/** Catalog features grouped by family. Only the list scrolls; sources and availability are on demand. */
export function FeaturePicker({ id, features, selected, max, invalid, describedBy, onToggle }: FeaturePickerProps) {
  const chosen = new Set(selected);
  const groups = new Map<string, CatalogFeature[]>();
  for (const f of features) {
    const g = groups.get(f.family) ?? [];
    g.push(f);
    groups.set(f.family, g);
  }
  const rank = (f: string) => (FAMILY_ORDER.includes(f) ? FAMILY_ORDER.indexOf(f) : FAMILY_ORDER.length);
  const families = [...groups.keys()].sort((a, b) => rank(a) - rank(b));
  const atLimit = chosen.size >= max;

  return (
    <div>
      <p className="lab-count lab-num" aria-live="polite">
        {chosen.size} of {max} features selected
      </p>
      <div
        id={id}
        className="lab-features"
        tabIndex={-1}
        role="group"
        aria-label="Features"
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
      >
        {features.length === 0 ? <p className="muted">No features are available for this choice.</p> : null}
        {families.map((fam) => (
          <details key={fam} className="lab-family" open>
            <summary className="lab-family__sum">{fam}</summary>
            <ul className="lab-family__list">
              {(groups.get(fam) ?? []).map((f) => {
                const on = chosen.has(f.key);
                return (
                  <li key={f.key} className="lab-feature">
                    <label className="lab-check">
                      <input
                        type="checkbox"
                        checked={on}
                        disabled={!on && atLimit}
                        onChange={() => onToggle(f.key)}
                      />
                      <span>{f.label}</span>
                    </label>
                    <details className="lab-feature__more">
                      <summary>Sources and availability</summary>
                      <p>
                        <span className="muted">Sources: </span>
                        {f.sources.length ? f.sources.join(', ') : 'not listed'}
                      </p>
                      <p>
                        <span className="muted">Available: </span>
                        {f.available_rule}
                      </p>
                      {f.min_season ? (
                        <p className="lab-num">
                          <span className="muted">From season: </span>
                          {f.min_season}
                        </p>
                      ) : null}
                      {f.uses_market ? <p>Uses market data.</p> : null}
                    </details>
                  </li>
                );
              })}
            </ul>
          </details>
        ))}
      </div>
    </div>
  );
}
