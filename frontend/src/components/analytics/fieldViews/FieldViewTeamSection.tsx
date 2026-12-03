import { useTeamRunGaps, useTeamThrowZones } from '../../../hooks/useNflSpatial';
import { AxSegment } from '../AxSegment';
import { PassRushSeasonSelect } from '../passRush/PassRushSeasonSelect';
import { RunGapArrows } from './RunGapArrows';
import { ThrowZoneGrid } from './ThrowZoneGrid';
import { hashNote, runGapView, throwZoneView } from './fieldViewModel';

type Side = 'offense' | 'defense';

interface Props {
  teamId: string;
  teamAbbr: string;
  side: Side;
  onSide: (side: Side) => void;
  zonesSeason: number | null;
  onZonesSeason: (season: number) => void;
  gapsSeason: number | null;
  onGapsSeason: (season: number) => void;
}

/** Team throw zones and run gaps. Each block loads, fails and retries on its own. */
export function FieldViewTeamSection({
  teamId,
  teamAbbr,
  side,
  onSide,
  zonesSeason,
  onZonesSeason,
  gapsSeason,
  onGapsSeason,
}: Props) {
  const zq = useTeamThrowZones(teamId, { season: zonesSeason, side });
  const gq = useTeamRunGaps(teamId, { season: gapsSeason, side });
  // keepPreviousData: a placeholder belongs to another side or season, so it is never rendered.
  const zones = zq.isPlaceholderData ? undefined : zq.data;
  const gaps = gq.isPlaceholderData ? undefined : gq.data;

  return (
    <div className="ax-pr-section">
      <div className="ax-pr-controls">
        <AxSegment
          label="Field view side"
          options={[
            { id: 'offense', label: 'Offense' },
            { id: 'defense', label: 'Defense' },
          ]}
          value={side}
          onChange={(id) => onSide(id === 'defense' ? 'defense' : 'offense')}
        />
      </div>

      <div className="ax-fv-block">
        <p className="ax-note">
          Attempts, completion % and EPA by lane and air yards. Each zone prints points vs league for the same zone.
        </p>
        <ThrowZoneGrid
          view={zones ? throwZoneView(zones) : zq.isError ? { kind: 'error' } : { kind: 'loading' }}
          subjectName={teamAbbr}
          season={zones?.season ?? zonesSeason ?? 0}
          onRetry={() => void zq.refetch()}
          attribution={zones?.attribution}
          sourceNote={zones?.source_note}
          actions={
            <PassRushSeasonSelect
              id={`ax-fv-zsn-${teamId}`}
              seasons={zq.data?.seasons ?? []}
              value={zonesSeason ?? zones?.season ?? null}
              onChange={onZonesSeason}
            />
          }
        />
      </div>

      <div className="ax-fv-block">
        <p className="ax-note">Arrow width shows share of carries. Color shows success % vs league.</p>
        <RunGapArrows
          view={gaps ? runGapView(gaps) : gq.isError ? { kind: 'error' } : { kind: 'loading' }}
          hashNote={hashNote(gaps?.charting)}
          subjectName={teamAbbr}
          season={gaps?.season ?? gapsSeason ?? 0}
          onRetry={() => void gq.refetch()}
          attribution={gaps?.attribution}
          actions={
            <PassRushSeasonSelect
              id={`ax-fv-gsn-${teamId}`}
              seasons={gq.data?.seasons ?? []}
              value={gapsSeason ?? gaps?.season ?? null}
              onChange={onGapsSeason}
            />
          }
        />
      </div>
    </div>
  );
}
