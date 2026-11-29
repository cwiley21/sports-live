import { useTeamPassRush } from '../../../hooks/useNflSpatial';
import { AxSegment } from '../AxSegment';
import { PassRushSplit } from './PassRushSplit';
import { PassRushSeasonSelect } from './PassRushSeasonSelect';
import { buildPassRushView, ftnSeasons } from './passRushModel';

interface Props {
  teamId: string;
  teamAbbr: string;
  side: 'offense' | 'defense';
  onSide: (side: 'offense' | 'defense') => void;
  seasonParam: number | null;
  onSeason: (season: number) => void;
}

export function PassRushTeamSection({ teamId, teamAbbr, side, onSide, seasonParam, onSeason }: Props) {
  const q = useTeamPassRush(teamId, { season: seasonParam, side });
  // keepPreviousData: a placeholder belongs to another side or season, so it is never rendered.
  const data = q.isPlaceholderData ? undefined : q.data;
  const view = data ? buildPassRushView(data, { subjectLabel: teamAbbr, kind: side }) : null;
  return (
    <div className="ax-pr-section">
      <div className="ax-pr-controls">
        <AxSegment
          label="Pass rush side"
          options={[
            { id: 'defense', label: 'Defense' },
            { id: 'offense', label: 'Offense faced' },
          ]}
          value={side}
          onChange={(id) => onSide(id === 'offense' ? 'offense' : 'defense')}
        />
        <PassRushSeasonSelect
          id={`ax-pr-season-${teamId}`}
          seasons={ftnSeasons(q.data?.seasons.length ? Math.max(...q.data.seasons) : undefined)}
          value={seasonParam ?? data?.season ?? null}
          onChange={onSeason}
        />
      </div>
      {view ? (
        <PassRushSplit view={view} />
      ) : q.isError ? (
        <PassRushSplit view={{ kind: 'error' }} onRetry={() => void q.refetch()} />
      ) : (
        <PassRushSplit view={{ kind: 'loading' }} />
      )}
    </div>
  );
}
