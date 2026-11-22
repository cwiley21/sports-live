"""Player-stat adapter for the spec-driven engine (plan 15.1-19, LAB-151-04, -11, -12).

One row per played player-game: the label is the player's stat line (points, rebounds, passing yards, ...) and
the features come from earlier games only (src/lab/players/features.py). Rows are the player-games the player
actually played; a player who did not play has no label and no row. The ESPN game id is the `game_id` for both
sports, and the player id is the ESPN player id string (`players.espn_id`). The Odds API names players by
display name, so prop lines are matched to a row by folded name at this boundary.

Benchmarks (columns outside the feature frame, named `bench_*` so the engine scores each as a baseline):
  bench_prior_mean_l10      the player's own last-10 mean (what a naive forecaster would say)
  bench_prop_line_closing   the closing prop line, where one was captured (never a feature)
Both are scored on the rows where they exist, with the common-row count reported by the engine.

A-16: line comparisons use the rows that have a captured line; `lines_share` says how many that is.
A-17: the first test season is max(requested, first season that has rows with enough history, plus one),
because features need prior games, not a prior season.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, text

from src.lab.adapters import (LIVE_ROW_COLUMNS, AdapterData, LiveBatch, empty_batch, register_adapter)
from src.lab.availability import FEATURE_LEAD
from src.lab.backtest import BacktestError
from src.lab.players.catalog import PROP_STAT_TYPES
from src.lab.players.features import (FRAME_COLUMNS, MIN_PRIOR, attach_prop_lines, build_player_features,
                                      count_player_games, fold_name, load_played_games)
from src.lab.prop_lines import line_asof
from src.lab.spec import FIRST_TRAIN, MAX_SEASON

DEFAULT_MIN_TRAIN_ROWS = 300
MAX_ROWS = 400_000
# Training history for a player spec: at most this many seasons before the first test season (never before
# FIRST_TRAIN). Without a bound the row count grows by a season of player-games every year until every NBA
# player spec hits MAX_ROWS; with it, a later first_test_season (or a last_season) keeps a run under the cap.
TRAIN_SEASONS_BEFORE_TEST = 4
# Live features need the current season (season-to-date mean) and the one before (an L10 window, and the
# opponent's last 10, can reach back across the season boundary).
LIVE_HISTORY_SEASONS = 2
MSG_TOO_MANY = "too many player rows for one run"
PROP_FEATURE = "pl_prop_line"
_LIVE_GAMES_SQL = text(
    "SELECT espn_id, season, game_date, home_team_id, away_team_id FROM games "
    "WHERE sport = :sport AND season_type = 2 AND espn_id IS NOT NULL AND game_date IS NOT NULL "
    "AND game_date > :lo AND game_date <= :hi")
_PROP_NAMES_SQL = text(
    "SELECT DISTINCT game_id, player_id FROM player_prop_history "
    "WHERE sport = :sport AND stat_type = :stat_type AND game_id IN :ids ORDER BY game_id, player_id"
).bindparams(bindparam("ids", expanding=True))
_PLAYERS_SQL = text("SELECT espn_id, name FROM players WHERE sport = :sport ORDER BY espn_id")


class PlayerStatAdapter:
    entity = "player"
    min_train_rows = DEFAULT_MIN_TRAIN_ROWS

    def __init__(self, sport: str):
        self.sport = sport

    def load(self, db, spec, first_test: int, *, min_train_rows=None) -> AdapterData:
        first = max(FIRST_TRAIN[self.sport], int(first_test) - TRAIN_SEASONS_BEFORE_TEST)
        last = int(spec.last_season) if spec.last_season is not None else MAX_SEASON
        if count_player_games(db, self.sport, spec.stat, first, last) > MAX_ROWS:
            raise BacktestError(MSG_TOO_MANY)
        frame = load_played_games(db, self.sport, spec.stat, first, last)
        if frame.empty:
            return AdapterData(rows=pd.DataFrame(), features=pd.DataFrame(), coverage={})

        wanted = [k for k in spec.features if k != PROP_FEATURE]
        keys = list(dict.fromkeys(wanted + ["pl_stat_l10"]))
        feats, _prov = build_player_features(frame, keys)
        keep = (feats["n_prior"] >= MIN_PRIOR).to_numpy()
        if not keep.any():
            return AdapterData(rows=pd.DataFrame(), features=pd.DataFrame(), coverage={})
        base = frame[keep].reset_index(drop=True)
        feats = feats[keep].reset_index(drop=True)
        if len(base) > MAX_ROWS:
            raise BacktestError(MSG_TOO_MANY)

        lines = attach_prop_lines(db, base, self.sport, spec.stat)  # ends its own transactions
        feature_cols = {k: feats[k].to_numpy(dtype=float) for k in wanted}
        if PROP_FEATURE in spec.features:
            feature_cols[PROP_FEATURE] = lines["prop_line_asof"].to_numpy(dtype=float)
        features = pd.DataFrame({k: feature_cols[k] for k in spec.features})  # exactly the spec's features

        closing = lines["prop_line_closing"].to_numpy(dtype=float)
        rows = pd.DataFrame({
            "game_id": base["game_id"], "entity_id": base["player_key"], "season": base["season"].astype(int),
            "block": base["block"].astype(int), "kickoff_utc": base["kickoff_utc"], "y": base["stat"],
            "market_line": closing,
            "bench_prior_mean_l10": feats["pl_stat_l10"].to_numpy(dtype=float),
            "bench_prop_line_closing": closing})
        effective = max(int(first_test), int(rows["season"].min()) + 1)
        n_closing = int(np.isfinite(closing).sum())
        coverage = {"effective_first_test": effective,
                    "player": {"n_rows": int(len(rows)), "n_with_closing_line": n_closing,
                               "lines_share": n_closing / len(rows) if len(rows) else 0.0,
                               "n_with_prop_line_asof": int(np.isfinite(lines["prop_line_asof"]).sum()),
                               "n_name_collisions": int(lines.attrs.get("n_name_collisions", 0))}}
        return AdapterData(rows=rows, features=features, coverage=coverage)

    def live_rows(self, db, spec, now, lead_minutes, *, skip=frozenset(), ready_fn=None,
                  lookback=timedelta(hours=6)) -> LiveBatch:
        """One row per (upcoming game, player) that has a stored non-closing prop line for the spec's stat.

        The line is mandatory: a player without one is not predicted at all (the market's expected-to-play
        list). Names are matched by folded display name (the Odds API names players, ESPN ids them). The line
        comes from `line_asof` strictly before as_of = kickoff - 60 minutes, so the closing capture is never the
        comparison line. Features are built from the played history plus one synthetic unplayed row per
        candidate (stat unknown), so every feature only sees games before as_of.
        """
        cols = list(spec.features)
        stat_type = PROP_STAT_TYPES[(self.sport, spec.stat)]
        lo, hi = now - lookback, now + timedelta(minutes=lead_minutes)
        games = db.execute(_LIVE_GAMES_SQL, {"sport": self.sport, "lo": lo.replace(tzinfo=None),
                                             "hi": hi.replace(tzinfo=None)}).fetchall()
        if not games:
            db.rollback()
            return empty_batch(cols)
        by_id = {str(g.espn_id): g for g in games}
        pairs = db.execute(_PROP_NAMES_SQL, {"sport": self.sport, "stat_type": stat_type,
                                             "ids": sorted(by_id)}).fetchall()
        keys_by_name: dict = {}
        for r in db.execute(_PLAYERS_SQL, {"sport": self.sport}).fetchall():
            keys_by_name.setdefault(fold_name(r.name), []).append(str(r.espn_id))
        cands = []   # (game, candidate keys, kickoff, line dict)
        seen = set()  # (game, folded name): two stored spellings of one player give one candidate, not two
        for gid, pname in sorted((str(a), str(b)) for a, b in pairs):
            g = by_id[gid]
            tip = (pd.Timestamp(g.game_date, tz="UTC") if pd.Timestamp(g.game_date).tzinfo is None
                   else pd.Timestamp(g.game_date).tz_convert("UTC"))
            folded = fold_name(pname)
            keys = keys_by_name.get(folded, [])
            if not keys or (gid, folded) in seen or any((gid, k) in skip for k in keys):
                continue
            line = line_asof(db, self.sport, gid, pname, stat_type, (tip - FEATURE_LEAD).to_pydatetime())
            if line is None:
                continue   # no captured line before as_of: the player is not predicted
            seen.add((gid, folded))
            cands.append((g, keys, tip, line))
        db.rollback()
        recs, plan = [], []
        for g, keys, tip, line in cands:
            fetched = line["fetched_at"]
            ready = bool(tip > pd.Timestamp(now) and (ready_fn is None or ready_fn(tip.to_pydatetime(), fetched)))
            recs.append({"game_id": str(g.espn_id), "entity_id": keys[0], "kickoff_utc": tip,
                         "line_value": float(line["line"]),
                         "line_source": str(line.get("label") or "prop"),
                         "line_fetched_at": pd.Timestamp(fetched), "ready": ready})
            plan.append((g, keys))
        if not recs:
            return empty_batch(cols)
        rows = pd.DataFrame(recs, columns=list(LIVE_ROW_COLUMNS))
        features = pd.DataFrame(np.nan, index=rows.index, columns=cols)
        dropped = 0
        if rows["ready"].any():
            ready_seasons = [int(plan[i][0].season) for i in rows.index[rows["ready"]]]
            first = max(FIRST_TRAIN[self.sport], min(ready_seasons) - (LIVE_HISTORY_SEASONS - 1))
            frame = load_played_games(db, self.sport, spec.stat, first, max(ready_seasons))
            db.rollback()
            wanted = [k for k in cols if k != PROP_FEATURE]
            synth, owner = [], {}
            latest_team = {} if frame.empty else (frame.groupby("player_key", sort=False).tail(1)
                                                  .set_index("player_key")["team_id"].to_dict())
            for i in rows.index[rows["ready"]]:
                g, keys = plan[i]
                in_game = [k for k in keys if latest_team.get(k) in (g.home_team_id, g.away_team_id)]
                # none in this game, or two players in it share the folded name: the line cannot be attributed
                key = in_game[0] if len(in_game) == 1 else None
                if key is None or (str(g.espn_id), key) in owner:
                    rows.at[i, "ready"] = False
                    dropped += 1
                    continue
                is_home = latest_team[key] == g.home_team_id
                rows.at[i, "entity_id"] = key
                synth.append({"player_key": key, "player_name": "", "game_id": str(g.espn_id),
                              "season": int(g.season), "block": 0, "kickoff_utc": rows.at[i, "kickoff_utc"],
                              "team_id": latest_team[key], "opp_team_id": g.away_team_id if is_home else g.home_team_id,
                              "home": bool(is_home), "stat": np.nan, "usage": np.nan})
                owner[(str(g.espn_id), key)] = i
            if synth:
                both = pd.concat([frame, pd.DataFrame(synth, columns=FRAME_COLUMNS)], ignore_index=True)
                feats, _ = build_player_features(both, wanted + ["pl_stat_l10"] if wanted else ["pl_stat_l10"])
                tail = both.index[len(frame):]
                for pos in tail:
                    i = owner[(str(both.at[pos, "game_id"]), str(both.at[pos, "player_key"]))]
                    if int(feats.at[pos, "n_prior"]) < MIN_PRIOR:
                        rows.at[i, "ready"] = False
                        dropped += 1
                        continue
                    for k in wanted:
                        features.at[i, k] = feats.at[pos, k]
                    if PROP_FEATURE in cols:
                        features.at[i, PROP_FEATURE] = rows.at[i, "line_value"]
        return LiveBatch(rows=rows, features=features, dropped=dropped)


register_adapter(PlayerStatAdapter("nba"))
register_adapter(PlayerStatAdapter("nfl"))
