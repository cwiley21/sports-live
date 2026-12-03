import { useTeamCoverageRush, useTeamPassRush } from '../../../hooks/useNflSpatial';
import { AxSegment } from '../AxSegment';
import { FieldViewCard } from '../fieldViews/FieldViewCard';
import { CoverageTabs } from '../fieldViews/CoverageTabs';
import { CoverageSeasonSelect } from '../fieldViews/CoverageSeasonSelect';
import { CoverageBlock } from '../fieldViews/CoverageBlock';
import { PassRushSplit } from './PassRushSplit';
import { buildPassRushView } from './passRushModel';
import {
  buildCoverageTabs,
  buildCoverageView,
  buildTabsNote,
  buildUsageHeadline,
  coverageSelectValue,
  resolveCoverageTab,
} from './coverageModel';

interface Props {
  teamId: string;
  teamAbbr: string;
  side: 'offense' | 'defense';
  onSide: (side: 'offense' | 'defense') => void;
  /** `prs` deep link: sets the generic (All coverages) season only; no picker is shown for it. */
  seasonParam: number | null;
  coverageParam: string;
  onCoverage: (id: string) => void;
  coverageSeason: number | 'total' | null;
  onCoverageSeason: (v: number | 'total') => void;
}

/** The team-page pass-rush card. Pure view: every URL write belongs to the page's click handlers. */
export function PassRushTeamSection({
  teamId,
  teamAbbr,
  side,
  onSide,
  seasonParam,
  coverageParam,
  onCoverage,
  coverageSeason,
  onCoverageSeason,
}: Props) {
  const q = useTeamPassRush(teamId, { season: seasonParam, side });
  const coverageQ = useTeamCoverageRush(teamId, { season: coverageSeason, side });
  // keepPreviousData: a placeholder belongs to another side or season, so it is never rendered.
  const data = q.isPlaceholderData ? undefined : q.data;
  const cov = coverageQ.isPlaceholderData ? undefined : coverageQ.data;
  const view = data ? buildPassRushView(data, { subjectLabel: teamAbbr, kind: side }) : null;

  const tabs = buildCoverageTabs(cov);
  const allOnly = tabs.length ? tabs : [{ id: 'all', label: 'All coverages', usageText: null, usageShare: null }];
  // Until coverage data lands the deep-linked tab cannot be validated; hold it so the loading or
  // error state shows instead of flashing All. Once data arrives an unknown id resolves to All.
  const selected = cov ? resolveCoverageTab(coverageParam, allOnly) : coverageParam;
  const onAll = selected === 'all';

  const tabsNote = buildTabsNote(cov);
  const headline = cov ? buildUsageHeadline(cov, teamAbbr, side) : null;
  const subtitle =
    side === 'offense' || headline ? (
      <>
        {side === 'offense' ? <span className="fv-card-line">Pass rush faced by the offense</span> : null}
        {headline ? <span className="fv-card-line">{headline}</span> : null}
      </>
    ) : undefined;

  const allSeason = data?.season ?? null;
  // "in progress" only with evidence: the served season is newer than the last completed one.
  const inProgress =
    seasonParam == null && allSeason != null && data?.last_completed_season != null && allSeason > data.last_completed_season;
  const allSeasonLabel = inProgress ? `Current season (${allSeason}), in progress` : `Season ${allSeason}`;
  const actions = onAll ? (
    allSeason != null ? (
      <span className="ax-note">{allSeasonLabel}</span>
    ) : undefined
  ) : cov ? (
    <CoverageSeasonSelect
      id={`ax-cov-season-${teamId}`}
      seasons={cov.coverage_seasons}
      value={coverageSelectValue(cov)}
      onChange={onCoverageSeason}
    />
  ) : undefined;

  return (
    <FieldViewCard title="Pass rush by coverage" subtitle={subtitle} actions={actions}>
      <div className="ax-pr-section">
        <div className="ax-pr-controls">
          <AxSegment
            label="Pass rush side"
            options={[
              { id: 'offense', label: 'Offense' },
              { id: 'defense', label: 'Defense' },
            ]}
            value={side}
            onChange={(id) => onSide(id === 'offense' ? 'offense' : 'defense')}
          />
        </div>
        <CoverageTabs tabs={allOnly} selected={selected} onSelect={onCoverage} />
        {tabsNote ? <p className="ax-note">{tabsNote}</p> : null}
        {onAll ? (
          view ? (
            <PassRushSplit view={view} showTitle={false} />
          ) : q.isError ? (
            <PassRushSplit view={{ kind: 'error' }} showTitle={false} onRetry={() => void q.refetch()} />
          ) : (
            <PassRushSplit view={{ kind: 'loading' }} showTitle={false} />
          )
        ) : cov ? (
          <CoverageBlock
            view={buildCoverageView(cov, selected, { subjectLabel: teamAbbr })}
            coverageKey={selected}
          />
        ) : coverageQ.isError ? (
          <CoverageBlock view={{ kind: 'error' }} coverageKey={selected} onRetry={() => void coverageQ.refetch()} />
        ) : (
          <CoverageBlock view={{ kind: 'loading' }} coverageKey={selected} />
        )}
      </div>
    </FieldViewCard>
  );
}
