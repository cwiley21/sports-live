import { useEffect, useMemo, useState } from 'react';
import { useMyPredictions, type Prediction } from '../../hooks/usePredictionsQuery';
import { useBoardGames } from '../../hooks/useBoardGames';
import { isGameLive } from '../../utils/gameState';
import { formatPts } from '../../utils/payout';
import { isOpen, isParlayPick, pickNet, pickStatus, type PickStatus } from '../../utils/pickStatus';
import { PickCard } from './PickCard';

const PAGE = 20;
const POLL_MS = 30000;

type Tab = 'open' | 'settled';

const startMs = (p: Prediction, startTime?: string | null): number => {
  const t = new Date(startTime ?? p.game_start_time ?? p.created_at).getTime();
  return Number.isNaN(t) ? 0 : t;
};

interface Props {
  /** Compact rail variant: open picks only, no tabs or summary. */
  compact?: boolean;
}

export function MyPicksList({ compact = false }: Props) {
  const { data, isLoading, error, refetch } = useMyPredictions();
  const { gameById } = useBoardGames();
  const [tab, setTab] = useState<Tab>('open');
  const [shown, setShown] = useState(PAGE);

  const rows = useMemo(
    () =>
      (data?.predictions ?? []).map((p) => {
        const game = isParlayPick(p) ? null : (gameById.get(p.game_id)?.game ?? null);
        return { p, game, status: pickStatus(p, game) as PickStatus };
      }),
    [data, gameById],
  );

  const open = useMemo(
    () =>
      rows
        .filter((r) => isOpen(r.status))
        .sort((a, b) => {
          const live = Number(b.status === 'live') - Number(a.status === 'live');
          return live || startMs(a.p, a.game?.startTime) - startMs(b.p, b.game?.startTime);
        }),
    [rows],
  );
  const settled = useMemo(
    () =>
      rows
        .filter((r) => !isOpen(r.status))
        .sort((a, b) => new Date(b.p.created_at).getTime() - new Date(a.p.created_at).getTime()),
    [rows],
  );

  // Poll only while a game with an open pick is live.
  const anyLive = open.some((r) => isGameLive(r.game) || r.status === 'live');
  useEffect(() => {
    if (!anyLive) return;
    const id = window.setInterval(() => void refetch(), POLL_MS);
    return () => window.clearInterval(id);
  }, [anyLive, refetch]);

  if (compact) {
    if (open.length === 0) return null;
    return (
      <aside className="my-picks my-picks--rail" aria-label="Open picks">
        <strong>Open picks</strong>
        <div className="my-picks__list">
          {open.map((r) => (
            <PickCard key={r.p.id} prediction={r.p} game={r.game} />
          ))}
        </div>
      </aside>
    );
  }

  const list = tab === 'open' ? open : settled.slice(0, shown);
  const current = tab === 'open' ? open : settled;
  const staked = current.reduce((sum, r) => sum + (r.p.wager_amount ?? 0), 0);
  const net = settled.reduce((sum, r) => sum + pickNet(r.p, r.status), 0);
  const summary =
    tab === 'open'
      ? `${open.length} open · ${formatPts(staked)} pts staked`
      : `${settled.length} settled · ${formatPts(staked)} pts staked · net ${net > 0 ? '+' : net < 0 ? '-' : ''}${formatPts(Math.abs(net))} pts`;

  return (
    <section className="my-picks">
      <div className="subtab-selector" role="group" aria-label="My picks">
        <button
          type="button"
          className={`sport-btn ${tab === 'open' ? 'active' : ''}`}
          aria-pressed={tab === 'open'}
          onClick={() => setTab('open')}
        >
          Open ({open.length})
        </button>
        <button
          type="button"
          className={`sport-btn ${tab === 'settled' ? 'active' : ''}`}
          aria-pressed={tab === 'settled'}
          onClick={() => setTab('settled')}
        >
          Settled ({settled.length})
        </button>
      </div>

      {isLoading && <div className="loading">Loading your picks...</div>}
      {error && !data && (
        <div className="error">
          Error loading picks. <button onClick={() => refetch()}>Retry</button>
        </div>
      )}
      {data && (
        <>
          <p className="my-picks__summary">{summary}</p>
          {list.length === 0 && (
            <div className="empty-state">
              <p>{tab === 'open' ? 'No open picks. Make a pick from the board.' : 'No settled picks yet.'}</p>
            </div>
          )}
          <div className="my-picks__list">
            {list.map((r) => (
              <PickCard key={r.p.id} prediction={r.p} game={r.game} />
            ))}
          </div>
          {tab === 'settled' && settled.length > shown && (
            <button type="button" className="submit-btn" onClick={() => setShown((n) => n + PAGE)}>
              Show more
            </button>
          )}
        </>
      )}
    </section>
  );
}

export default MyPicksList;
