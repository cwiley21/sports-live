import { useCallback, useEffect, useId, useRef, useState } from 'react';
import '../../styles/Analytics.css';

export interface AxInfoRow {
  label: string;
  definition: string | null;
  unit: string | null;
  direction: string;
  cohort_text: string | null;
  source_text: string | null;
  coverage_text: string | null;
  source_as_of: string | null;
}

// One popover open at a time: the open id lives at module level.
let openId: string | null = null;
const listeners = new Set<() => void>();
const setOpenId = (id: string | null) => {
  openId = id;
  listeners.forEach((l) => l());
};

const directionLine = (d: string): string => {
  if (d === 'higher_better') return 'Higher is better.';
  if (d === 'lower_better') return 'Lower is better.';
  return 'Neither higher nor lower is better.';
};

const asOf = (iso: string | null): string | null => {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return `As of ${d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })}`;
};

export function AxMetricInfo({ row }: { row: AxInfoRow }) {
  const id = useId();
  const popId = `${id}-pop`;
  const btnRef = useRef<HTMLButtonElement>(null);
  const wrapRef = useRef<HTMLSpanElement>(null);
  const [, force] = useState(0);
  const open = openId === id;

  useEffect(() => {
    const l = () => force((n) => n + 1);
    listeners.add(l);
    return () => {
      listeners.delete(l);
      if (openId === id) openId = null;
    };
  }, [id]);

  const close = useCallback(
    (refocus: boolean) => {
      if (openId === id) setOpenId(null);
      if (refocus) btnRef.current?.focus();
    },
    [id],
  );

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close(true);
    };
    const onDown = (e: PointerEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) close(false);
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [open, close]);

  const provenance = asOf(row.source_as_of);
  const hoverable = () => typeof window !== 'undefined' && window.matchMedia?.('(hover: hover)').matches;

  return (
    <span
      className="ax-info"
      ref={wrapRef}
      // Clicks on the button or its popover must not reach the table row (row select/lock).
      onClick={(e) => e.stopPropagation()}
      onMouseEnter={() => hoverable() && setOpenId(id)}
      onMouseLeave={() => hoverable() && close(false)}
    >
      <button
        ref={btnRef}
        type="button"
        className="ax-info__btn"
        aria-label={`What is ${row.label}?`}
        aria-expanded={open}
        aria-describedby={open ? popId : undefined}
        onClick={() => setOpenId(open ? null : id)}
      >
        <span className="ax-info__glyph" aria-hidden="true">
          i
        </span>
      </button>
      {open ? (
        <div id={popId} role="tooltip" className="ax-info__pop">
          {row.definition ? <p>{row.definition}</p> : null}
          {row.unit ? <p className="ax-info__meta">Unit: {row.unit}</p> : null}
          <p>{directionLine(row.direction)}</p>
          {row.cohort_text ? <p className="ax-info__meta">{row.cohort_text}</p> : null}
          {row.source_text ? <p className="ax-info__meta">{row.source_text}</p> : null}
          {row.coverage_text ? <p className="ax-info__meta">{row.coverage_text}</p> : null}
          {provenance ? <p className="ax-info__meta">{provenance}</p> : null}
        </div>
      ) : null}
    </span>
  );
}
