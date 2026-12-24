import type { StandingsResult, StandingsSport } from '../../api/standings';
import { useBracket } from '../../hooks/useStandings';
import { AxSkeleton } from '../analytics/AxStates';
import { Bracket } from './Bracket';
import { KeyLine } from './KeyLine';
import { StandingsTable } from './StandingsTable';

function PlayoffPicture({ data }: { data: StandingsResult }) {
  return (
    <div className="lg-view">
      {data.conferences.map((conf) => {
        const limit = conf.play_in ? conf.play_in[1] : conf.cut_line_after + 1;
        const teams = conf.seeded.filter((t) => t.seed !== null && t.seed <= limit);
        return (
          <section key={conf.name} className="lg-conf">
            <h2 className="lg-h2">{conf.name} playoff picture</h2>
            <StandingsTable
              sport={data.sport}
              caption={`${conf.name} playoff picture, ${data.season}`}
              teams={teams}
              hasLastTen={data.has_last_ten}
              dbSource={data.liveSource === 'db'}
              showSeed
              cutLineAfter={conf.cut_line_after}
              playIn={conf.play_in}
            />
          </section>
        );
      })}
      <KeyLine data={data} />
    </div>
  );
}

/** Playoff picture in season; bracket in postseason and offseason. */
export function PlayoffsView({ data, sport }: { data: StandingsResult; sport: StandingsSport }) {
  const wantsBracket = data.phase !== 'in_season';
  const bracket = useBracket(sport, wantsBracket);
  const hasSeeding = data.conferences.some((c) => c.seeded.some((t) => t.seed !== null));

  if (!wantsBracket) {
    if (!hasSeeding) return <p className="ax-note">The bracket appears when the postseason starts.</p>;
    return <PlayoffPicture data={data} />;
  }

  const b = bracket.data;
  if (bracket.isPending && !b) return <AxSkeleton label="Loading bracket" />;
  if (bracket.isError && !b) {
    return (
      <div className="ax-root ax-state" role="alert">
        <p className="muted">The bracket is unavailable right now.</p>
        <button type="button" className="back-btn" onClick={() => void bracket.refetch()}>
          Retry bracket
        </button>
      </div>
    );
  }
  if (b && (b.rounds.length > 0 || b.play_in.length > 0)) {
    return (
      <div
        className="lg-view"
        aria-busy={bracket.isPlaceholderData}
        style={bracket.isPlaceholderData ? { opacity: 0.6 } : undefined}
      >
        {b.is_stale && (
          <p className="ax-note" role="status">
            Showing the bracket from an earlier update. Live update failed, so this may be out of
            date.
          </p>
        )}
        <Bracket data={b} />
      </div>
    );
  }
  if (hasSeeding && data.regular_season_available) return <PlayoffPicture data={data} />;
  return <p className="ax-note">The bracket appears when the postseason starts.</p>;
}
