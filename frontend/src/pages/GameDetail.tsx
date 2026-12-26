import '../styles/pages.css';
import '../styles/GameDetail.css';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useGameDetail } from '../hooks/useGamesQuery';
import { useBoxScore } from '../hooks/useBoxScoreQuery';
import { BoxScore } from '../components/BoxScore';
import { TeamHeader } from '../components/game/TeamHeader';
import { PreviewTab } from '../components/game/PreviewTab';
import { LiveTab } from '../components/game/LiveTab';
import { RecapTab } from '../components/game/RecapTab';
import { GameOutlook } from '../components/game/GameOutlook';
import { NbaGameOutlook } from '../components/game/NbaGameOutlook';
import { AnalystPanel } from '../components/game/AnalystPanel';
import { PageSkeleton } from '../components/PageSkeleton';
import { SPORTS, type SportId } from '../config/sports';
import { useDocumentTitle } from '../hooks/useDocumentTitle';
import { apiErrorMessage } from '../utils/apiError';

type TabId = 'preview' | 'live' | 'recap' | 'box';

const TAB_SETS: Record<string, TabId[]> = {
  pre: ['preview'],
  in: ['live', 'box'],
  post: ['recap', 'box'],
};
const TAB_LABELS: Record<TabId, string> = { preview: 'Preview', live: 'Live', recap: 'Recap', box: 'Box Score' };

interface GameDetailProps {
  gameId: string;
  onBack: () => void;
  sport?: SportId;
}

export function GameDetail({ gameId, onBack, sport = 'nfl' }: GameDetailProps) {
  // useGameDetail keeps previous data and owns the SSE stream (open only while pre/in, closed on final).
  const { data: game, isError, error } = useGameDetail(sport, gameId);
  const state = game?.status?.state ?? 'pre';
  const tabs = TAB_SETS[state] ?? TAB_SETS.pre;
  const [activeTab, setActiveTab] = useState<TabId>(tabs[0]);

  // Keep the user's tab if it is still valid for the new state, else jump to the first tab of the new set.
  useEffect(() => {
    setActiveTab((cur) => (tabs.includes(cur) ? cur : tabs[0]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state]);
  const shownTab: TabId = tabs.includes(activeTab) ? activeTab : tabs[0];

  const box = useBoxScore(gameId, sport, !!game && shownTab === 'box', state === 'in');
  const away = game?.awayTeam?.abbreviation;
  const home = game?.homeTeam?.abbreviation;
  useDocumentTitle(away && home ? `${away} @ ${home} · ${SPORTS[sport].label}` : `${SPORTS[sport].label} game`);

  if (!game) {
    return (
      <div className="game-detail">
        <button onClick={onBack} className="back-btn">
          ← Back
        </button>
        {isError ? (
          <div className="error" role="alert">
            {(error as { response?: { status?: number } } | null)?.response?.status === 404
              ? `We couldn't find this ${SPORTS[sport].label} game. The link may be for a different sport or an old game id.`
              : apiErrorMessage(error, "Couldn't load this game. Check your connection and try again.")}
          </div>
        ) : (
          <PageSkeleton />
        )}
      </div>
    );
  }

  return (
    <div className="game-detail">
      <button onClick={onBack} className="back-btn">
        ← Back
      </button>

      <TeamHeader game={game} hasSituation={SPORTS[sport].hasSituation} sport={sport} />

      {sport === 'nfl' && (
        <Link className="gd-analytics-link" to={`/analytics?game=${encodeURIComponent(game.id)}`}>
          Open in Analytics
        </Link>
      )}

      {sport === 'nba' && (
        <Link className="gd-analytics-link" to={`/analytics?sport=nba&game=${encodeURIComponent(game.id)}`}>
          Open in Analytics
        </Link>
      )}

      {sport === 'nfl' && game.status?.state === 'pre' && <GameOutlook gameId={game.id} />}

      {sport === 'nba' && game.status?.state === 'pre' && <NbaGameOutlook gameId={game.id} awayTeam={game.awayTeam} homeTeam={game.homeTeam} />}

      <AnalystPanel sport={sport} gameId={game.id} />

      {tabs.length > 1 && (
        <div className="tabs" role="tablist">
          {tabs.map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={shownTab === t}
              className={`tab ${shownTab === t ? 'active' : ''}`}
              onClick={() => setActiveTab(t)}
            >
              {TAB_LABELS[t]}
            </button>
          ))}
        </div>
      )}

      <div className="gd-content">
        {shownTab === 'preview' && <PreviewTab game={game} sport={sport} />}
        {shownTab === 'live' && <LiveTab game={game} sport={sport} />}
        {shownTab === 'recap' && <RecapTab game={game} sport={sport} />}
        {shownTab === 'box' && <BoxScore data={box.data} isLoading={box.isLoading} isError={box.isError} sport={sport} />}      </div>
    </div>
  );
}
