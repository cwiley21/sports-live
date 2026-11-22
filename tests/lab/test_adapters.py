"""Adapter registry: fixed LookupError for an unknown pair; the NFL game adapter is registered."""
import pytest

from src.lab import adapters
import src.lab.pregame.nfl_adapter as nfl_adapter  # noqa: F401  (registers the adapter)


def test_unknown_pair_raises_a_fixed_lookup_error():
    with pytest.raises(LookupError, match="no adapter for this sport and entity") as exc:
        adapters.get_adapter("hockey", "game")
    assert "hockey" not in str(exc.value)


def test_nfl_game_adapter_is_registered():
    a = adapters.get_adapter("nfl", "game")
    assert (a.sport, a.entity) == ("nfl", "game") and a.min_train_rows > 0


def test_register_replaces_and_returns_the_adapter():
    snapshot = dict(adapters._ADAPTERS)
    try:
        class Fake:
            sport, entity, min_train_rows = "nfl", "game", 1

        fake = adapters.register_adapter(Fake())
        assert adapters.get_adapter("nfl", "game") is fake
    finally:
        adapters._ADAPTERS.clear()
        adapters._ADAPTERS.update(snapshot)
