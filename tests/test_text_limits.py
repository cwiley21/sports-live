"""Bounded writer text stays aligned with the schema."""
import pytest

from src.core.text_limits import COLUMN_LIMITS, clip
from src.models import Base


@pytest.mark.parametrize("value,limit,expected", [
    (None, 3, None), ("ab", 3, "ab"), ("abc", 3, "abc"),
    ("abcd", 3, "abc"), ("", 3, ""), ("abc", 0, ""),
    ("🏈éxy", 2, "🏈é"),
])
def test_clip(value, limit, expected):
    assert clip(value, limit) == expected


@pytest.mark.parametrize("key,limit", COLUMN_LIMITS.items())
def test_limits_match_model_columns(key, limit):
    table, column = key.split(".")
    assert Base.metadata.tables[table].c[column].type.length == limit
