"""SETTLEMENT_SOURCE is an explicit, immutable artefact tied to the modules settlement calls."""
import ast
from pathlib import Path

import pytest

import main
from src.settlement import policy

POLICY_FILE = Path(policy.__file__)


def test_settlement_source_is_espn_for_all_sports():
    assert dict(policy.SETTLEMENT_SOURCE) == {"nfl": "espn", "nba": "espn", "mlb": "espn"}
    for sport in ("nfl", "nba", "mlb"):
        assert policy.settlement_source(sport) == "espn"
    with pytest.raises(KeyError):
        policy.settlement_source("nhl")


def test_settlement_source_immutable():
    with pytest.raises(TypeError):
        policy.SETTLEMENT_SOURCE["nfl"] = "sportradar"
    with pytest.raises(TypeError):
        del policy.SETTLEMENT_SOURCE["nfl"]
    assert policy.SETTLEMENT_SOURCE["nfl"] == "espn"


def test_policy_has_no_runtime_toggle():
    tree = ast.parse(POLICY_FILE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert imported == {"types"}, imported
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"os", "settings", "environ", "getenv"}


def test_sport_data_matches_policy():
    for sport, source in policy.SETTLEMENT_SOURCE.items():
        if source == "espn":
            assert main.SPORT_DATA[sport].__name__ == "src.data." + sport
    assert set(main.SPORT_DATA) == set(policy.SETTLEMENT_SOURCE)
