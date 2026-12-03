import { useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import '../styles/pages.css';
import '../styles/BoxScore.css';
import '../styles/PlayerPage.css';
import type { PlayerSport } from '../api/client';
import { usePlayerOverview, usePlayerProfile } from '../hooks/usePlayerQueries';
import { PlayerHeader } from '../components/player/PlayerHeader';
import { OverviewSkeleton, OverviewTab } from '../components/player/OverviewTab';
import { GameLogTab } from '../components/player/GameLogTab';
import { SplitsTab } from '../components/player/SplitsTab';
import { SeasonsTab } from '../components/player/SeasonsTab';
import { AdvancedTab } from '../components/player/AdvancedTab';
import { usePlayerAdvanced } from '../hooks/useNflAnalytics';
import type { SeasonType, WindowId } from '../api/nflAnalytics';
import { NbaAdvancedTab } from '../components/nba/NbaAdvancedTab';
import { useNbaPlayerAdvanced } from '../hooks/useNbaAnalytics';
import { useFieldViewAvailable } from '../components/player/FieldViewSection';

type TabId = 'overview' | 'gamelog' | 'splits' | 'seasons' | 'advanced';
const TABS: { id: TabId; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'gamelog', label: 'Game Log' },
  { id: 'splits', label: 'Splits' },
  { id: 'seasons', label: 'Seasons' },
];

const ADV_WINDOWS: WindowId[] = ['season', 'l5', 'l10'];
const SEASON_TYPES: SeasonType[] = ['REG', 'POST', 'BOTH'];
const TAB_IDS: TabId[] = ['overview', 'gamelog', 'splits', 'seasons', 'advanced'];

export function PlayerPage({ sport, espnId }: { sport: PlayerSport; espnId: string }) {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  // URL state is whitelisted before use (T-12-59); the server validates again.
  const urlTab = params.get('tab');
  const advParam = params.get('adv') as WindowId | null;
  const stParam = params.get('st') as SeasonType | null;
  const seasonNum = Number(params.get('season'));
  const advWindow: WindowId = advParam && ADV_WINDOWS.includes(advParam) ? advParam : 'season';
  const seasonType: SeasonType = stParam && SEASON_TYPES.includes(stParam) ? stParam : 'REG';
  const advSeason = Number.isInteger(seasonNum) && seasonNum >= 1999 && seasonNum <= 2100 ? seasonNum : null;
  const setParam = useCallback(
    (key: string, value: string | null) =>
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (value == null) next.delete(key);
          else next.set(key, value);
          return next;
        },
        { replace: true },
      ),
    [setParams],
  );
  // Both queries start on mount (parallel; the profile does not gate the overview fetch).
  const { data: profile, isLoading, error } = usePlayerProfile(sport, espnId);
  const overview = usePlayerOverview(sport, espnId);
  const advanced = usePlayerAdvanced(sport, espnId, { season: advSeason, seasonType, window: advWindow });
  // Whether the tab exists is decided by the default view (latest season, regular season,
  // whole season), not by the current selection: a selection with no usable rows (say
  // Postseason for a non-playoff team) keeps the tab and its controls and shows an empty state.
  // When the URL already holds the defaults this is the same cached query.
  const advancedDefault = usePlayerAdvanced(sport, espnId, { season: null, seasonType: 'REG', window: 'season' });
  const nbaAdvanced = useNbaPlayerAdvanced(sport, espnId, { season: advSeason, seasonType, window: advWindow });
  const nbaDefault = useNbaPlayerAdvanced(sport, espnId, { season: null, seasonType: 'REG', window: 'season' });
  // Field view data (throw zones, run gaps, routes) also earns the NFL tab; NBA passes no id.
  const fieldAvailable = useFieldViewAvailable(sport === 'nfl' ? espnId : undefined, profile?.position_abbr);
  const showAdvanced =
    sport === 'nfl' &&
    (advancedDefault.data?.has_usable_group === true ||
      advanced.data?.has_usable_group === true ||
      fieldAvailable) ||
    // NBA: same rule against the NBA queries (each hook is disabled for the other sport).
    (sport === 'nba' && (nbaDefault.data?.has_usable_group === true || nbaAdvanced.data?.has_usable_group === true));
  const tab: TabId =
    TAB_IDS.includes(urlTab as TabId) && (urlTab !== 'advanced' || showAdvanced) ? (urlTab as TabId) : 'overview';
  const setTab = (id: TabId) => setParam('tab', id === 'overview' ? null : id);
  const tabs = showAdvanced ? [...TABS, { id: 'advanced' as TabId, label: 'Advanced' }] : TABS;

  const back = (
    <button onClick={() => navigate(-1)} className="back-btn">
      ← Back
    </button>
  );

  if (isLoading) {
    return (
      <div className="player-page">
        {back}
        <div className="player-skeleton" aria-busy="true" />
        <div className="skeleton-block skeleton-tabs" />
        <OverviewSkeleton />
      </div>
    );
  }

  if (error || !profile) {
    const notFound = axios.isAxiosError(error) && error.response?.status === 404;
    return (
      <div className="player-page">
        {back}
        <div className="muted player-empty">{notFound ? 'Player not found' : 'Could not load player.'}</div>
      </div>
    );
  }

  return (
    <div className="player-page">
      {back}
      <PlayerHeader profile={profile} />
      <div className="tabs" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            className={`tab ${tab === t.id ? 'active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div className="tab-content">
        {tab === 'overview' && (
          <OverviewTab
            profile={profile}
            overview={overview.data}
            isLoading={overview.isLoading}
            isError={overview.isError}
          />
        )}
        {tab === 'gamelog' && <GameLogTab profile={profile} />}
        {tab === 'splits' && <SplitsTab profile={profile} />}
        {tab === 'seasons' && <SeasonsTab profile={profile} />}
        {tab === 'advanced' && sport === 'nba' && showAdvanced && (
          <NbaAdvancedTab
            profile={profile}
            advanced={nbaAdvanced.data}
            isLoading={nbaAdvanced.isLoading}
            isError={nbaAdvanced.isError}
            isFetching={nbaAdvanced.isFetching}
            onRetry={() => void nbaAdvanced.refetch()}
            window={advWindow}
            onWindow={(w) => setParam('adv', w === 'season' ? null : w)}
            season={advSeason}
            onSeason={(s) => setParam('season', String(s))}
            seasonType={seasonType}
            onSeasonType={(t) => setParam('st', t === 'REG' ? null : t)}
          />
        )}
        {tab === 'advanced' && sport !== 'nba' && showAdvanced && (
          <AdvancedTab
            profile={profile}
            advanced={advanced.data}
            isLoading={advanced.isLoading}
            isError={advanced.isError}
            isFetching={advanced.isFetching}
            onRetry={() => void advanced.refetch()}
            window={advWindow}
            onWindow={(w) => setParam('adv', w === 'season' ? null : w)}
            season={advSeason}
            onSeason={(s) => setParam('season', String(s))}
            seasonType={seasonType}
            onSeasonType={(t) => setParam('st', t === 'REG' ? null : t)}
          />
        )}
      </div>
    </div>
  );
}
