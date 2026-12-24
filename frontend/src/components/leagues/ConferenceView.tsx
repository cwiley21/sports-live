import type { StandingsResult } from '../../api/standings';
import { StandingsTable } from './StandingsTable';
import { KeyLine } from './KeyLine';

/** Teams ordered by seed with the playoff cut line (and NBA play-in group). */
export function ConferenceView({ data }: { data: StandingsResult }) {
  return (
    <div className="lg-view">
      {data.conferences.map((conf) => (
        <section key={conf.name} className="lg-conf">
          <h2 className="lg-h2">{conf.name}</h2>
          <StandingsTable
            sport={data.sport}
            caption={`${conf.name} standings by seed, ${data.season}`}
            teams={conf.seeded}
            hasLastTen={data.has_last_ten}
            dbSource={data.liveSource === 'db'}
            showSeed
            cutLineAfter={conf.cut_line_after}
            playIn={conf.play_in}
          />
        </section>
      ))}
      <KeyLine data={data} />
    </div>
  );
}
