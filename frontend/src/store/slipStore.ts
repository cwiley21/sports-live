import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';
import type { SportId } from '../config/sports';
import { eligibleLineSingles, type MovedLeg } from '../utils/parlay';

export const SLIP_MAX_LEGS = 6;

export interface SlipLeg {
  propId: number;
  playerName: string;
  playerEspnId?: string | null;
  team?: string;
  statType: string;
  line: number;
  pick: 'more' | 'less';
}

export interface SlipContext {
  sport: SportId;
  gameId: string;
  /** e.g. "DEN @ PHX"; used by the replace prompt */
  gameLabel: string;
}

export type PlayType = 'power' | 'flex';

export interface Parlay {
  sport: SportId;
  gameId: string;
  gameLabel: string;
  legs: SlipLeg[];
  playType: PlayType;
}

export type SingleMarket = 'moneyline' | 'spread' | 'over_under';
export type Placement = 'pregame' | 'live';
export interface PendingQuote {
  line: number | null;
  oddsAtPick: number | null;
  oddsProvider: string | null;
  fetchedAt: string | null;
}

export interface SingleItem {
  /** `${sport}:${gameId}:${market}` */
  id: string;
  sport: SportId;
  gameId: string;
  gameLabel: string;
  market: SingleMarket;
  /** team abbreviation, or OVER / UNDER */
  pick: string;
  label: string;
  line: number | null;
  oddsAtPick: number | null;
  stake: number | null;
  placement: Placement;
  oddsProvider?: string | null;
  fetchedAt?: string | null;
  pendingQuote?: PendingQuote | null;
  refused?: string | null;
}

export type SlipMode = 'singles' | 'parlay';

export type SingleToggleResult = 'added' | 'removed' | 'switched' | 'replaced-pregame' | 'blocked-live';

export function itemMovedView(item: SingleItem): MovedLeg | null {
  const q = item.pendingQuote;
  return q ? {
    sport: item.sport, game_id: item.gameId, market: item.market, pick: item.pick,
    old_line: item.line, old_odds: item.oddsAtPick, new_line: q.line, new_odds: q.oddsAtPick,
    new_provider: q.oddsProvider, new_fetched_at: q.fetchedAt,
  } : null;
}

export type ToggleResult = 'added' | 'removed' | 'switched' | 'needs-replace' | 'cap' | 'duplicate';

export function applyToggle(
  parlay: Parlay | null,
  ctx: SlipContext,
  leg: SlipLeg,
): { parlay: Parlay | null; result: ToggleResult; existing?: SlipLeg } {
  const legs = parlay?.legs ?? [];
  if (parlay && legs.length > 0 && (parlay.sport !== ctx.sport || parlay.gameId !== ctx.gameId)) {
    return { parlay, result: 'needs-replace' };
  }
  const byId = legs.find((l) => l.propId === leg.propId);
  if (parlay && byId) {
    if (byId.pick === leg.pick) {
      const rest = legs.filter((l) => l.propId !== leg.propId);
      return { parlay: rest.length ? { ...parlay, legs: rest } : null, result: 'removed' };
    }
    return {
      parlay: { ...parlay, legs: legs.map((l) => (l.propId === leg.propId ? { ...l, pick: leg.pick } : l)) },
      result: 'switched',
    };
  }
  const dup = legs.find((l) => l.playerName === leg.playerName && l.statType === leg.statType);
  if (dup) return { parlay, result: 'duplicate', existing: dup };
  if (legs.length >= SLIP_MAX_LEGS) return { parlay, result: 'cap' };
  const next: Parlay = parlay
    ? { ...parlay, legs: [...legs, leg] }
    : { ...ctx, legs: [leg], playType: 'power' };
  return { parlay: next, result: 'added' };
}

export function flexLocked(legCount: number): boolean {
  return legCount < 3;
}

export function resolvePlayType(
  playType: PlayType,
  legCount: number,
): { effective: PlayType; notice: string | null } {
  if (playType === 'flex' && flexLocked(legCount)) {
    return { effective: 'power', notice: 'Switched to Power (Flex needs 3 picks)' };
  }
  return { effective: playType, notice: null };
}

interface SlipState {
  notice: string | null;
  parlay: Parlay | null;
  /** null = empty draft */
  stake: number | null;
  singles: SingleItem[];
  /** game-parlay mode over line singles (separate from the prop SGP `parlay`) */
  mode: SlipMode;
  /** stake for the game parlay; separate from the prop SGP `stake` */
  lineStake: number | null;

  setMode: (m: SlipMode) => void;
  setLineStake: (n: number | null) => void;
  applyMovedLegs: (moved: MovedLeg[]) => void;
  toggleLeg: (ctx: SlipContext, leg: SlipLeg) => { result: ToggleResult; existing?: SlipLeg };
  replaceParlay: (ctx: SlipContext, leg: SlipLeg) => void;
  removeLeg: (propId: number) => void;
  setPlayType: (pt: PlayType) => void;
  setStake: (n: number | null) => void;
  clearParlay: () => void;
  toggleSingle: (item: Omit<SingleItem, 'stake' | 'placement' | 'pendingQuote' | 'refused'> & { placement?: Placement }) => SingleToggleResult;
  applyRefreshQuote: (id: string, quote: PendingQuote) => void;
  setRefused: (id: string, code: string | null) => void;
  setSingleStake: (id: string, stake: number | null) => void;
  removeSingle: (id: string) => void;
  clearSingles: () => void;
  pruneStale: (activeGameIds: Set<string>) => void;
  clearAll: () => void;
}

export const useSlipStore = create<SlipState>()(
  persist(
    (set, get) => ({
      notice: null,
      parlay: null,
      stake: 10,
      singles: [],
      mode: 'singles',
      lineStake: null,

      setMode: (mode) => set({ mode }),
      setLineStake: (lineStake) => set({ lineStake }),
      applyMovedLegs: (moved) =>
        set((s) => ({
          notice: null,
          singles: s.singles.map((x) => {
            const m = moved.find((mv) => `${mv.sport}:${mv.game_id}:${mv.market}` === x.id);
            return m ? { ...x, line: m.new_line, oddsAtPick: m.new_odds, pendingQuote: null, refused: null,
              ...(x.placement === 'live' ? {
                oddsProvider: m.new_provider === undefined ? x.oddsProvider : m.new_provider,
                fetchedAt: m.new_fetched_at === undefined ? x.fetchedAt : m.new_fetched_at,
              } : {}),
            } : x;
          }),
        })),
      applyRefreshQuote: (id, quote) => set((s) => ({
        notice: null,
        singles: s.singles.map((x) => {
          if (x.id !== id || x.placement !== 'live') return x;
          const lineChanged = (x.line == null) !== (quote.line == null) ||
            (x.line != null && quote.line != null && Math.abs(x.line - quote.line) > 1e-6);
          return x.oddsAtPick !== quote.oddsAtPick || lineChanged
            ? { ...x, pendingQuote: quote }
            : { ...x, pendingQuote: null, refused: null, oddsProvider: quote.oddsProvider, fetchedAt: quote.fetchedAt };
        }),
      })),
      setRefused: (id, code) => set((s) => ({ singles: s.singles.map(x => x.id === id ? { ...x, refused: code } : x) })),
      toggleLeg: (ctx, leg) => {
        const { parlay, result, existing } = applyToggle(get().parlay, ctx, leg);
        if (parlay !== get().parlay) set({ parlay });
        return { result, existing };
      },
      replaceParlay: (ctx, leg) =>
        set((s) => ({ parlay: { ...ctx, legs: [leg], playType: s.parlay?.playType ?? 'power' } })),
      removeLeg: (propId) =>
        set((s) => {
          if (!s.parlay) return {};
          const legs = s.parlay.legs.filter((l) => l.propId !== propId);
          return { parlay: legs.length ? { ...s.parlay, legs } : null };
        }),
      setPlayType: (playType) => set((s) => (s.parlay ? { parlay: { ...s.parlay, playType } } : {})),
      setStake: (stake) => set({ stake }),
      clearParlay: () => set({ parlay: null }),
      toggleSingle: (item) => {
        const next = { ...item, placement: item.placement ?? 'pregame' as Placement, pendingQuote: null, refused: null };
        const existing = get().singles.find((x) => x.id === item.id);
        if (!existing) {
          set((s) => ({ notice: null, singles: [...s.singles, { ...next, stake: null }] }));
          return 'added';
        }
        if (existing.placement === 'live' && next.placement === 'pregame') {
          set({ notice: null });
          return 'blocked-live';
        }
        if (existing.placement === 'pregame' && next.placement === 'live') {
          const marketName = { moneyline: 'Moneyline', spread: 'Spread', over_under: 'Total' }[item.market];
          set((s) => ({ notice: `Pregame ${marketName} pick replaced with the live line.`,
            singles: s.singles.map(x => x.id === item.id ? { ...next, stake: x.stake } : x) }));
          return 'replaced-pregame';
        }
        if (existing.pick === item.pick) {
          set((s) => ({ notice: null, singles: s.singles.filter((x) => x.id !== item.id) }));
          return 'removed';
        }
        set((s) => ({
          notice: null,
          singles: s.singles.map((x) =>
            x.id === item.id
              ? { ...x, ...next }
              : x,
          ),
        }));
        return 'switched';
      },
      setSingleStake: (id, stake) =>
        set((s) => ({ singles: s.singles.map((x) => (x.id === id ? { ...x, stake } : x)) })),
      removeSingle: (id) => set((s) => ({ notice: null, singles: s.singles.filter((x) => x.id !== id) })),
      clearSingles: () => set({ notice: null, singles: [] }),
      pruneStale: (activeGameIds) => {
        if (activeGameIds.size === 0) return;
        const { singles, parlay } = get();
        const keptSingles = singles.filter((x) => activeGameIds.has(x.gameId));
        const keepParlay = !parlay || activeGameIds.has(parlay.gameId);
        if (keptSingles.length === singles.length && keepParlay) return;
        set({ singles: keptSingles, parlay: keepParlay ? parlay : null });
      },
      clearAll: () => set({ notice: null, parlay: null, stake: null, singles: [], mode: 'singles', lineStake: null }),
    }),
    {
      name: 'slip-v1',
      version: 4,
      migrate: (persisted, version) => {
        const p = (persisted ?? {}) as {
          parlay?: Parlay | null;
          stake?: number | null;
          singles?: SingleItem[];
          mode?: SlipMode;
          lineStake?: number | null;
        };
        if (version < 2) {
          return {
            parlay: p.parlay ?? null,
            stake: p.stake ?? null,
            singles: [] as SingleItem[],
            mode: 'singles' as SlipMode,
            lineStake: null,
          };
        }
        if (version < 3) {
          p.singles = (p.singles ?? []).map((x) => ({ ...x, id: `${x.sport}:${x.gameId}:${x.market}` }));
          p.mode = 'singles';
          p.lineStake = null;
        }
        if (version < 4) {
          p.singles = (p.singles ?? []).map(x => ({ ...x, placement: 'pregame',
            oddsProvider: null, fetchedAt: null, pendingQuote: null, refused: null }));
        }
        return p;
      },
      storage: createJSONStorage(() => sessionStorage),
      partialize: (s) => ({
        parlay: s.parlay,
        stake: s.stake,
        singles: s.singles,
        mode: s.mode,
        lineStake: s.lineStake,
      }),
    },
  ),
);

/** Parlay view only when at least 2 eligible line singles exist; callers pass the locked-game set. */
export function effectiveMode(
  s: Pick<SlipState, 'mode' | 'singles'>,
  lockedGameIds: Set<string>,
): SlipMode {
  return s.mode === 'parlay' && eligibleLineSingles(s.singles, lockedGameIds).length >= 2
    ? 'parlay'
    : 'singles';
}

export const useParlayLegCount = () => useSlipStore((s) => s.parlay?.legs.length ?? 0);
