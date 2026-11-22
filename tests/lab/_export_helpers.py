"""Seed rows for the export dataset tests (plan 15.1-22)."""
from datetime import datetime, timezone

from src.models import (AnalyticsValue, BacktestPrediction, GameOddsHistory, LabPropWindow, LabRun,
                        LabRunPrediction, LivePrediction, LivePredictionGrade, ModelVersion, PlayerPropHistory,
                        PregameFeatureValue)

T0 = datetime(2024, 9, 8, 16, 0, 0)
T0_UTC = T0.replace(tzinfo=timezone.utc)


def seed_run(db, created_by, *, visibility="private", model_key="m1", spec_hash="h" * 64, status="done"):
    run = LabRun(kind="backtest", model_key=model_key, spec_json={}, spec_hash=spec_hash, status=status,
                 created_by=created_by, visibility=visibility)
    db.add(run)
    db.commit()
    return run


def seed_run_prediction(db, run, game_id="2024_01_BBB_AAA"):
    db.add(LabRunPrediction(run_id=run.id, game_id=game_id, entity_id="", season=2024, block=1,
                            kickoff_utc=T0_UTC, y=1.0, y_hat=3.5, p=0.61))
    db.commit()


def seed_backtest_prediction(db, run, game_id="2024_01_BBB_AAA"):
    db.add(BacktestPrediction(run_id=run.id, game_id=game_id, season=2024, week=1, kickoff_utc=T0_UTC, p_home=0.6,
                              pred_margin=2.0, y_home_win=1, y_home_margin=4.0, p_market=0.55))
    db.commit()


def seed_live(db, run=None):
    mv = ModelVersion(model_key="m1", variant="performance", sport="nfl", target="home_win", version=1,
                      spec_hash="s" * 64, backtest_run_id=run.id if run else None, created_by="cli")
    db.add(mv)
    db.flush()
    lp = LivePrediction(model_version_id=mv.id, game_id="2024_01_BBB_AAA", p_home=0.7, pred_margin=3.0,
                        market_prob=0.6, market_source="odds", market_fetched_at=T0_UTC)
    db.add(lp)
    db.flush()
    db.add(LivePredictionGrade(prediction_id=lp.id, home_won=1, brier=0.09, brier_market=0.16, logloss=0.36))
    db.commit()
    return mv


def seed_metrics(db):
    db.add(AnalyticsValue(metric_key="epa_per_play", calc_version=1, source_key="derived", sport="nfl",
                          entity_type="team", entity_key="AAA", scope="season", period_key="2024", version=1,
                          value_num=0.12, value_text="=HYPERLINK(1)", value_json='{"hidden": 1}', sample_size=500,
                          content_hash="c" * 64, source_as_of=T0, fetched_at=T0, available_at=T0,
                          source_ref="private-ref"))
    db.commit()


LICENSED_MARKER = "LICENSED-DO-NOT-EXPORT"


def seed_licensed_metrics(db):
    """FTN-derived and Sportradar trial rows in analytics_values (SRV-CR-01): none may ever be exported."""
    def row(metric_key, source_key, source_ref, entity_key):
        return AnalyticsValue(metric_key=metric_key, calc_version=1, source_key=source_key, sport="nfl",
                              entity_type="team", entity_key=entity_key, scope="season", period_key="2024",
                              version=1, value_num=0.5, value_text=LICENSED_MARKER, sample_size=10,
                              content_hash=entity_key.ljust(64, "x")[:64], source_as_of=T0, fetched_at=T0,
                              available_at=T0, source_ref=source_ref)
    db.add(row("team_off_play_action_rate", "nflverse", "nflverse:ftn:2024", "ftn-catalog"))
    db.add(row("some_future_ftn_metric", "nflverse", "nflverse:ftn:2024", "ftn-ref-only"))
    db.add(row("team_off_rpo_rate", "nflverse", None, "ftn-key-no-ref"))
    db.add(row("team_net_rating", "sportradar", "sr:trial", "sportradar-row"))
    db.commit()


def seed_odds_and_props(db):
    db.add(GameOddsHistory(game_id="2024_01_BBB_AAA", sport="nfl", home_ml_odds=-150, away_ml_odds=130, spread=-3.0,
                           total=44.5, source="x", content_hash="a" * 40, fetched_at=T0))
    db.add(PlayerPropHistory(game_id="2024_01_BBB_AAA", sport="nfl", player_id="p1", player_name="Pat", team="AAA",
                             stat_type="pass_yds", line=250.5, price=-110, source="x", content_hash="b" * 40,
                             fetched_at=T0))
    db.add(PlayerPropHistory(game_id="2024_01_BBB_AAA", sport="nfl", player_id="p1", player_name="Pat", team="AAA",
                             stat_type="pass_yds", line=251.5, price=-110, source="x", content_hash="d" * 40,
                             fetched_at=datetime(2024, 9, 8, 17, 0, 0)))
    db.add(LabPropWindow(sport="nfl", game_id="2024_01_BBB_AAA", label="open", captured_at=T0_UTC, n_props=1))
    db.commit()


def seed_features(db):
    db.add(PregameFeatureValue(game_id="2024_01_BBB_AAA", side="home", feature_key="elo", value=1510.0,
                               as_of=T0_UTC))
    db.commit()
