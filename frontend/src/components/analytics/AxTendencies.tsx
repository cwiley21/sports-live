import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { TendenciesBlock, TendencyRow, WindowId } from '../../api/nflAnalytics';
import { AxGroupTabs } from './AxGroupTabs';
import { AxMetricTable } from './AxMetricTable';
import { AxSegment } from './AxSegment';
import { AxStandout, AxStandoutStrip } from './AxStandout';
import { AxTendencyTable } from './AxTendencyTable';
import { formatValue, rankLine } from './axFormat';

const GROUPS = [
  { id: 'pace', long: 'Volume & pace', short: 'Volume' },
  { id: 'calling', long: 'Play calling', short: 'Calling' },
  { id: 'passing', long: 'Passing style', short: 'Passing' },
  { id: 'outcomes', long: 'Outcomes & situational', short: 'Outcomes' },
];
const usable = (r: TendencyRow) => r.status === 'usable' && r.value != null;
const sideLabel = (side: string) => side === 'offense' ? 'Offense' : 'Defense';
const token = (side: string): 'off' | 'def' => side === 'offense' ? 'off' : 'def';

interface Props {
  block: TendenciesBlock;
  teamNick: string;
  season: number | null;
  sideParam: string | null;
  grpParam: string | null;
  onParams: (side: 'off' | 'def' | null, grp: string | null) => void;
  pinned: string[];
  canPin: boolean;
  onTogglePin: (key: string) => void;
  highlightKey: string | null;
  onHighlight: (key: string | null) => void;
  onSelect: (key: string, lockOnly?: boolean) => void;
  announce: (text: string) => void;
  window: WindowId;
  renderPassRush?: (ctx: { side: 'offense' | 'defense'; onSide: (side: 'offense' | 'defense') => void }) => ReactNode;
  renderFieldViews?: (ctx: { side: 'offense' | 'defense'; onSide: (side: 'offense' | 'defense') => void }) => ReactNode;
}

export function AxTendencies(p: Props) {
  const rows = p.block.rows.filter(usable);
  const pinnedRows = p.pinned.map((key) => rows.find((r) => r.key === key)).filter((r): r is TendencyRow => !!r);
  const stands = p.block.stands_out.map((key) => rows.find((r) => r.key === key)).filter((r): r is TendencyRow => !!r);
  const first = stands[0];
  const defaultSide = first?.side ?? (rows.some((r) => r.side === 'offense') ? 'offense' : 'defense');
  const side = p.sideParam === 'off' ? 'offense' : p.sideParam === 'def' ? 'defense' : defaultSide;
  const available = [...(pinnedRows.length ? [{ id: 'pinned', long: 'Pinned', short: 'Pinned' }] : []),
    ...GROUPS.filter((g) => rows.some((r) => r.group === g.id))];
  const fallback = first?.group ?? (pinnedRows.length ? 'pinned' : 'pace');
  const requested = p.grpParam && available.some((g) => g.id === p.grpParam) ? p.grpParam : fallback;
  const previousGroup = useRef<string | null>(null);
  const disappeared = previousGroup.current != null && !available.some((g) => g.id === previousGroup.current);
  const grp = disappeared ? available[0]?.id ?? 'pace' : available.some((g) => g.id === requested) ? requested : available[0]?.id ?? 'pace';
  const group = available.find((g) => g.id === grp);
  const panelRows = grp === 'pinned' ? pinnedRows : rows.filter((r) => r.side === side && r.group === grp);
  const tabs = available.map((g) => ({ ...g, count: g.id === 'pinned' ? pinnedRows.length : rows.filter((r) => r.side === side && r.group === g.id).length }));
  const [isPhone, setIsPhone] = useState(() => matchMedia('(max-width: 599px)').matches);
  const [expanded, setExpanded] = useState(false);
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const [activation, setActivation] = useState(0);
  const pendingFocus = useRef<string | null>(null);
  useEffect(() => {
    const query = matchMedia('(max-width: 599px)');
    const update = () => setIsPhone(query.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  useEffect(() => { setExpanded(pendingFocus.current != null); }, [side, grp]);
  useEffect(() => {
    if (previousGroup.current != null && !available.some((g) => g.id === previousGroup.current) && available.length) {
      document.getElementById(`ax-tab-${grp}`)?.focus();
    }
    previousGroup.current = grp;
    if (!pendingFocus.current) return;
    const key = pendingFocus.current;
    const frame = requestAnimationFrame(() => {
      const element = document.getElementById(`ax-tend-row-${key}`);
      element?.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      element?.focus({ preventScroll: true });
      pendingFocus.current = null;
    });
    return () => cancelAnimationFrame(frame);
  }, [side, grp, focusKey, available.length, activation]);
  if (!rows.length) {
    if (!p.renderPassRush && !p.renderFieldViews) return null;
    const onSide = (s: 'offense' | 'defense') => p.onParams(token(s), p.grpParam);
    return <>
      {p.renderPassRush ? <div className="ax-pr">{p.renderPassRush({ side, onSide })}</div> : null}
      {p.renderFieldViews ? <div className="ax-pr">{p.renderFieldViews({ side, onSide })}</div> : null}
    </>;
  }
  const change = (nextSide: string, nextGroup: string) => {
    pendingFocus.current = null;
    setFocusKey(null);
    p.onParams(token(nextSide), nextGroup);
    const count = nextGroup === 'pinned' ? pinnedRows.length : rows.filter((r) => r.side === nextSide && r.group === nextGroup).length;
    p.announce(`Showing ${sideLabel(nextSide)}, ${available.find((g) => g.id === nextGroup)?.long}: ${count} metrics`);
  };
  const activate = (row: TendencyRow) => {
    pendingFocus.current = row.key;
    setActivation((value) => value + 1);
    setFocusKey(row.key);
    p.onParams(token(row.side), row.group);
    p.onSelect(row.key, true);
    p.announce(`${row.label}: ${formatValue(row.value, row.format)}, ${rankLine(row.rank, row.rank_of, row.rank_order)}`);
  };
  const tableProps = { pinned: p.pinned, canPin: p.canPin, onTogglePin: p.onTogglePin,
    highlightKey: p.highlightKey, onHighlight: p.onHighlight, onSelect: p.onSelect };
  const coverage = p.block.coverage;
  const outsideCoverage = coverage && p.season != null && (p.season < coverage.first_season || p.season > coverage.last_season);
  const missingFtn = !p.block.rows.some((r) => r.side === side && r.group === grp && r.source === 'ftn');
  return <div className="ax-tend">
    {p.block.takeaways.t7 ? <p className="ax-takeaway">{p.block.takeaways.t7}</p> : null}
    {stands.length ? <div><h3 className="ax-label">Stands out vs league</h3><AxStandoutStrip>
      {stands.map((r, i) => <AxStandout key={r.key} row={r} index={i} sideLabel={sideLabel(r.side)}
        groupLabel={GROUPS.find((g) => g.id === r.group)?.long ?? r.group} onActivate={activate} />)}
    </AxStandoutStrip></div> : null}
    <div className="ax-tend__controls">
      {rows.some((r) => r.side === 'offense') && rows.some((r) => r.side === 'defense') ?
        <AxSegment label="Side" options={[{ id: 'offense', label: 'Offense' }, { id: 'defense', label: 'Defense' }]}
          value={side} disabled={grp === 'pinned'} onChange={(s) => change(s, grp)} /> : null}
      {side === 'defense' && grp !== 'pinned' ? <p className="ax-note">Showing what opponents did against the {p.teamNick}. Bars point right for a better defense on outcome measures and for a higher value on style measures.</p> : null}
      <AxGroupTabs label="Group" tabs={tabs} active={grp} onChange={(g) => change(side, g)} panelId="ax-tend-panel" />
    </div>
    <div id="ax-tend-panel" role="tabpanel" aria-labelledby={`ax-tab-${grp}`}>
      {grp !== 'pinned' && p.block.takeaways.t8[side]?.[grp] ? <p className="ax-takeaway">{p.block.takeaways.t8[side][grp]}</p> : null}
      {panelRows.length ? <AxTendencyTable {...tableProps} rows={panelRows}
        label={`${sideLabel(side)} · ${group?.long}`} isPhone={isPhone} expanded={expanded}
        onToggleExpanded={() => { setFocusKey(null); setExpanded((value) => !value); }}
        onExpand={() => setExpanded(true)}
        focusKey={focusKey} showSideTag={grp === 'pinned'} /> :
        <p className="ax-note">No {group?.long.toLowerCase()} data for the {side} in this season and window.</p>}
      {outsideCoverage && missingFtn && grp === 'passing' ? <p className="ax-note">Play-action, screen and RPO rates are available for {coverage.first_season} to {coverage.last_season}.</p> : null}
      {outsideCoverage && missingFtn && grp === 'outcomes' && side === 'defense' ? <p className="ax-note">Pass rushers per dropback is available for {coverage.first_season} to {coverage.last_season}.</p> : null}
    </div>
    <details className="ax-volume"><summary>See every tendency as a table</summary>
      <AxMetricTable {...tableProps} variant="team" groups={['offense', 'defense'].flatMap((s) =>
        GROUPS.map((g) => ({ id: `${s}-${g.id}`, title: `${sideLabel(s)} · ${g.long}`, rows: rows.filter((r) => r.side === s && r.group === g.id) })))} />
    </details>
    {/* Intentional coupling: the pass-rush and field-view side toggles share the tendency Side param, so all blocks stay on the same side (and the table announcement fires). */}
    {p.renderPassRush ? <div className="ax-pr">{p.renderPassRush({ side, onSide: (s) => change(s, grp) })}</div> : null}
    {p.renderFieldViews ? <div className="ax-pr">{p.renderFieldViews({ side, onSide: (s) => change(s, grp) })}</div> : null}
  </div>;
}
