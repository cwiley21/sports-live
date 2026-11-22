import { useQuery, useMutation, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { apiClient } from '../api/client';
import { useIsAuthed } from '../auth/session';
import { apiPath, type SportId } from '../config/sports';
import { apiErrorMessage } from '../utils/apiError';
import { useSlipStore, type SingleItem, type Parlay, type PlayType } from '../store/slipStore';
import type { MovedLeg } from '../utils/parlay';
import { liveReasonCopy } from '../utils/liveOdds';

export type SgpLegStatus = 'pending' | 'hit' | 'miss' | 'void';

export interface SgpLeg {
  id: number;
  player_name: string | null;
  player_espn_id: string | null;
  stat_type: string | null;
  line: number | null;
  pick: 'more' | 'less';
  leg_status: SgpLegStatus;
  actual_value: number | null;
  void_reason: string | null;
  live_value: number | null;
}

export interface SgpResult {
  status: 'win' | 'loss' | 'refund';
  hits: number;
  effective_legs: number;
  total_legs: number;
  total_multiplier: number;
  returned: number;
  profit: number;
  void_reason: string | null;
  note: string | null;
}

export interface SgpTier {
  hits: number;
  total: number;
  profit: number;
}

export type ParlayLegStatus = 'pending' | 'won' | 'lost' | 'push' | 'void';
export type ParlayStatus = 'open' | 'won' | 'lost' | 'refund' | 'void';

export interface ParlayLeg {
  placed_live?: boolean;
  odds_source?: string | null;
  odds_provider?: string | null;
  odds_as_of?: string | null;
  id: number;
  sport: SportId;
  game_id: string;
  game_name: string;
  market: 'moneyline' | 'spread' | 'over_under';
  pick: string;
  line: number | null;
  display_line: number | null;
  odds_at_pick: number;
  leg_status: ParlayLegStatus;
  void_reason: string | null;
  game_start_time: string | null;
  game_state: string | null;
  home_abbr: string | null;
  away_abbr: string | null;
  home_score: number | null;
  away_score: number | null;
  status_detail: string | null;
  cover_hint: string | null;
}

export interface Prediction {
  placed_live?: boolean;
  odds_source?: string | null;
  odds_provider?: string | null;
  odds_as_of?: string | null;
  id: number;
  game_id: string;
  game_name: string;
  prediction_type: string;
  pick: string;
  confidence: number;
  play_type?: string | null;
  wager_amount?: number | null;
  payout_multiplier?: number | null;
  game_start_time?: string;
  is_locked: boolean;
  is_correct?: boolean | null;
  points_awarded: number;
  created_at: string;
  sport?: SportId | 'mixed';
  sgp_legs?: SgpLeg[] | null;
  sgp_result?: SgpResult | null;
  sgp_tiers?: SgpTier[] | null;
  parlay_legs?: ParlayLeg[] | null;
  parlay_status?: ParlayStatus | null;
  parlay_busted?: boolean | null;
  parlay_decimal?: number | null;
  parlay_american?: number | null;
}

export interface UserPredictionsResponse {
  predictions: Prediction[];
  total_points: number;
  accuracy: number;
}

// /my-predictions returns picks across all sports (newest first); filter by `sport` client-side.
export const useMyPredictions = () => {
  const isAuthed = useIsAuthed();
  return useQuery<UserPredictionsResponse>({
    queryKey: ['predictions', 'mine'],
    queryFn: async () => {
      const response = await apiClient.get('/my-predictions');
      return response.data;
    },
    enabled: isAuthed,
  });
};

export const useGamePredictions = (sport: SportId | null, gameId: string) => {
  return useQuery({
    queryKey: [sport, 'games', gameId, 'predictions'],
    queryFn: async () => {
      const response = await apiClient.get(apiPath(sport as SportId, `/games/${gameId}/predictions`));
      return response.data;
    },
    enabled: !!sport && !!gameId,
  });
};

export interface PlacePredictionBody {
  placement?: 'pregame' | 'live';
  prediction_type: string;
  pick: string;
  confidence: number;
  wager_amount?: number;
  play_type?: string | null;
  /** Line (for the picked side) and price the user was shown; the server answers 409 odds_moved if they differ. */
  shown_line?: number | null;
  shown_odds?: number | null;
}

export interface PlaceSgpBody {
  play_type: string;
  wager_amount: number;
  picks: Array<{ player_prop_id: number; pick: 'more' | 'less' }>;
}

export async function placePrediction(sport: SportId, gameId: string, body: PlacePredictionBody) {
  const response = await apiClient.post(apiPath(sport, `/games/${gameId}/predict`), body);
  return response.data;
}

export async function placeSgp(sport: SportId, gameId: string, body: PlaceSgpBody) {
  const response = await apiClient.post(apiPath(sport, `/games/${gameId}/sgp`), body);
  return response.data;
}

/** The 409 odds_moved list from a response error, or null for any other failure. */
function movedFromError(err: any): { moved: MovedLeg[]; message?: string } | null {
  const error = err?.response?.data?.error;
  if (err?.response?.status === 409 && Array.isArray(error?.moved)) {
    return { moved: error.moved as MovedLeg[], message: typeof error.message === 'string' ? error.message : undefined };
  }
  return null;
}

/** 409 odds_moved: the server lists every leg whose price/line changed. */
export class ParlayMovedError extends Error {
  moved: MovedLeg[];
  constructor(moved: MovedLeg[], message = 'Odds changed. Review the new prices.') {
    super(message);
    this.name = 'ParlayMovedError';
    this.moved = moved;
  }
}

export async function placeGameParlay(wager: number, items: SingleItem[]): Promise<Prediction> {
  try {
    const response = await apiClient.post('/parlays', {
      wager_amount: wager,
      legs: items.map((i) => ({
        sport: i.sport,
        game_id: i.gameId,
        market: i.market,
        pick: i.pick,
        line: i.line,
        odds: i.oddsAtPick,
        placement: i.placement,
      })),
    });
    return response.data;
  } catch (err: any) {
    const m = movedFromError(err);
    if (m) throw new ParlayMovedError(m.moved, m.message);
    throw err;
  }
}

export type SubmitGameParlayResult =
  | { ok: true; payoutMultiplier: number | null; stake: number }
  | { ok: false; error: string; moved?: MovedLeg[]; ambiguous?: boolean; code?: string };

/** Place the game parlay; on success the staged singles leave the slip. Not a hook. */
export async function submitGameParlay(
  queryClient: QueryClient,
  items: SingleItem[],
  wager: number,
): Promise<SubmitGameParlayResult> {
  try {
    const data = await placeGameParlay(wager, items);
    const { removeSingle, setLineStake } = useSlipStore.getState();
    for (const it of items) removeSingle(it.id);
    setLineStake(null);
    queryClient.invalidateQueries({ queryKey: ['predictions', 'mine'] });
    queryClient.invalidateQueries({ queryKey: ['bankroll'] });
    return { ok: true, payoutMultiplier: data?.payout_multiplier ?? null, stake: wager };
  } catch (err: any) {
    if (err instanceof ParlayMovedError) {
      return { ok: false, error: err.message, moved: err.moved };
    }
    const ambiguous = !err?.response;
    const live = liveErrorOf(err);
    if (live.code && live.code !== 'odds_moved') {
      return {
        ok: false,
        code: live.code,
        error:
          live.code === 'live_unavailable'
            ? 'Live odds unavailable: remove it to continue'
            : liveReasonCopy(live.code),
      };
    }
    const raw = err?.response?.data?.error;
    const objMsg = raw && typeof raw === 'object' && typeof raw.message === 'string' ? raw.message : null;
    return {
      ok: false,
      ambiguous,
      error: ambiguous ? AMBIGUOUS_NOTE : (objMsg ?? apiErrorMessage(err, 'Unable to place parlay')),
    };
  }
}

export const useCreatePrediction =(sport: SportId, gameId: string) => {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (prediction: PlacePredictionBody) => placePrediction(sport, gameId, prediction),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['predictions', 'mine'] });
      queryClient.invalidateQueries({ queryKey: ['my-picks', gameId] });
      queryClient.invalidateQueries({ queryKey: [sport, 'games', gameId, 'predictions'] });
      queryClient.invalidateQueries({ queryKey: ['bankroll'] });
    },
  });
};

export const useCreateSgpPrediction = (sport: SportId, gameId: string) => {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: PlaceSgpBody) => placeSgp(sport, gameId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['predictions', 'mine'] });
      queryClient.invalidateQueries({ queryKey: ['my-picks', gameId] });
      queryClient.invalidateQueries({ queryKey: ['bankroll'] });
    },
  });
};

export interface PayoutTables {
  power: Record<string, number>;
  flex: Record<string, Record<string, number>>;
}

// One payout table lives on the server; fetched once.
export const usePayoutTables = () => {
  return useQuery<PayoutTables>({
    queryKey: ['sgp', 'payout-tables'],
    queryFn: async () => {
      const response = await apiClient.get('/sgp/payout-tables');
      return response.data;
    },
    staleTime: Infinity,
  });
};

// Tier slip preview (best to worst) before a pick exists.
export const tierPreviewFor = (
  tables: PayoutTables | undefined,
  playType: string,
  nLegs: number,
  wager: number,
): SgpTier[] => {
  if (!tables) return [];
  const tiers: SgpTier[] = [];
  if (playType === 'power') {
    const mult = tables.power[String(nLegs)];
    if (mult !== undefined) {
      const total = Math.round(wager * mult);
      tiers.push({ hits: nLegs, total, profit: total - wager });
    }
  } else {
    const row = tables.flex[String(nLegs)];
    if (row) {
      for (const [hits, mult] of Object.entries(row)) {
        const total = Math.round(wager * mult);
        tiers.push({ hits: Number(hits), total, profit: total - wager });
      }
    }
  }
  return tiers.sort((a, b) => b.hits - a.hits);
};

export interface SlipItemResult {
  code?: string;
  /** single id, or 'parlay' */
  id: string;
  ok: boolean;
  error?: string;
  /** 409 odds_moved: the single was NOT placed; these are the new prices to accept */
  moved?: MovedLeg[];
  /** server-confirmed profit multiplier (stake not included) */
  payoutMultiplier?: number | null;
  stake?: number;
  ambiguous?: boolean;
}

export const AMBIGUOUS_NOTE = 'Check My picks before retrying';

export function liveErrorOf(err: unknown): { code: string | null; message: string | null } {
  const error = (err as { response?: { data?: { error?: unknown } } })?.response?.data?.error;
  if (!error || typeof error !== 'object') return { code: null, message: null };
  const obj = error as { code?: unknown; message?: unknown };
  return { code: typeof obj.code === 'string' ? obj.code : null,
    message: typeof obj.message === 'string' ? obj.message : null };
}

/**
 * Submit singles one at a time, then the parlay. Each success leaves the slip immediately;
 * failures stay with their error text. Not a hook: reads the slip store directly.
 */
export async function placeSlip(
  queryClient: QueryClient,
  singles: SingleItem[],
  parlay: Parlay | null,
  parlayStake: number | null,
  playType: PlayType,
): Promise<SlipItemResult[]> {
  const { removeSingle, clearParlay } = useSlipStore.getState();
  const results: SlipItemResult[] = [];
  const touchedGames = new Set<string>();
  const sportOf = new Map<string, SportId>();

  for (const item of singles) {
    if (item.stake == null || item.stake <= 0) continue;
    try {
      const data = await placePrediction(item.sport, item.gameId, {
        prediction_type: item.market,
        pick: item.pick,
        confidence: 0.5,
        wager_amount: item.stake,
        shown_line: item.line,
        shown_odds: item.oddsAtPick,
        ...(item.placement === 'live' ? { placement: 'live' as const } : {}),
      });
      results.push({ id: item.id, ok: true, stake: item.stake, payoutMultiplier: data?.payout_multiplier ?? null });
      touchedGames.add(item.gameId);
      sportOf.set(item.gameId, item.sport);
      removeSingle(item.id);
    } catch (err: any) {
      const m = movedFromError(err);
      if (m) {
        results.push({ id: item.id, ok: false, moved: m.moved, error: m.message ?? 'Odds changed. Review the new prices.' });
        continue;
      }
      const liveError = item.placement === 'live' ? liveErrorOf(err) : null;
      if (liveError?.code) {
        results.push({ id: item.id, ok: false, code: liveError.code, error: liveReasonCopy(liveError.code) });
        if (['live_stale', 'live_unavailable', 'live_off'].includes(liveError.code)) {
          useSlipStore.getState().setRefused(item.id, liveError.code);
        }
        continue;
      }
      const ambiguous = !err?.response;
      results.push({
        id: item.id,
        ok: false,
        ambiguous,
        error: ambiguous ? AMBIGUOUS_NOTE : apiErrorMessage(err, 'Unable to place pick'),
      });
    }
  }

  if (parlay && parlay.legs.length > 0 && parlayStake != null && parlayStake > 0) {
    try {
      const data = await placeSgp(parlay.sport, parlay.gameId, {
        play_type: playType,
        wager_amount: parlayStake,
        picks: parlay.legs.map((l) => ({ player_prop_id: l.propId, pick: l.pick })),
      });
      results.push({ id: 'parlay', ok: true, stake: parlayStake, payoutMultiplier: data?.payout_multiplier ?? null });
      touchedGames.add(parlay.gameId);
      sportOf.set(parlay.gameId, parlay.sport);
      clearParlay();
    } catch (err: any) {
      const ambiguous = !err?.response;
      results.push({
        id: 'parlay',
        ok: false,
        ambiguous,
        error: ambiguous ? AMBIGUOUS_NOTE : apiErrorMessage(err, 'Unable to place parlay'),
      });
    }
  }

  queryClient.invalidateQueries({ queryKey: ['predictions', 'mine'] });
  queryClient.invalidateQueries({ queryKey: ['bankroll'] });
  for (const gid of touchedGames) {
    queryClient.invalidateQueries({ queryKey: ['my-picks', gid] });
    const sp = sportOf.get(gid);
    if (sp) queryClient.invalidateQueries({ queryKey: [sp, 'games', gid, 'predictions'] });
  }
  return results;
}
