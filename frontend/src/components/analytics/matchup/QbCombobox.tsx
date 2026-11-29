import { useId, useState } from 'react';
import type { PlayerSearchHit } from '../../../api/client';

interface Props {
  label: string;
  placeholder: string;
  query: string;
  onQueryChange: (text: string) => void;
  results: PlayerSearchHit[];
  loading: boolean;
  selectedName: string | null;
  onSelect: (hit: PlayerSearchHit) => void;
}

/**
 * Accessible QB search combobox. Props only: the caller owns the query text, debounce, fetching
 * and QB filtering. This component holds just the open flag and the active option.
 */
export function QbCombobox({
  label,
  placeholder,
  query,
  onQueryChange,
  results,
  loading,
  selectedName,
  onSelect,
}: Props) {
  const uid = useId();
  const listId = `${uid}-list`;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const showList = open && query.trim().length >= 2;
  // Results can shrink after `active` was set (async search); never point past the last option.
  const activeIdx = Math.min(active, results.length - 1);
  const optId = (i: number) => `${uid}-opt-${i}`;

  const choose = (hit: PlayerSearchHit) => {
    onSelect(hit);
    setOpen(false);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      setOpen(false);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      setOpen(true);
      setActive(Math.min(activeIdx + 1, Math.max(results.length - 1, 0)));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive(Math.max(activeIdx - 1, 0));
    } else if (e.key === 'Enter' && showList && results[activeIdx]) {
      e.preventDefault();
      choose(results[activeIdx]);
    }
  };

  return (
    <div className="ax-pr-field ax-qb">
      <label htmlFor={`${uid}-input`}>{label}</label>
      <div className="ax-qb-box">
        <input
          id={`${uid}-input`}
          className="ax-qb-input"
          type="text"
          role="combobox"
          autoComplete="off"
          placeholder={selectedName ? undefined : placeholder}
          value={query}
          aria-expanded={showList}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={showList && results[activeIdx] ? optId(activeIdx) : undefined}
          onChange={(e) => {
            onQueryChange(e.target.value);
            setActive(0);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
        />
        {selectedName && query === '' ? <span className="ax-qb-selected">{selectedName}</span> : null}
        <ul className="ax-qb-list" id={listId} role="listbox" aria-label={label} hidden={!showList || results.length === 0}>
          {results.map((h, i) => (
            <li
              key={`${h.sport}-${h.espn_id}`}
              id={optId(i)}
              role="option"
              aria-selected={i === activeIdx}
              className={`ax-qb-opt${i === activeIdx ? ' is-active' : ''}`}
              onMouseEnter={() => setActive(i)}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(h)}
            >
              <span>{h.name}</span>
              <span className="ax-qb-sub">
                {[h.current_team_abbr, h.position_abbr].filter(Boolean).join(' · ')}
              </span>
            </li>
          ))}
        </ul>
        {showList && results.length === 0 ? (
          <div className="ax-qb-status" role="status">
            {loading ? 'Searching...' : 'No quarterbacks in the top results. Try a fuller name.'}
          </div>
        ) : null}
      </div>
    </div>
  );
}
