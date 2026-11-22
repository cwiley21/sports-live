"""Input validation utilities."""

import re
from fastapi import HTTPException


def validate_game_id(game_id: str) -> bool:
    """Validate game ID format (ESPN game IDs are typically numeric or alphanumeric)."""
    if not game_id or len(game_id) > 50:
        return False
    # ESPN game IDs are typically all numbers or contain slashes and numbers
    return bool(re.match(r"^[0-9]+$|^[a-z0-9-]+$", game_id, re.IGNORECASE))


def validate_team_name(team_name: str) -> bool:
    """Validate team name format."""
    if not team_name or len(team_name) > 100:
        return False
    # Team names are typically alphanumeric with spaces and hyphens
    return bool(re.match(r"^[a-z0-9\s\-]+$", team_name, re.IGNORECASE))


def validate_game_id_or_raise(game_id: str) -> str:
    """Validate game ID or raise HTTPException."""
    if not validate_game_id(game_id):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid game ID format: {game_id}",
        )
    return game_id


def validate_team_name_or_raise(team_name: str) -> str:
    """Validate team name or raise HTTPException."""
    if not validate_team_name(team_name):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid team name format: {team_name}",
        )
    return team_name
