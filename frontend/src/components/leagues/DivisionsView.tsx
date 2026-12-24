import type { StandingsResult } from '../../api/standings';
import { StandingsTable } from './StandingsTable';
import { KeyLine } from './KeyLine';

/** One table per division, grouped by conference. */
export function DivisionsView({ data }: { data: StandingsResult }) {
  return (
    <div className="lg-view">
      {data.conferences.map((conf) => (
        <section key={conf.name} className="lg-conf">
          <h2 className="lg-h2">{conf.name}</h2>
          <div className="lg-divgrid">
            {conf.divisions.map((div) => (
              <div key={div.name} className="lg-div">
                <h3 className="lg-h3">{div.name}</h3>
                <StandingsTable
                  sport={data.sport}
                  caption={`${div.name} standings, ${data.season}`}
                  teams={div.teams}
                  hasLastTen={data.has_last_ten}
                  dbSource={data.liveSource === 'db'}
                  showSeed={false}
                />
              </div>
            ))}
          </div>
        </section>
      ))}
      <KeyLine data={data} />
    </div>
  );
}
