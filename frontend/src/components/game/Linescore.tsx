import type { GameDetailData } from '../../api/client';
import { SPORTS, linescoreLabel, type SportId } from '../../config/sports';
import '../../styles/GameDetail.css';

export function Linescore({ game, sport }: { game: GameDetailData; sport: SportId }) {
  const away = game.awayTeam?.linescores ?? [];
  const home = game.homeTeam?.linescores ?? [];
  const n = Math.max(away.length, home.length);
  if (n === 0) return null;
  const label = (i: number) => linescoreLabel(sport, i);
  const row = (t: GameDetailData['awayTeam'], ls: number[]) => (
    <tr>
      <td className="gd-ls-team">{t?.abbreviation ?? '-'}</td>
      {Array.from({ length: n }, (_, i) => (
        <td key={i}>{ls[i] ?? '-'}</td>
      ))}
      <td className="gd-ls-total">{t?.score ?? 0}</td>
    </tr>
  );
  return (
    <section className="gd-card" aria-label={`${SPORTS[sport].periodLabel} scores`}>
      <h3 className="gd-card-title">Linescore</h3>
      <div className="gd-scroll">
        <table className="gd-table gd-linescore">
          <thead>
            <tr>
              <th className="gd-ls-team" />
              {Array.from({ length: n }, (_, i) => (
                <th key={i}>{label(i)}</th>
              ))}
              <th>T</th>
            </tr>
          </thead>
          <tbody>
            {row(game.awayTeam, away)}
            {row(game.homeTeam, home)}
          </tbody>
        </table>
      </div>
    </section>
  );
}
