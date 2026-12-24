import '../styles/pages.css';
import '../styles/Swiss.css';
import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Scoreboard } from '../components/Scoreboard';
import { useNewsFor } from '../hooks/useNewsQuery';
import { useSportOrder } from '../hooks/useSportOrder';
import { gameInsightsAPI } from '../api/gameInsights';
import { SPORTS, SPORT_ORDER, gamePath, type SportId } from '../config/sports';
import { useAppStore } from '../store/appStore';

function formatAge(iso?: string | null): string | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  const mins = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.round(hrs / 24)}d ago`;
}

function NewsPanel({ sport }: { sport: SportId }) {
  const news = useNewsFor(sport);
  const articles = (news.data?.articles || []).slice(0, 6);

  return (
    <div className="sw-card">
      <div className="sw-card-head">
        <h2 className="sw-card-title">{SPORTS[sport].label} news</h2>
        <span className="sw-card-sub">Latest</span>
      </div>
      {news.isPending ? (
        <div className="loading">Loading news...</div>
      ) : articles.length === 0 ? (
        <p className="ax-note" style={{ margin: 0 }}>No news right now.</p>
      ) : (
        <div>
          {articles.map((article, index) => {
            const age = formatAge((article as { published?: string | null }).published);
            return (
              <a
                key={article.link || article.headline || index}
                className="sw-news-item"
                href={article.link || '#'}
                target="_blank"
                rel="noreferrer"
              >
                {article.image ? (
                  <img className="sw-news-thumb" src={article.image} alt="" loading="lazy" />
                ) : (
                  <span className="sw-news-thumb">{SPORTS[sport].label}</span>
                )}
                <div>
                  <div className="sw-news-head">{article.headline || 'Untitled headline'}</div>
                  <div className="sw-news-meta">
                    <span className="sw-tag">{SPORTS[sport].label}</span>
                    {age && <span>{age}</span>}
                  </div>
                </div>
              </a>
            );
          })}
        </div>
      )}
    </div>
  );
}

function ModelSpotlight() {
  const q = useQuery({
    queryKey: ['public-model-lab', 'nfl'],
    queryFn: () => gameInsightsAPI.publicModelLab('nfl'),
    staleTime: 300_000,
  });
  const lab = q.data;
  const primary = lab?.models?.[0];

  return (
    <section className="sw-card">
      <div className="sw-card-head">
        <h2 className="sw-card-title">Model spotlight</h2>
        <span className={`sw-tag ${primary?.status === 'live' ? 'pos' : ''}`}>
          {primary?.status === 'live' ? 'Live' : 'Public lab'}
        </span>
      </div>
      <div className="sw-strong" style={{ fontSize: 14 }}>
        {primary?.name ?? 'NFL Win Probability'}
      </div>
      <div className="sw-dim" style={{ fontSize: 12, marginTop: 4, lineHeight: 1.45 }}>
        {lab?.model && lab?.elo
          ? `Brier ${lab.model.brier.toFixed(4)} vs Elo ${lab.elo.brier.toFixed(4)} over ${lab.n_total.toLocaleString()} games`
          : 'Calibration chart, baselines, and live track record'}
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 12, fontSize: 12 }}>
        <span className="sw-dim">{lab?.live ? `${lab.live.n_graded} live graded` : 'Read-only'}</span>
        <Link to="/analytics?sport=nfl&section=lab" style={{ color: 'var(--text-bright)', fontWeight: 600, textDecoration: 'underline', textUnderlineOffset: 3 }}>
          Open Model Lab
        </Link>
      </div>
    </section>
  );
}

export function ScoresPage() {
  const navigate = useNavigate();
  const setSport = useAppStore((s) => s.setSport);
  const [filter, setFilter] = useState<'all' | SportId>('all');
  const sections = useSportOrder({ hideOffSeason: true });
  const shown = new Set<SportId>(sections.map((s) => s.sport));
  const newsSports = [...sections.map((s) => s.sport), ...SPORT_ORDER.filter((sp) => !shown.has(sp))];

  const allGameIds = useMemo(
    () => sections.flatMap((s) => (s.query.data?.games ?? []).map((g) => g.id)),
    [sections],
  );
  const ctxQ = useQuery({
    queryKey: ['scores-context', allGameIds.join(',')],
    queryFn: () => gameInsightsAPI.scoresContext(allGameIds),
    enabled: allGameIds.length > 0,
    staleTime: 60_000,
  });

  const visibleSections = filter === 'all' ? sections : sections.filter((s) => s.sport === filter);

  return (
    <div className="page" style={{ maxWidth: 1280, margin: '0 auto', padding: 'var(--space-md) var(--space-lg)' }}>
      <div className="sw-scores-top">
        <div className="sw-scores-title-group">
          <h1 className="sw-scores-h1">Scores</h1>
          <div className="sw-pills" role="group" aria-label="Filter sports">
            <button
              type="button"
              className={`sw-pill ${filter === 'all' ? 'active' : ''}`}
              onClick={() => setFilter('all')}
            >
              All sports
            </button>
            {sections.map(({ sport, query }) => {
              const liveCount = (query.data?.games ?? []).filter((g) => g.isLive).length;
              const totalCount = query.data?.games.length ?? 0;
              return (
                <button
                  key={sport}
                  type="button"
                  className={`sw-pill ${filter === sport ? 'active' : ''}`}
                  onClick={() => setFilter(sport)}
                >
                  {liveCount > 0 && <span className="sw-live-dot" />}
                  {SPORTS[sport].label}
                  {liveCount > 0 ? ` · ${liveCount} Live` : totalCount > 0 ? ` · ${totalCount}` : ''}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      <div className="scores-layout" style={{ padding: 0 }}>
        <div className="scores-main">
          {visibleSections.map(({ sport, query }) => (
            <Scoreboard
              key={sport}
              sport={sport}
              query={query}
              contextMap={ctxQ.data?.games}
              onGameSelect={(id) => {
                setSport(sport);
                navigate(gamePath(sport, id));
              }}
            />
          ))}
        </div>
        <aside className="scores-news" aria-label="News and models" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <ModelSpotlight />
          {newsSports.slice(0, 2).map((sport) => (
            <NewsPanel key={sport} sport={sport} />
          ))}
        </aside>
      </div>
    </div>
  );
}
