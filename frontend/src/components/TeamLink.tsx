import { useRef, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { nbaAnalyticsAPI } from '../api/nbaAnalytics';
import { nflAnalyticsAPI } from '../api/nflAnalytics';
import { preloadTeamPage } from '../routes/lazyPages';
import '../styles/PlayerSearch.css';

interface TeamLinkProps {
  teamId?: string | null;
  name: string;
  className?: string;
  children?: ReactNode;
  /** Which sport's team page to link to; defaults to 'nfl'. */
  sport?: 'nfl' | 'nba';
}

const STALE = 5 * 60 * 1000;

/** Team name linking to the team analytics page (NFL by default). Safe inside a role="button" card. */
export function TeamLink({ teamId, name, className, children, sport = 'nfl' }: TeamLinkProps) {
  const queryClient = useQueryClient();
  const warmed = useRef(false);
  if (!teamId) return <span className={className}>{children ?? name}</span>;
  const warm = () => {
    if (warmed.current) return;
    warmed.current = true;
    void preloadTeamPage();
    if (sport === 'nba') {
      void queryClient.prefetchQuery({
        queryKey: ['nba-analytics', 'team', teamId, { season: null, seasonType: 'REG', window: 'season' }],
        queryFn: () => nbaAnalyticsAPI.team(teamId),
        staleTime: STALE,
        retry: false,
      });
      return;
    }
    void queryClient.prefetchQuery({
      queryKey: ['nfl-analytics', 'team', teamId, { season: null, seasonType: 'REG', window: 'season' }],
      queryFn: () => nflAnalyticsAPI.team(teamId),
      staleTime: STALE,
      retry: false,
    });
  };
  return (
    <Link
      to={sport === 'nba' ? `/teams/nba/${teamId}` : `/teams/nfl/${teamId}`}
      className={`player-link ${className ?? ''}`.trim()}
      onClick={(e) => e.stopPropagation()}
      // The card is role="button": Enter/Space on the link must not select the card.
      onKeyDown={(e) => e.stopPropagation()}
      onMouseEnter={warm}
      onFocus={warm}
      onTouchStart={warm}
    >
      {children ?? name}
    </Link>
  );
}
