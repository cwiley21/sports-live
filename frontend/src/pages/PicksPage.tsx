import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import type { SportId } from '../config/sports';
import type { PlayerProp } from '../api/client';
import { useSlipStore, type SlipContext, type SlipLeg } from '../store/slipStore';
import { Slip } from '../components/picks/Slip';
import { SlipBar, useIsWideSlip } from '../components/picks/SlipBar';
import { useBoardGames } from '../hooks/useBoardGames';
import { formatPropStat } from '../utils/propLabels';
import { MyPicksList } from '../components/picks/MyPicksList';
import { GameRail } from '../components/picks/GameRail';
import { PropBoard } from '../components/picks/PropBoard';
import { TopPicks } from '../components/picks/TopPicks';
import { GameLinesRow } from '../components/picks/GameLinesRow';
import { orderGames } from '../components/picks/GameRail';
import { isGameLocked } from '../utils/gameState';
import '../styles/Picks.css';

export function PicksPage() {
  const [mode, setMode] = useState<'lines' | 'props'>('props');
  const [view, setView] = useState<'board' | 'picks'>('board');
  const { slates, gameById, gameIds, settled } = useBoardGames();
  const pruneStale = useSlipStore((s) => s.pruneStale);
  const parlay = useSlipStore((s) => s.parlay);
  const toggleLeg = useSlipStore((s) => s.toggleLeg);
  const replaceParlay = useSlipStore((s) => s.replaceParlay);
  const [tapMessage, setTapMessage] = useState<string | null>(null);
  const [pendingReplace, setPendingReplace] = useState<{ ctx: SlipContext; leg: SlipLeg } | null>(null);

  // Props mode: Top picks landing unless ?game= names a known game (sport resolved from gameById).
  const [searchParams, setSearchParams] = useSearchParams();
  const gameParam = searchParams.get('game');
  const boardEntry = gameParam ? gameById.get(gameParam) : undefined;
  const boardGameId: string | null = boardEntry ? gameParam : null;
  const selectBoardGame = (id: string | null) => {
    const next = new URLSearchParams(searchParams);
    if (id) next.set('game', id);
    else next.delete('game');
    setSearchParams(next, { replace: true });
  };

  // Only prune once every sport slate has loaded successfully, so a slow/failed sport never wipes its slip items.
  useEffect(() => {
    if (settled && gameIds.length > 0) pruneStale(new Set(gameIds));
  }, [settled, gameIds, pruneStale]);

  const onTap = (prop: PlayerProp, pick: 'more' | 'less') => {
    const entry = gameById.get(String(prop.game_id));
    const g = entry?.game;
    const ctx: SlipContext = {
      sport: entry?.sport ?? (prop.sport as SportId),
      gameId: String(prop.game_id),
      gameLabel:
        g?.awayTeam?.abbreviation && g?.homeTeam?.abbreviation
          ? `${g.awayTeam.abbreviation} @ ${g.homeTeam.abbreviation}`
          : String(prop.game_id),
    };
    const leg: SlipLeg = {
      propId: prop.id,
      playerName: prop.player_name,
      playerEspnId: prop.player_espn_id,
      team: prop.team,
      statType: prop.stat_type,
      line: prop.line,
      pick,
    };
    const { result, existing } = toggleLeg(ctx, leg);
    if (result === 'cap') {
      setPendingReplace(null);
      setTapMessage('Parlays max out at 6 legs');
    } else if (result === 'duplicate' && existing) {
      setPendingReplace(null);
      setTapMessage(
        `${existing.playerName} ${formatPropStat(existing.statType)} is already in this parlay. Remove that leg first.`,
      );
    } else if (result === 'needs-replace') {
      setTapMessage(null);
      setPendingReplace({ ctx, leg });
    } else {
      setTapMessage(null);
      setPendingReplace(null);
    }
  };
  const legCount = parlay?.legs.length ?? 0;
  const singleCount = useSlipStore((s) => s.singles.length);
  const hasSlip = legCount + singleCount > 0;
  const wide = useIsWideSlip();

  const gamesPending = slates.some((sl) => sl.pending);
  const noGames = !gamesPending && slates.every((sl) => sl.games.length === 0);

  return (
    <div className={`predictions-page${hasSlip ? ' has-slip' : ''}`}>
      <div className="page-header">
        <h1>Picks</h1>
      </div>
      <div className="subtab-selector view-switch" role="group" aria-label="Picks view">
        <button
          type="button"
          className={`sport-btn ${view === 'board' ? 'active' : ''}`}
          aria-pressed={view === 'board'}
          onClick={() => setView('board')}
        >
          Board
        </button>
        <button
          type="button"
          className={`sport-btn ${view === 'picks' ? 'active' : ''}`}
          aria-pressed={view === 'picks'}
          onClick={() => setView('picks')}
        >
          My picks
        </button>
      </div>
      {view === 'picks' ? (
        <MyPicksList />
      ) : (
      <>
      <div className="picks-layout">
      <div className="picks-main">
      <div className="subtab-selector mode-switch" role="group" aria-label="Board mode">
        <button
          className={`sport-btn ${mode === 'lines' ? 'active' : ''}`}
          aria-pressed={mode === 'lines'}
          onClick={() => setMode('lines')}
        >
          Lines
        </button>
        <button
          className={`sport-btn ${mode === 'props' ? 'active' : ''}`}
          aria-pressed={mode === 'props'}
          onClick={() => setMode('props')}
        >
          Player props
        </button>
      </div>

      <div className="props-tab">
        <div className="section">
          <h2>{mode === 'lines' ? 'Lines' : 'Player props'}</h2>
          {gamesPending && <div className="skeleton-block" />}
          {noGames ? (
            <div className="off-season-notice">
              <p className="off-season-title">No games scheduled</p>
              <p className="off-season-detail">No games are scheduled right now. Picks will appear once games are on the slate.</p>
            </div>
          ) : (
            <>
              <GameRail slates={slates} selectedGameId={boardGameId} onSelect={selectBoardGame} />
              {mode === 'lines' ? (
                <div className="lines-list">
                  {boardGameId && boardEntry ? (
                    <GameLinesRow key={boardGameId} sport={boardEntry.sport} game={boardEntry.game} />
                  ) : (
                    slates.map((sl) =>
                      orderGames(sl.games).map((game) => <GameLinesRow key={game.id} sport={sl.sport} game={game} />),
                    )
                  )}
                </div>
              ) : (
                <>
                  {parlay && parlay.gameId !== boardGameId && (
                    <p className="parlay-binding-note">Parlay is for {parlay.gameLabel}</p>
                  )}
                  {tapMessage && (
                    <div className="replace-prompt" role="status">
                      {tapMessage}
                    </div>
                  )}
                  {pendingReplace && parlay && (
                    <div className="replace-prompt" role="status">
                      <span>
                        Start a new parlay for {pendingReplace.ctx.gameLabel}? This clears your {parlay.legs.length} legs from{' '}
                        {parlay.gameLabel}.
                      </span>
                      <button
                        type="button"
                        className="submit-btn"
                        onClick={() => {
                          replaceParlay(pendingReplace.ctx, pendingReplace.leg);
                          setPendingReplace(null);
                        }}
                      >
                        Replace
                      </button>
                      <button type="button" className="submit-btn" onClick={() => setPendingReplace(null)}>
                        Cancel
                      </button>
                    </div>
                  )}
                  {boardGameId && boardEntry ? (
                    <PropBoard
                      key={boardGameId}
                      sport={boardEntry.sport}
                      gameId={boardGameId}
                      locked={isGameLocked(boardEntry.game)}
                      onTap={onTap}
                    />
                  ) : (
                    <TopPicks slates={slates} onTap={onTap} />
                  )}
                </>
              )}
            </>
          )}
        </div>
      </div>

      </div>
      {wide && (
        <div className="slip-rail">
          <Slip emptyFallback={<MyPicksList compact />} />
        </div>
      )}
      </div>
      {!wide && <SlipBar />}
      </>
      )}
    </div>
  );
}
