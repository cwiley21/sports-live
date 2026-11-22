"""NFL game adapter for the spec-driven engine (plan 15.1-16).

Labels use the final score with the canonical signs: margin is home minus away, total is home plus away, and a
home win is home > away. A tied game has no home win, so it is left out of home_win labels (and counted); for
the continuous targets a tie is a real margin of zero and stays in.

The closing line (moneyline, spread or total) becomes a benchmark column only. Features come from
`build_pregame_features` and never include it; the opening-line feature is the only market input, and only when
the spec is blended.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import numpy as np
import pandas as pd
from sqlalchemy import text

from src.lab.adapters import (AdapterData, LiveBatch, empty_batch, latest_market_line, register_adapter,
                              LIVE_ROW_COLUMNS)
from src.lab.baselines.market import market_margin_from_row, market_prob_from_row
from src.lab.pregame import nfl as nfl_features
from src.lab.pregame.build import LEAD_MINUTES, build_pregame_features
from src.lab.spec import FIRST_TRAIN

_LABEL_SQL = text(
    "SELECT game_id, season, week, kickoff_utc, home_team, away_team, home_score, away_score, "
    "home_moneyline, away_moneyline, home_spread, total_line FROM nflverse_games "
    "WHERE season_type = 'REG' AND home_score IS NOT NULL AND away_score IS NOT NULL "
    "AND kickoff_utc IS NOT NULL AND week IS NOT NULL AND season >= :first"
)
_LIVE_GAMES_SQL = text(
    "SELECT game_id, kickoff_utc, espn FROM nflverse_games "
    "WHERE kickoff_utc IS NOT NULL AND kickoff_utc > :lo AND kickoff_utc <= :hi "
    "AND season_type IN ('REG', 'POST')")
_COLUMNS = ["game_id", "season", "week", "kickoff_utc", "home_team", "away_team", "home_score", "away_score",
            "home_moneyline", "away_moneyline", "home_spread", "total_line"]


def labels_for(target: str, home_score, away_score) -> np.ndarray:
    """y per game from the final score (canonical signs)."""
    h = np.asarray(home_score, dtype=float)
    a = np.asarray(away_score, dtype=float)
    if target == "home_win":
        return (h > a).astype(float)
    if target == "home_margin":
        return h - a
    if target == "total_points":
        return h + a
    raise ValueError("unsupported target")


class NflGameAdapter:
    sport = "nfl"
    entity = "game"
    min_train_rows = 100
    rating_min_plays = 5000

    def load(self, db, spec, first_test: int, *, min_train_rows=None) -> AdapterData:
        first_label = min(FIRST_TRAIN["nfl"], int(first_test))
        rows = db.execute(_LABEL_SQL, {"first": first_label}).fetchall()
        db.commit()  # X-1: end the read transaction before any pandas work
        games = pd.DataFrame([tuple(r) for r in rows], columns=_COLUMNS)
        n_ties = 0
        if not games.empty:
            if spec.target == "home_win":
                tie = (games["home_score"].astype(float) == games["away_score"].astype(float))
                n_ties = int(tie.sum())
                games = games[~tie]
            if spec.last_season is not None:
                games = games[games["season"] <= int(spec.last_season)]
        if games.empty:
            return AdapterData(rows=pd.DataFrame(), features=pd.DataFrame(), coverage={"n_ties_excluded": n_ties})
        games = games.copy()
        games["kickoff_utc"] = pd.to_datetime(games["kickoff_utc"], utc=True)
        games = games.sort_values(["kickoff_utc", "game_id"], kind="stable").reset_index(drop=True)

        keys = list(dict.fromkeys(("elo_diff",) + tuple(spec.features)))
        feats, _ = build_pregame_features(
            db, game_ids=games["game_id"].tolist(), feature_keys=keys, fit_missing=True,
            include_market=spec.variant == "blended", rating_min_plays=self.rating_min_plays)
        feats = feats.reindex(games["game_id"])
        features = feats[list(spec.features)].reset_index(drop=True).astype(float)
        elo_diff = feats["elo_diff"].to_numpy(dtype=float)
        p_elo = 1.0 / (1.0 + 10.0 ** (-elo_diff / 400.0))  # elo_diff already includes home field

        records = list(games.itertuples(index=False))
        if spec.target == "home_win":
            line = np.full(len(games), np.nan)
            p_market = np.array([np.nan if (p := market_prob_from_row(r)) is None else p for r in records])
        elif spec.target == "home_margin":
            p_market = np.full(len(games), np.nan)
            p_elo = np.full(len(games), np.nan)
            line = np.array([np.nan if (m := market_margin_from_row(r)) is None else m for r in records])
        else:
            p_market = np.full(len(games), np.nan)
            p_elo = np.full(len(games), np.nan)
            line = pd.to_numeric(games["total_line"], errors="coerce").to_numpy(dtype=float)
        out = pd.DataFrame({
            "game_id": games["game_id"].astype(str), "entity_id": "",
            "season": games["season"].astype(int), "block": games["week"].astype(int),
            "kickoff_utc": games["kickoff_utc"],
            "y": labels_for(spec.target, games["home_score"], games["away_score"]),
            "p_market": p_market, "p_elo": p_elo, "market_line": line})
        return AdapterData(rows=out, features=features, coverage={"n_ties_excluded": n_ties})

    def live_rows(self, db, spec, now, lead_minutes, *, skip=frozenset(), ready_fn=None,
                  lookback=timedelta(hours=6)) -> LiveBatch:
        """Upcoming NFL games (nflverse ids) for a margin or total version, with the market line at `now`.

        The line is the newer of the current and history game_odds rows fetched at or before `now`. Features are
        built at as_of = kickoff - 60 minutes with fit_missing=False, only for ready games.
        """
        cols = list(spec.features)
        games = db.execute(_LIVE_GAMES_SQL, {"lo": now - lookback,
                                             "hi": now + timedelta(minutes=lead_minutes)}).fetchall()
        games = [g for g in games if (str(g.game_id), "") not in skip]
        if not games:
            db.rollback()
            return empty_batch(cols)
        lines = latest_market_line(db, "nfl", [g.espn for g in games], spec.target, now)
        recs = []
        for g in games:
            kickoff = (pd.Timestamp(g.kickoff_utc).tz_convert("UTC") if pd.Timestamp(g.kickoff_utc).tzinfo
                       else pd.Timestamp(g.kickoff_utc, tz="UTC"))
            line = lines.get(g.espn) if g.espn else None
            fetched = None if line is None else line[2]
            ready = bool(kickoff > pd.Timestamp(now)
                         and (ready_fn is None or ready_fn(kickoff.to_pydatetime(), fetched)))
            recs.append({"game_id": str(g.game_id), "entity_id": "", "kickoff_utc": kickoff,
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
            feats, _ = build_pregame_features(db, game_ids=ready_ids, feature_keys=cols,
                                              include_market=spec.variant == "blended", fit_missing=False,
                                              lead_minutes=LEAD_MINUTES)
            db.rollback()
            for i in rows.index[rows["ready"]]:
                vals = feats.reindex([rows.at[i, "game_id"]])[cols].astype(float).iloc[0]
                missing_rating = any(k in nfl_features.RATING_KEYS and not np.isfinite(vals[k]) for k in cols)
                if missing_rating or not np.isfinite(vals.to_numpy()).any():
                    rows.at[i, "ready"] = False
                    dropped += 1
                    continue
                features.loc[i, cols] = vals.to_numpy()
        db.rollback()
        return LiveBatch(rows=rows, features=features, dropped=dropped)


register_adapter(NflGameAdapter())
