"""Shared builders for the plan 03 snapshot tests (odds job and player-status job)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy.orm import sessionmaker

from src.models import Game, NflverseGame, Player, PlayerStatus

# seed_league's one unplayed pair: 2024 week 3. Home alternates with (season + week) parity, so
# AAA @ DDD (ESPN id 42024031, home DDD) and BBB @ CCC (42024032, home CCC); kickoff 2024-09-22 17:00 UTC.
GAME_1 = "42024031"
GAME_2 = "42024032"
KICKOFF = datetime(2024, 9, 22, 17, 0, tzinfo=timezone.utc)

PAYLOAD = {
    "home_ml_odds": -150, "away_ml_odds": 130, "home_ml_prob": 0.6, "away_ml_prob": 0.43,
    "spread": -3.5, "spread_odds": -110, "spread_away_odds": -110,
    "total": 44.5, "over_odds": -110, "under_odds": -110,
    "source": "the_odds_api", "is_stale": False,
}


def factory_for(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def add_players(db) -> SimpleNamespace:
    """AAA: one player with a status row, one with none. DDD: one injured. BBB: one (other game)."""
    def player(espn_id, team, **status):
        p = Player(espn_id=espn_id, sport="nfl", name=f"P{espn_id}", current_team_abbr=team)
        db.add(p)
        db.flush()
        if status:
            db.add(PlayerStatus(player_id=p.id, **status))
        return p.id

    ids = SimpleNamespace(
        aaa_status=player("1001", "AAA", injury_status="Questionable", injury_detail="knee",
                          roster_status="active", updated_at=datetime(2024, 9, 20, 15, 30)),
        aaa_none=player("1002", "AAA"),
        ddd=player("1003", "DDD", injury_status="Out", injury_detail="hamstring", roster_status="ir",
                   updated_at=datetime(2024, 9, 21, 9, 0)),
        bbb=player("1004", "BBB", injury_status=None, roster_status="active",
                   updated_at=datetime(2024, 9, 21, 10, 0)),
    )
    db.commit()
    return ids


def add_upcoming_games(db, rows):
    """rows: (espn_id, kickoff aware UTC). Inserts bare upcoming NFL Game rows (state 'pre')."""
    for espn_id, kickoff in rows:
        db.add(Game(espn_id=espn_id, sport="nfl", season=2024, season_type=2, week=3,
                    game_date=kickoff.replace(tzinfo=None), state="pre", completed=False,
                    home_team_abbr="HHH", away_team_abbr="VVV"))
        db.add(NflverseGame(game_id=f"2024_03_{espn_id}", season=2024, season_type="REG",
                            week=3, home_team=f"H{espn_id}"[-4:], away_team=f"V{espn_id}"[-4:], espn=espn_id,
                            kickoff_utc=kickoff))
    db.commit()


def hours(n):
    return timedelta(hours=n)
