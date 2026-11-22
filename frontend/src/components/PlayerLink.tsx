import { useRef } from 'react';
import { Link } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { prefetchPlayer } from '../hooks/usePlayerQueries';
import type { PlayerSport } from '../api/client';
import '../styles/PlayerSearch.css';

interface PlayerLinkProps {
  sport: PlayerSport;
  id?: string | number | null;
  name: string;
  className?: string;
}

export function PlayerLink({ sport, id, name, className }: PlayerLinkProps) {
  const queryClient = useQueryClient();
  const warmed = useRef(false);
  if (!id) return <span className={className}>{name}</span>;
  const warm = () => {
    if (warmed.current) return;
    warmed.current = true;
    prefetchPlayer(queryClient, sport, String(id));
  };
  return (
    <Link
      to={`/players/${sport}/${id}`}
      className={`player-link ${className ?? ''}`.trim()}
      onClick={(e) => e.stopPropagation()}
      onMouseEnter={warm}
      onFocus={warm}
      onTouchStart={warm}
    >
      {name}
    </Link>
  );
}
