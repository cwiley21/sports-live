import '../styles/pages.css';
import { useNavigate } from 'react-router-dom';
import { Scoreboard } from '../components/Scoreboard';
import { useNewsFor } from '../hooks/useNewsQuery';
import { useSportOrder } from '../hooks/useSportOrder';
import { SPORTS, SPORT_ORDER, gamePath, type SportId } from '../config/sports';
import { useAppStore } from '../store/appStore';

function NewsPanel({ sport }: { sport: SportId }) {
  const news = useNewsFor(sport);
  const articles = (news.data?.articles || []).slice(0, 8);

  return (
    <>
      <div className="news-panel">
        <div className="news-panel-header">
          <span className="news-badge">{SPORTS[sport].label}</span>
          <span className="news-subtitle">Latest news</span>
        </div>
        {news.isPending ? (
          <div className="loading">Loading news...</div>
        ) : articles.length === 0 ? (
          <div className="empty-state">
            <p>No news right now.</p>
          </div>
        ) : (
          <ul className="news-list">
            {articles.map((article, index) => (
              <li key={article.link || article.headline || index}>
                <a className="news-link" href={article.link || '#'} target="_blank" rel="noreferrer">
                  <span className="news-headline">{article.headline || 'Untitled headline'}</span>
                  {article.description ? (
                    <span className="news-description">{article.description}</span>
                  ) : null}
                </a>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}

export function ScoresPage() {
  const navigate = useNavigate();
  const setSport = useAppStore((s) => s.setSport);
  const sections = useSportOrder({ hideOffSeason: true });
  // News stays for every sport: visible ones first, then off-season ones.
  const shown = new Set<SportId>(sections.map((s) => s.sport));
  const newsSports = [...sections.map((s) => s.sport), ...SPORT_ORDER.filter((sp) => !shown.has(sp))];

  return (
    <div className="page scores-layout">
      <div className="scores-main">
        {sections.map(({ sport, query }) => (
          <Scoreboard
            key={sport}
            sport={sport}
            query={query}
            onGameSelect={(id) => {
              setSport(sport);
              navigate(gamePath(sport, id));
            }}
          />
        ))}
      </div>
      <aside className="scores-news" aria-label="News">
        {newsSports.map((sport) => (
          <NewsPanel key={sport} sport={sport} />
        ))}
      </aside>
    </div>
  );
}
