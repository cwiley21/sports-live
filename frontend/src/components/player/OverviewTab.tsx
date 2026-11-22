import { Link } from 'react-router-dom';
import type { OverviewHigh, PlayerOverview, PlayerProfile } from '../../api/client';
import { gamePath, isSportId } from '../../config/sports';
import { GameLogRows, logColumns } from './GameLogRows';
import '../../styles/skeleton.css';
import { usePlayerNews } from '../../hooks/usePlayerQueries';
import TrendChart from './TrendChart';
import { GROUPED_SPORTS, NBA_LOG_COLS, fmtStat, stripCols, type StatCol } from './playerStats';

const HEALTHY = new Set(['', 'active', 'healthy']);

function labelFor(key: string, strip: StatCol[]): StatCol {
  const hit =
    strip.find((c) => c.key === key) ??
    NBA_LOG_COLS.find((c) => c.key === key) ??
    Object.values(GROUPED_SPORTS).flatMap((gs) => gs.flatMap((g) => g.cols)).find((c) => c.key === key);
  return hit ?? { key, label: key.toUpperCase() };
}

function fmtDate(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

function ordinal(n: number): string {
  const suffix = ['th', 'st', 'nd', 'rd'];
  const v = n % 100;
  return `${n}${suffix[(v - 20) % 10] ?? suffix[v] ?? suffix[0]}`;
}

export function OverviewSkeleton() {
  return (
    <div className="overview-skeleton" aria-busy="true">
      <div className="skeleton-block" style={{ height: 90 }} />
      <div className="overview-grid">
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <div key={i} className="skeleton-block" style={{ height: 150 }} />
        ))}
      </div>
      <div className="skeleton-block" style={{ height: 160 }} />
    </div>
  );
}

function HighCell({ h, sport, fmt }: { h: OverviewHigh | null | undefined; sport: string; fmt: (v: number) => string }) {
  if (!h) return <td>-</td>;
  return (
    <td>
      <Link to={isSportId(sport) ? gamePath(sport, h.game_id) : `/games/${h.game_id}`} className="overview-high-link">
        <strong>{fmt(h.value)}</strong>
        <span className="muted">
          {' '}
          {h.opp_abbr ? `vs ${h.opp_abbr}` : ''} {fmtDate(h.date)}
        </span>
      </Link>
    </td>
  );
}

function PlayerNews({ sport, espnId }: { sport: PlayerProfile['sport']; espnId: string }) {
  const news = usePlayerNews(sport, espnId);
  const articles = (news.data?.articles ?? []).slice(0, 6);
  return (
    <section className="overview-section">
      <h3 className="player-section-title">News</h3>
      {news.isPending ? (
        <div className="muted player-empty">Loading news...</div>
      ) : articles.length === 0 ? (
        <div className="muted player-empty">No recent news</div>
      ) : (
        <ul className="news-list">
          {articles.map((a, i) => (
            <li key={a.link || a.headline || i}>
              <a className="news-link" href={a.link || '#'} target="_blank" rel="noreferrer">
                <span className="news-headline">{a.headline || 'Untitled headline'}</span>
                {a.description && a.description !== a.headline ? (
                  <span className="news-description">{a.description}</span>
                ) : null}
                {a.published ? <span className="news-description muted">{fmtDate(a.published)}</span> : null}
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function OverviewTab({
  profile,
  overview,
  isLoading,
  isError,
}: {
  profile: PlayerProfile;
  overview: PlayerOverview | undefined;
  isLoading: boolean;
  isError: boolean;
}) {
  if (isLoading && !overview) return <OverviewSkeleton />;
  if (isError || !overview) return <div className="error">Could not load overview.</div>;

  const { sport } = profile;
  const strip = stripCols(sport, profile.position_abbr);
  const lbl = (k: string) => labelFor(k, strip);
  // MLB needs key-aware formatting (innings, .287 rates); other sports keep plain formatting.
  const fmtK = (v: number | null | undefined, k: string) => (sport === 'mlb' ? fmtStat(v, lbl(k)) : fmtStat(v));
  const { bio } = overview;

  const bioItems: [string, string][] = [];
  if (bio.age != null) bioItems.push(['Age', String(bio.age)]);
  if (bio.height_display || bio.weight_lb != null) {
    bioItems.push([
      'Height / Weight',
      [bio.height_display, bio.weight_lb != null ? `${Math.round(bio.weight_lb)} lb` : null]
        .filter(Boolean)
        .join(' / '),
    ]);
  }
  if (bio.college) bioItems.push(['College', bio.college]);
  if (bio.draft) {
    const d = bio.draft;
    const text = [d.year ? String(d.year) : null, d.round ? `Rd ${d.round}` : null, d.pick ? `Pick ${ordinal(d.pick)}` : null]
      .filter(Boolean)
      .join(', ');
    if (text) bioItems.push(['Draft', text]);
  }
  if (bio.years_pro != null) bioItems.push(['Years Pro', bio.years_pro === 0 ? 'Rookie' : String(bio.years_pro)]);
  if (bio.birth_place) bioItems.push(['Birthplace', bio.birth_place]);

  const inj = overview.injury;
  const showInjury = !!inj && !HEALTHY.has((inj.injury_status ?? '').toLowerCase());
  const hasGames = overview.trends.stats.some((s) => s.points.length > 0) || overview.last_5.length > 0;
  const last5Cols = logColumns(sport, overview.last_5).slice(0, 8);

  return (
    <div className="player-overview">
      {bioItems.length > 0 && (
        <section className="overview-section">
          <h3 className="player-section-title">Bio</h3>
          <dl className="overview-bio">
            {bioItems.map(([k, v]) => (
              <div key={k} className="overview-bio-item">
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      {showInjury && inj && (
        <section className="overview-section overview-injury">
          <strong>{inj.injury_status}</strong>
          {inj.injury_detail ? <span> - {inj.injury_detail}</span> : null}
          {inj.expected_return ? <span className="muted"> (expected return: {inj.expected_return})</span> : null}
        </section>
      )}

      {!hasGames ? (
        <div className="muted player-empty">No games stored for this player yet.</div>
      ) : (
        <>
          <section className="overview-section">
            <h3 className="player-section-title">Season vs Career</h3>
            <div className="boxscore-scroll">
              <table className="boxscore-table player-table">
                <thead>
                  <tr>
                    <th className="boxscore-player-col">Avg</th>
                    {overview.comparison.map((c) => (
                      <th key={c.key}>{lbl(c.key).label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className="boxscore-player-col">{overview.season_label ?? 'Season'}</td>
                    {overview.comparison.map((c) => (
                      <td key={c.key}>{fmtK(c.season_avg, c.key)}</td>
                    ))}
                  </tr>
                  <tr>
                    <td className="boxscore-player-col">Career</td>
                    {overview.comparison.map((c) => (
                      <td key={c.key}>{fmtK(c.career_avg, c.key)}</td>
                    ))}
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section className="overview-section">
            <h3 className="player-section-title">Highs</h3>
            <div className="boxscore-scroll">
              <table className="boxscore-table player-table">
                <thead>
                  <tr>
                    <th className="boxscore-player-col">High</th>
                    {overview.keys.map((k) => (
                      <th key={k}>{lbl(k).label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className="boxscore-player-col">Season</td>
                    {overview.keys.map((k) => (
                      <HighCell key={k} h={overview.highs.season[k]} sport={sport} fmt={(v) => fmtK(v, k)} />
                    ))}
                  </tr>
                  <tr>
                    <td className="boxscore-player-col">Career</td>
                    {overview.keys.map((k) => (
                      <HighCell key={k} h={overview.highs.career[k]} sport={sport} fmt={(v) => fmtK(v, k)} />
                    ))}
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section className="overview-section">
            <h3 className="player-section-title">Last 5 Games</h3>
            <GameLogRows sport={sport} rows={overview.last_5} cols={last5Cols} />
          </section>

          <section className="overview-section">
            <h3 className="player-section-title">
              Recent Form{overview.season_label ? ` - ${overview.season_label}` : ''}
            </h3>
            <div className="overview-grid">
              {overview.trends.stats.map((s) => (
                <div key={s.key} className="trend-card">
                  <div className="trend-card-head">
                    <span>{lbl(s.key).label}</span>
                    <span className="muted">Avg {fmtK(s.season_avg, s.key)}</span>
                  </div>
                  {s.points.length ? (
                    <TrendChart statKey={s.key} label={lbl(s.key).label} points={s.points} seasonAvg={s.season_avg} />
                  ) : (
                    <div className="muted player-empty">No games</div>
                  )}
                </div>
              ))}
            </div>
          </section>
        </>
      )}

      <PlayerNews sport={sport} espnId={profile.espn_id} />
    </div>
  );
}
