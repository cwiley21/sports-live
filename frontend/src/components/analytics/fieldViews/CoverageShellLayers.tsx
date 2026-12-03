import { Annotation, Path, Polygon, illustrativeSummary, summarizeRate, type CoverageShell } from '../../../viz';
import type { CoveragePanel } from '../passRush/coverageModel';

/**
 * Visible one-line summary for a coverage shell pair. The layers render inside the svg, so the
 * summary paragraph itself is rendered by the host and wired through ComparisonPanel summaryId.
 * Always states that the alignment is illustrative and not tracked.
 */
export function coverageShellSummary(coverage: string, season: string, panels: CoveragePanel[]): string {
  const parts = panels.map((p) =>
    summarizeRate({
      subject: `${coverage}, ${p.key === '4' ? '4 rushers' : '5 or more rushers'}`,
      metric: 'completion rate',
      value: p.notCharted ? null : p.rateText,
      n: p.attempts ?? 0,
      thing: 'attempts',
      season,
    }),
  );
  return illustrativeSummary(parts.join(' '));
}

/** Zones, man lines and deep-zone names for one illustrative shell. Colors come from field tokens only. */
export function CoverageShellLayers({ shell }: { shell: CoverageShell }) {
  return (
    <>
      {shell.zones.map((z) => (
        <Polygon
          key={`z-${z.id}`}
          points={z.points}
          tone="secondary"
          fill="var(--viz-zone-tint)"
          solid
          edge="var(--viz-line)"
          edgeWidth={1.5}
        />
      ))}
      {shell.manLines.map((m) => (
        <Path key={`m-${m.id}`} points={m.points} tone="secondary" dashed width={1} />
      ))}
      {shell.zones
        .filter((z) => z.deep && z.name)
        .map((z) => {
          const n = z.points.length;
          const cx = z.points.reduce((s, p) => s + p.x, 0) / n;
          const cy = z.points.reduce((s, p) => s + p.y, 0) / n;
          return <Annotation key={`a-${z.id}`} x={cx} y={cy} text={z.name as string} dy={4} />;
        })}
    </>
  );
}

const SWATCH = 'viz-field viz-legend-swatch viz-chip-football';

/** Three extra legend entries for the shell: outline, wash, dashed assignment. */
export function CoverageLegendExtra() {
  return (
    <ul className="viz-legend" aria-label="Coverage shell legend">
      <li className="viz-legend-item">
        <svg className={SWATCH} viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <rect x="3" y="3" width="10" height="10" fill="none" stroke="var(--viz-line)" strokeWidth="1.5" />
        </svg>
        <span className="viz-legend-label">Zone outline</span>
      </li>
      <li className="viz-legend-item">
        <svg className={SWATCH} viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <rect x="3" y="3" width="10" height="10" fill="var(--viz-zone-tint)" />
        </svg>
        <span className="viz-legend-label">Zone or deep-safety area</span>
      </li>
      <li className="viz-legend-item">
        <svg className={SWATCH} viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <line x1="2" y1="8" x2="14" y2="8" stroke="var(--viz-line)" strokeWidth="1" strokeDasharray="3 2" />
        </svg>
        <span className="viz-legend-label">Man assignment (dashed)</span>
      </li>
    </ul>
  );
}
