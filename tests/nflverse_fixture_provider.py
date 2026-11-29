"""Offline nflverse test helper: serves recorded excerpts through the adapter's download seam.

Lives under tests/ (never src/). install_nflverse_fixtures patches the adapter's release listing,
download function and HTTP client so no request is ever built, and points nflverse_data_dir at
tmp_path.
"""
from __future__ import annotations

import gzip
import hashlib
from contextlib import asynccontextmanager
from pathlib import Path

from src.config.settings import settings
from src.providers.nflverse import adapter as ad

FIXTURES = Path(__file__).parent / "fixtures" / "nflverse"

# (release tag, asset name) -> fixture excerpt file
SERVED = {
    ("pbp", "play_by_play_2025.csv.gz"): "pbp_2025_excerpt.csv.gz",
    ("pbp", "play_by_play_2016.csv.gz"): "pbp_2016_excerpt.csv.gz",
    ("stats_player", "stats_player_week_2025.csv.gz"): "stats_player_week_2025_excerpt.csv",
    ("stats_player", "stats_player_reg_2025.csv.gz"): "stats_player_reg_2025_excerpt.csv",
    ("stats_player", "stats_player_post_2025.csv.gz"): "HEADER_ONLY:stats_player_reg_2025_excerpt.csv",
    ("ftn_charting", "ftn_charting_2025.csv"): "ftn_charting_2025_excerpt.csv",
    ("pbp_participation", "pbp_participation_2025.csv"): "pbp_participation_2025_excerpt.csv",
    ("nextgen_stats", "ngs_passing.csv.gz"): "ngs_passing_excerpt.csv",
    ("nextgen_stats", "ngs_receiving.csv.gz"): "ngs_receiving_excerpt.csv",
    ("nextgen_stats", "ngs_rushing.csv.gz"): "ngs_rushing_excerpt.csv",
    ("players", "players.csv.gz"): "players_excerpt.csv",
    ("schedules", "games.csv.gz"): "games_excerpt.csv",
}


def asset_bytes(tag: str, asset: str) -> bytes:
    """Bytes exactly as GitHub would serve them (gzip for .gz names, plain for .csv)."""
    src = SERVED[(tag, asset)]
    if src.startswith("HEADER_ONLY:"):
        raw = (FIXTURES / src.split(":", 1)[1]).read_bytes().split(b"\n", 1)[0] + b"\n"
    else:
        raw = (FIXTURES / src).read_bytes()
        if src.endswith(".gz"):
            return raw
    return gzip.compress(raw, mtime=0) if asset.endswith(".gz") else raw


def digest_of(tag: str, asset: str) -> str:
    return "sha256:" + hashlib.sha256(asset_bytes(tag, asset)).hexdigest()


def install_nflverse_fixtures(monkeypatch, tmp_path):
    """Patch the adapter to serve fixture bytes; returns a restore() callable."""
    originals = (ad._list_release, ad._download, ad.upstream_client, settings.nflverse_data_dir)

    async def fake_list(client, tag, request_context):
        return {a: (digest_of(t, a), len(asset_bytes(t, a)), "2026-01-01T00:00:00Z")
                for (t, a) in SERVED if t == tag}

    async def fake_download(client, tag, asset, expected_digest, request_context, *, expected_size=None):
        data = asset_bytes(tag, asset)
        if expected_digest is None:  # listed without a digest: the real adapter checks the size
            if expected_size != len(data):
                raise ValueError(f"nflverse size mismatch ({asset})")
        elif expected_digest != digest_of(tag, asset):
            raise ValueError(f"nflverse sha256 mismatch ({asset})")
        return data

    @asynccontextmanager
    async def fake_client(*, timeout=5.0, provider="nflverse"):
        yield None

    monkeypatch.setattr(ad, "_list_release", fake_list)
    monkeypatch.setattr(ad, "_download", fake_download)
    monkeypatch.setattr(ad, "upstream_client", fake_client)
    monkeypatch.setattr(settings, "nflverse_data_dir", str(tmp_path))

    def restore():
        monkeypatch.setattr(ad, "_list_release", originals[0])
        monkeypatch.setattr(ad, "_download", originals[1])
        monkeypatch.setattr(ad, "upstream_client", originals[2])
        monkeypatch.setattr(settings, "nflverse_data_dir", originals[3])

    return restore
