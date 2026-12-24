import { TeamLink } from '../TeamLink';
import { TeamLogo } from '../TeamLogo';
import type { StandingsSport, StandingsTeam } from '../../api/standings';

interface StandingsTableProps {
  sport: StandingsSport;
  caption: string;
  teams: StandingsTeam[];
  hasLastTen: boolean;
  showSeed: boolean;
  /** Insert a "Playoff cut line" row after the team with this seed. */
  cutLineAfter?: number;
  /** NBA play-in seed range: a "Play-in" group row precedes its first seed. */
  playIn?: [number, number] | null;
  /** Standings were built from our database: seed and clinch are not available. */
  dbSource?: boolean;
}

const SEED_UNAVAILABLE = 'Seed unavailable: tiebreakers not applied';
const CLINCH_UNAVAILABLE = 'Clinch status unavailable from database standings';

const MARKERS: Record<string, { label: string; text: string; cls: string }> = {
  x: { label: 'Clinched playoff spot', text: 'x', cls: 'lg-mark--accent' },
  y: { label: 'Clinched division', text: 'y', cls: 'lg-mark--accent' },
  e: { label: 'Eliminated', text: 'e', cls: 'lg-mark--muted' },
  star: { label: 'Clinched best record or bye', text: '*', cls: 'lg-mark--accent' },
};

function Marker({ clincher }: { clincher: StandingsTeam['clincher'] }) {
  if (!clincher) return null;
  const m = MARKERS[clincher];
  if (!m) return null;
  return (
    <span className={`lg-mark ${m.cls}`}>
      <span aria-hidden="true">{m.text}</span>
      <span className="ax-sr-only">{m.label}</span>
    </span>
  );
}

const pct = (v: number) => `${(v * 100).toFixed(1)}%`;
const gb = (v: number) => (v === 0 ? '—' : v.toFixed(1));
const diff = (v: number | null) => (v === null ? '–' : v > 0 ? `+${v}` : `${v}`);
const text = (v: string | null) => (v ? v : '–');

export function StandingsTable({
  sport,
  caption,
  teams,
  hasLastTen,
  showSeed,
  cutLineAfter,
  playIn,
  dbSource = false,
}: StandingsTableProps) {
  const cols = 8 + (showSeed ? 1 : 0) + (hasLastTen ? 1 : 0);
  const rows: React.ReactNode[] = [];
  let playInShown = false;

  teams.forEach((t) => {
    if (playIn && !playInShown && t.seed !== null && t.seed >= playIn[0]) {
      playInShown = true;
      rows.push(
        <tr key="play-in" className="lg-group">
          <th colSpan={cols} scope="rowgroup">
            Play-in
          </th>
        </tr>,
      );
    }
    const record = t.ties > 0 ? `${t.wins}-${t.losses}-${t.ties}` : `${t.wins}-${t.losses}`;
    const name =
      sport === 'mlb' ? (
        <span className="lg-team__name">{t.name}</span>
      ) : (
        <TeamLink teamId={t.team_id} name={t.name} sport={sport} className="lg-team__name" />
      );
    rows.push(
      <tr key={t.team_id}>
        {showSeed &&
          (dbSource ? (
            <td className="lg-seed" title={SEED_UNAVAILABLE} aria-label={SEED_UNAVAILABLE}>
              —
            </td>
          ) : (
            <td className="lg-seed">{t.seed ?? '–'}</td>
          ))}
        <th scope="row" className="lg-team">
          <span className="lg-team__cell">
            <TeamLogo logo={t.logo} abbreviation={t.abbreviation} size={24} />
            {name}
            {dbSource ? (
              <span
                className="lg-mark lg-mark--muted"
                title={CLINCH_UNAVAILABLE}
                aria-label={CLINCH_UNAVAILABLE}
              >
                —
              </span>
            ) : (
              <Marker clincher={t.clincher} />
            )}
          </span>
        </th>
        <td>{record}</td>
        <td>{pct(t.win_pct)}</td>
        <td>{gb(t.games_behind)}</td>
        <td className="ax-hide-phone">{text(t.home)}</td>
        <td className="ax-hide-phone">{text(t.away)}</td>
        <td className="ax-hide-phone">{diff(t.diff)}</td>
        <td>{text(t.streak)}</td>
        {hasLastTen && <td className="ax-hide-phone">{text(t.last_ten)}</td>}
      </tr>,
    );
    if (cutLineAfter !== undefined && t.seed === cutLineAfter) {
      rows.push(
        <tr key="cut" className="lg-cutline">
          <th colSpan={cols} scope="rowgroup">
            Playoff cut line
          </th>
        </tr>,
      );
    }
  });

  return (
    <div className="ax-table-wrap">
      <table className="ax-table lg-table">
        <caption className="ax-sr-only">{caption}</caption>
        <thead>
          <tr>
            {showSeed && <th scope="col">Seed</th>}
            <th scope="col">Team</th>
            <th scope="col">W-L</th>
            <th scope="col">Win %</th>
            <th scope="col">GB</th>
            <th scope="col" className="ax-hide-phone">
              Home
            </th>
            <th scope="col" className="ax-hide-phone">
              Away
            </th>
            <th scope="col" className="ax-hide-phone">
              Diff
            </th>
            <th scope="col">Streak</th>
            {hasLastTen && (
              <th scope="col" className="ax-hide-phone">
                L10
              </th>
            )}
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  );
}
