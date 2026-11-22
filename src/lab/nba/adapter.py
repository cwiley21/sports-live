"""NBA game adapter for the spec-driven engine (plan 15.1-16).

Same shape as the NFL adapter: labels from the final score (margin home minus away, total home plus away),
features from `build_nba_features`, and market baselines kept in separate benchmark columns. The market price
for a game is the latest stored odds snapshot taken at or before tip-off (moneyline for home_win, spread for the
margin, total for total points); a game without such a snapshot has null market columns. NBA odds history only
exists from when it was collected, so a baseline covers the priced subset and the engine reports `n_common`.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select, text

from src.lab.adapters import (LIVE_ROW_COLUMNS, AdapterData, LiveBatch, empty_batch, latest_market_line,
                              register_adapter)
from src.lab.baselines.market import no_vig_home
from src.lab.nba import REG_SEASON_TYPE, SPORT
from src.lab.nba.backtest import _LABEL_COLUMNS, _LABEL_SQL, _ODDS_CHUNK, _effective_first_test
from src.lab.nba.features import _ELO_KEYS as ELO_KEYS
from src.lab.nba.features import build_nba_features
from src.lab.pregame.nfl_adapter import labels_for
from src.lab.spec import FIRST_TRAIN
from src.models import GameOddsHistory

DEFAULT_MIN_TRAIN_ROWS = 300
_LIVE_GAMES_SQL = text(
    "SELECT espn_id, game_date FROM games "
    "WHERE sport = :sport AND season_type = :season_type AND espn_id IS NOT NULL AND game_date IS NOT NULL "
    "AND game_date > :lo AND game_date <= :hi")


def _read_market(db, games: pd.DataFrame, target: str) -> np.ndarray:
    """Market value per game from the latest valid snapshot with fetched_at <= tip-off, else NaN.

    home_win: no-vig home probability; home_margin: minus the home spread; total_points: the total.
    """
    ids = games["game_id"].tolist()
    tip_naive = {gid: pd.Timestamp(t).tz_convert("UTC").tz_localize(None) for gid, t in
                 zip(ids, games["kickoff_utc"])}
    best: dict[str, tuple] = {}
    for start in range(0, len(ids), _ODDS_CHUNK):
        chunk = ids[start:start + _ODDS_CHUNK]
        rows = db.execute(select(GameOddsHistory.game_id, GameOddsHistory.fetched_at,
                                 GameOddsHistory.home_ml_odds, GameOddsHistory.away_ml_odds,
                                 GameOddsHistory.spread, GameOddsHistory.total)
                          .where(GameOddsHistory.sport == SPORT, GameOddsHistory.game_id.in_(chunk))).all()
        for gid, fetched, home_ml, away_ml, spread, total in rows:
            if fetched is None or pd.Timestamp(fetched) > tip_naive[gid]:
                continue  # a snapshot after tip-off is not a pregame price
            if target == "home_win":
                value = no_vig_home(home_ml, away_ml)
            elif target == "home_margin":
                value = None if spread is None else -float(spread)
            else:
                value = None if total is None else float(total)
            if value is None or not np.isfinite(value):
                continue
            if gid not in best or fetched > best[gid][0]:
                best[gid] = (fetched, float(value))
    return np.array([best[g][1] if g in best else np.nan for g in ids], dtype=float)


class NbaGameAdapter:
    sport = "nba"
    entity = "game"
    min_train_rows = DEFAULT_MIN_TRAIN_ROWS

    def load(self, db, spec, first_test: int, *, min_train_rows=None) -> AdapterData:
        min_rows = self.min_train_rows if min_train_rows is None else int(min_train_rows)
        rows = db.execute(_LABEL_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                       "first": FIRST_TRAIN["nba"]}).fetchall()
        db.commit()  # X-1: end the read transaction before any pandas work
        games = pd.DataFrame([tuple(r) for r in rows], columns=_LABEL_COLUMNS)
        n_ties = 0
        if not games.empty:
            if spec.target == "home_win":
                tie = games["home_score"] == games["away_score"]
                n_ties = int(tie.sum())
                games = games[~tie]
            if spec.last_season is not None:
                games = games[games["season"] <= int(spec.last_season)]
        if games.empty:
            return AdapterData(rows=pd.DataFrame(), features=pd.DataFrame(), coverage={"n_ties_excluded": n_ties})
        games = games.copy()
        games["game_id"] = games["game_id"].astype(str)
        games["kickoff_utc"] = pd.to_datetime(games["tip"], utc=True)
        games = games.sort_values(["kickoff_utc", "game_id"], kind="stable").reset_index(drop=True)
        counts = games["season"].value_counts().to_dict()
        effective = _effective_first_test(spec.to_model_def(), int(first_test), counts, min_rows)

        keys = list(dict.fromkeys(("nba_elo_diff",) + tuple(spec.features)))
        feats, _ = build_nba_features(db, game_ids=games["game_id"].tolist(), feature_keys=keys)  # commits
        feats = feats.reindex(games["game_id"])
        features = feats[list(spec.features)].reset_index(drop=True).astype(float)  # never the market
        market = _read_market(db, games, spec.target)
        db.commit()
        nan = np.full(len(games), np.nan)
        p_elo = nan
        if spec.target == "home_win":
            elo = feats["nba_elo_diff"].to_numpy(dtype=float)
            p_elo = 1.0 / (1.0 + 10.0 ** (-elo / 400.0))  # nba_elo_diff already includes home court
        out = pd.DataFrame({
            "game_id": games["game_id"], "entity_id": "", "season": games["season"].astype(int),
            "block": feats["block"].to_numpy(dtype=int), "kickoff_utc": games["kickoff_utc"],
            "y": labels_for(spec.target, games["home_score"], games["away_score"]),
            "p_market": market if spec.target == "home_win" else nan, "p_elo": p_elo,
            "market_line": market if spec.target != "home_win" else nan})
        return AdapterData(rows=out, features=features,
                           coverage={"n_ties_excluded": n_ties, "effective_first_test": int(effective)})

    def live_rows(self, db, spec, now, lead_minutes, *, skip=frozenset(), ready_fn=None,
                  lookback=timedelta(hours=6)) -> LiveBatch:
        """Upcoming NBA regular-season games (ESPN ids) with the stored spread or total line at `now`."""
        cols = list(spec.features)
        lo, hi = now - lookback, now + timedelta(minutes=lead_minutes)
        games = db.execute(_LIVE_GAMES_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                             "lo": lo.replace(tzinfo=None), "hi": hi.replace(tzinfo=None)}).fetchall()
        games = [g for g in games if (str(g.espn_id), "") not in skip]
        if not games:
            db.rollback()
            return empty_batch(cols)
        lines = latest_market_line(db, SPORT, [g.espn_id for g in games], spec.target, now)
        recs = []
        for g in games:
            tip = (pd.Timestamp(g.game_date, tz="UTC") if pd.Timestamp(g.game_date).tzinfo is None
                   else pd.Timestamp(g.game_date).tz_convert("UTC"))
            line = lines.get(g.espn_id)
            fetched = None if line is None else line[2]
            ready = bool(tip > pd.Timestamp(now) and (ready_fn is None or ready_fn(tip.to_pydatetime(), fetched)))
            recs.append({"game_id": str(g.espn_id), "entity_id": "", "kickoff_utc": tip,
                         "line_value": np.nan if line is None else line[0],
                         "line_source": None if line is None else line[1],
                         "line_fetched_at": pd.NaT if fetched is None else pd.Timestamp(fetched),
                         "ready": ready})
        rows = (pd.DataFrame(recs, columns=list(LIVE_ROW_COLUMNS)).sort_values(["kickoff_utc", "game_id"])
                .reset_index(drop=True))
        features = pd.DataFrame(np.nan, index=rows.index, columns=cols)
        dropped = 0
        ready_ids = rows.loc[rows["ready"], "game_id"].tolist()
        if ready_ids:
            feats, _ = build_nba_features(db, game_ids=ready_ids, feature_keys=cols)
            db.rollback()
            for i in rows.index[rows["ready"]]:
                vals = feats.reindex([rows.at[i, "game_id"]])[cols].astype(float).iloc[0]
                # like the NFL rating rule: a spec that uses Elo is never scored with an imputed Elo (early in a
                # season the other features are NaN too, and the prediction would be a near-constant median)
                missing_elo = any(k in ELO_KEYS and not np.isfinite(vals[k]) for k in cols)
                if missing_elo or not np.isfinite(vals.to_numpy()).any():
                    rows.at[i, "ready"] = False
                    dropped += 1
                    continue
                features.loc[i, cols] = vals.to_numpy()
        db.rollback()
        return LiveBatch(rows=rows, features=features, dropped=dropped)


register_adapter(NbaGameAdapter())
