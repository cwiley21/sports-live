import { useId, useMemo, useState } from 'react';
import '../../../styles/Analytics.css';
import { useSearchParams } from 'react-router-dom';
import {
  sanitizeId,
  illustrativeSummary,
  ComparisonLayout,
  ComparisonPanel,
  buildPassRushScene,
  PASS_RUSH_VIEWPORT,
  PASS_RUSH_LEGEND,
  PASS_RUSH_CAPTION_A,
  PASS_RUSH_CAPTION_B,
} from '../../../viz';
import type { PlayerSearchHit } from '../../../api/client';
import type { CoverageRushResponse } from '../../../api/nflAnalytics';
import {
  useMatchupCoverage,
  useMatchupData,
  useQbSearch,
  type CoverageSideData,
  type MatchupSideData,
} from '../../../hooks/useMatchupData';
import { useNflTeams } from '../../../hooks/useNflAnalytics';
import { usePlayerProfile } from '../../../hooks/usePlayerQueries';
import { AxSegment } from '../AxSegment';
import { FieldViewCard } from '../fieldViews/FieldViewCard';
import { CoverageTabs } from '../fieldViews/CoverageTabs';
import { CoverageSeasonSelect } from '../fieldViews/CoverageSeasonSelect';
import { CoverageBlock, CoverageResultsPair, type CoverageBlockView } from '../fieldViews/CoverageBlock';
import {
  buildCoverageTabs,
  buildCoverageView,
  buildMatchupSentence,
  buildTabsNote,
  coverageSelectValue,
  buildQbSeasonTotalLine,
  otherKeysOf,
  resolveCoverageTab,
} from '../passRush/coverageModel';
import { PassRushSeasonSelect } from '../passRush/PassRushSeasonSelect';
import { buildPassRushView, ftnSeasons, type PassRushKind, type PassRushView } from '../passRush/passRushModel';
import { sameParams } from '../public/publicShared';
import { MatchupSide } from './MatchupSide';
import { QbCombobox } from './QbCombobox';
import { buildMatchupSearch, parseMatchupParams, type MatchupPatch } from './matchupParams';

type SideView = PassRushView | { kind: 'loading' } | { kind: 'error' };

function sideView(data: MatchupSideData, subjectLabel: string, kind: PassRushKind): SideView {
  // keepPreviousData fills `resp` with the previous subject while the new one loads: never show it.
  if (data.resp && !data.isPlaceholderData) return buildPassRushView(data.resp, { subjectLabel, kind });
  if (data.isError) return { kind: 'error' };
  return { kind: 'loading' };
}

/**
 * Matchups tab: the only component that reads the URL and fetches (through useMatchupData,
 * useQbSearch and usePlayerProfile). Writes happen only in event handlers, through one
 * update() that carries `section` and skips no-op writes (the 711b443 rule).
 */
export function MatchupView() {
  const [params, setParams] = useSearchParams();
  const picks = parseMatchupParams(params);
  const summaryBase = useId();
  const [qbText, setQbText] = useState('');
  const [pickedQb, setPickedQb] = useState<{ id: string; name: string } | null>(null);

  const teamsQuery = useNflTeams();
  const teams = useMemo(
    () => [...(teamsQuery.data ?? [])].sort((a, b) => a.name.localeCompare(b.name)),
    [teamsQuery.data],
  );
  const abbrOf = (id: string | null) => (id ? (teams.find((t) => t.id === id)?.abbr ?? id) : '');

  const data = useMatchupData({
    defenseId: picks.defense,
    offenseId: picks.offense,
    qbId: picks.qb,
    by: picks.by,
    season: picks.mseason,
  });
  const cov = useMatchupCoverage({
    defenseId: picks.defense,
    offenseId: picks.offense,
    qbId: picks.qb,
    by: picks.by,
    season: picks.mcsn,
  });
  const search = useQbSearch(qbText);
  const profile = usePlayerProfile('nfl', picks.by === 'qb' ? (picks.qb ?? undefined) : undefined);
  const qbName =
    picks.qb == null ? null : pickedQb?.id === picks.qb ? pickedQb.name : (profile.data?.name ?? null);

  const update = (patch: MatchupPatch) => {
    const next = buildMatchupSearch(patch, params);
    if (sameParams(next, params)) return;
    setParams(new URLSearchParams(next), { replace: true });
  };

  const onPickQb = (hit: PlayerSearchHit) => {
    setPickedQb({ id: hit.espn_id, name: hit.name });
    setQbText('');
    update({ by: 'qb', qb: hit.espn_id });
  };

  const liveResp = (d: MatchupSideData) => (d.isPlaceholderData ? undefined : d.resp);
  const seasons = ftnSeasons();
  const seasonValue = picks.mseason ?? liveResp(data.defense)?.season ?? liveResp(data.offense)?.season ?? null;

  const defenseView = picks.defense ? sideView(data.defense, abbrOf(picks.defense), 'defense') : null;
  const offenseKind: PassRushKind = picks.by === 'qb' ? 'qb' : 'offense';
  const offensePicked = picks.by === 'qb' ? picks.qb : picks.offense;
  const offenseLabel = picks.by === 'qb' ? (qbName ?? 'QB') : abbrOf(picks.offense);
  const offenseView = offensePicked ? sideView(data.offense, offenseLabel, offenseKind) : null;

  // Coverage tabs exist only with a defense picked. keepPreviousData responses are never rendered.
  const covLive = (d: CoverageSideData) => (d.isPlaceholderData ? undefined : d.resp);
  const defCov = picks.defense ? covLive(cov.defense) : undefined;
  const offCov = offensePicked ? covLive(cov.offense) : undefined;
  const tabs = buildCoverageTabs(defCov);
  const allOnly = tabs.length ? tabs : [{ id: 'all', label: 'All coverages', usageText: null, usageShare: null }];
  // Until the defense payload lands a deep-linked tab cannot be validated; hold it so loading or
  // error shows instead of flashing All. Once data arrives an unknown id resolves to All.
  const selected = defCov ? resolveCoverageTab(picks.mcov, allOnly) : picks.mcov;
  const onAll = selected === 'all';
  const defenseAbbr = abbrOf(picks.defense);

  const covView = (
    d: CoverageSideData,
    resp: CoverageRushResponse | undefined,
    build: (r: CoverageRushResponse) => CoverageBlockView,
  ): CoverageBlockView => (resp ? build(resp) : d.isError ? { kind: 'error' } : { kind: 'loading' });
  const defenseCovView = covView(cov.defense, defCov, (r) =>
    buildCoverageView(r, selected, { subjectLabel: defenseAbbr }),
  );
  const offenseCovView = covView(cov.offense, offCov, (r) =>
    buildCoverageView(r, selected, {
      subjectLabel: offenseLabel,
      otherKeys: defCov ? otherKeysOf(defCov) : undefined,
    }),
  );
  const coverageLabel =
    defenseCovView.kind === 'ready'
      ? defenseCovView.coverageLabel
      : (allOnly.find((t) => t.id === selected)?.label ?? '');
  const qbLine = picks.by === 'qb' && offCov ? buildQbSeasonTotalLine(offCov, offenseLabel) : null;
  const sentence =
    defCov && offCov
      ? buildMatchupSentence({ defense: defCov, offense: offCov, defenseLabel: defenseAbbr, subjectLabel: offenseLabel })
      : null;

  const teamSelect = (id: string, label: string, value: string | null, key: 'defense' | 'offense') => (
    <label className="ax-pr-field" htmlFor={id}>
      {label}
      <select
        id={id}
        className="ax-select"
        value={value ?? ''}
        onChange={(e) => update({ [key]: e.target.value === '' ? null : e.target.value })}
      >
        <option value="">Choose a team</option>
        {teams.map((t) => (
          <option key={t.id} value={t.id}>
            {t.name}
          </option>
        ))}
      </select>
    </label>
  );

  const allSummaryId = `${sanitizeId(summaryBase)}-all-summary`;
  const allBody = (
    <>
      <ComparisonLayout>
        <ComparisonPanel
          scene={buildPassRushScene('four')}
          viewport={PASS_RUSH_VIEWPORT}
          title="4 rushers"
          badge="Illustrative"
          caption={PASS_RUSH_CAPTION_A}
          legend={PASS_RUSH_LEGEND}
          summaryId={allSummaryId}
        />
        <ComparisonPanel
          scene={buildPassRushScene('five_plus')}
          viewport={PASS_RUSH_VIEWPORT}
          title="5 or more rushers"
          badge="Illustrative"
          caption={PASS_RUSH_CAPTION_B}
          legend={PASS_RUSH_LEGEND}
          summaryId={allSummaryId}
        />
      </ComparisonLayout>
      <p className="ax-pr-body" id={allSummaryId}>
        {illustrativeSummary('Example alignments for 4 rushers and for 5 or more rushers.')}
      </p>
      {defenseView || offenseView ? (
        <div className="ax-mu-sides">
          {defenseView ? (
            <MatchupSide
              title={`${abbrOf(picks.defense)} defense`}
              view={defenseView}
              summaryId={`${sanitizeId(summaryBase)}-def-summary`}
              onRetry={data.defense.refetch}
            />
          ) : null}
          {offenseView ? (
            <MatchupSide
              title={picks.by === 'qb' ? offenseLabel : `${offenseLabel} offense`}
              view={offenseView}
              summaryId={`${sanitizeId(summaryBase)}-off-summary`}
              onRetry={data.offense.refetch}
            />
          ) : null}
        </div>
      ) : null}
    </>
  );

  return (
    <div className="ax-pr ax-mu">
      <h2 className="ax-sr-only">Pass rush matchup</h2>
      <p className="ax-pr-body">Pick a defense and an offense or QB to compare their 4 vs 5+ splits.</p>
      <div className="ax-pr-controls">
        {teamSelect('ax-mu-defense', 'Defense', picks.defense, 'defense')}
        <AxSegment
          label="Offense side"
          options={[
            { id: 'team', label: 'Offense' },
            { id: 'qb', label: 'QB' },
          ]}
          value={picks.by}
          onChange={(id) => update({ by: id === 'qb' ? 'qb' : 'team' })}
        />
        {picks.by === 'qb' ? (
          <QbCombobox
            label="QB"
            placeholder="Search a QB"
            query={qbText}
            onQueryChange={setQbText}
            results={search.results}
            loading={search.isFetching}
            selectedName={qbName}
            onSelect={onPickQb}
          />
        ) : (
          teamSelect('ax-mu-offense', 'Offense', picks.offense, 'offense')
        )}
        {picks.defense && !onAll ? null : (
          <PassRushSeasonSelect
            id="ax-mu-season"
            seasons={seasons}
            value={seasonValue}
            onChange={(y) => update({ mseason: String(y) })}
          />
        )}
      </div>
      {picks.defense ? (
        <FieldViewCard
          title="Pass rush by coverage"
          actions={
            !onAll && defCov ? (
              <CoverageSeasonSelect
                id="ax-mu-cov-season"
                seasons={defCov.coverage_seasons}
                value={coverageSelectValue(defCov)}
                onChange={(v) => update({ mcsn: String(v) })}
              />
            ) : undefined
          }
        >
          <CoverageTabs
            tabs={allOnly}
            selected={selected}
            onSelect={(id) => update({ mcov: id === 'all' ? null : id })}
          />
          {buildTabsNote(defCov) ? <p className="ax-note">{buildTabsNote(defCov)}</p> : null}
          {onAll ? (
            allBody
          ) : (
            <div className="ax-pr-section">
              {qbLine ? <p className="ax-pr-body">{qbLine}</p> : null}
              {sentence ? <p className="ax-pr-body">{sentence}</p> : null}
              <CoverageBlock view={defenseCovView} coverageKey={selected} onRetry={cov.defense.refetch} />
              {offensePicked ? (
                <CoverageResultsPair
                  view={offenseCovView}
                  heading={`${offenseLabel} against ${coverageLabel}`}
                  onRetry={cov.offense.refetch}
                />
              ) : null}
            </div>
          )}
        </FieldViewCard>
      ) : (
        allBody
      )}
    </div>
  );
}
