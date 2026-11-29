import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  ComparisonLayout,
  ComparisonPanel,
  buildPassRushScene,
  PASS_RUSH_VIEWPORT,
  PASS_RUSH_LEGEND,
  PASS_RUSH_CAPTION_B,
} from '../../../viz';
import type { PlayerSearchHit } from '../../../api/client';
import { useMatchupData, useQbSearch, type MatchupSideData } from '../../../hooks/useMatchupData';
import { useNflTeams } from '../../../hooks/useNflAnalytics';
import { usePlayerProfile } from '../../../hooks/usePlayerQueries';
import { AxSegment } from '../AxSegment';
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
        <PassRushSeasonSelect
          id="ax-mu-season"
          seasons={seasons}
          value={seasonValue}
          onChange={(y) => update({ mseason: String(y) })}
        />
      </div>
      <ComparisonLayout>
        <ComparisonPanel
          scene={buildPassRushScene('four')}
          viewport={PASS_RUSH_VIEWPORT}
          title="4 rushers, 7 in coverage"
          badge="Illustrative"
          legend={PASS_RUSH_LEGEND}
        />
        <ComparisonPanel
          scene={buildPassRushScene('five_plus')}
          viewport={PASS_RUSH_VIEWPORT}
          title="5 rushers, 6 in coverage"
          badge="Illustrative"
          caption={PASS_RUSH_CAPTION_B}
          legend={PASS_RUSH_LEGEND}
        />
      </ComparisonLayout>
      {defenseView || offenseView ? (
        <div className="ax-mu-sides">
          {defenseView ? (
            <MatchupSide
              title={`${abbrOf(picks.defense)} defense`}
              view={defenseView}
              onRetry={data.defense.refetch}
            />
          ) : null}
          {offenseView ? (
            <MatchupSide
              title={picks.by === 'qb' ? offenseLabel : `${offenseLabel} offense`}
              view={offenseView}
              onRetry={data.offense.refetch}
            />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
