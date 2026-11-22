import gzip
import hashlib
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from src.config.settings import settings
from src.providers.base import NoopRequestContext, ProviderTransientError
from src.providers.nflverse import adapter as ad

CTX = NoopRequestContext()
SIGNED = "https://release-assets.githubusercontent.com/x/y?sig=SECRETSIG&token=abc"


@pytest.fixture(autouse=True)
def _clear_cache():
    ad._RELEASE_CACHE.clear()
    yield
    ad._RELEASE_CACHE.clear()


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _listing(assets):
    return {"assets": [{"name": n, "digest": d, "size": s, "updated_at": "2026-01-01T00:00:00Z"}
                       for n, (d, s) in assets.items()]}


async def test_list_release_and_ttl_cache():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json=_listing({"a.csv.gz": ("sha256:" + "a" * 64, 10)}))

    async with _client(handler) as c:
        first = await ad._list_release(c, "pbp", CTX)
        second = await ad._list_release(c, "pbp", CTX)
    assert calls == ["https://api.github.com/repos/nflverse/nflverse-data/releases/tags/pbp"]
    assert first == second == {"a.csv.gz": ("sha256:" + "a" * 64, 10, "2026-01-01T00:00:00Z")}


async def _dl(handler, data=b"abc", digest=None, asset="x.csv.gz"):
    async with _client(handler) as c:
        return await ad._download(c, "pbp", asset, digest or _digest(data), CTX)


async def test_download_ok_and_digest_mismatch():
    body = b"hello"
    ok = await _dl(lambda r: httpx.Response(200, content=body), body)
    assert ok == body
    with pytest.raises(ValueError, match="sha256 mismatch") as ei:
        await _dl(lambda r: httpx.Response(200, content=body), body, digest="sha256:" + "0" * 64)
    assert not isinstance(ei.value, ProviderTransientError)


async def test_redirect_allowlist_and_cap():
    body = b"data"

    def good(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": SIGNED})
        return httpx.Response(200, content=body)

    assert await _dl(good, body) == body
    evil = lambda r: httpx.Response(302, headers={"location": "https://evil.example.com/a"})  # noqa: E731
    with pytest.raises(ValueError, match="redirect refused"):
        await _dl(evil, body)

    def loop(request):
        return httpx.Response(302, headers={"location": "https://github.com/again"})

    with pytest.raises(ValueError, match="redirect refused"):
        await _dl(loop, body)


async def test_size_cap(monkeypatch):
    monkeypatch.setattr(settings, "nflverse_max_download_bytes", 5)
    body = b"0123456789"
    with pytest.raises(ValueError, match="download cap"):
        await _dl(lambda r: httpx.Response(200, content=body), body)


def test_archive_path_and_plain_csv_gzipped(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "nflverse_data_dir", str(tmp_path))
    digest = "ab" * 32
    path = ad._archive("ftn", "ftn:2025", digest, ad._to_gzip("ftn_charting_2025.csv", b"a,b\n1,2\n"))
    assert path == tmp_path / "ftn" / "ftn_2025" / f"{digest}.csv.gz"
    assert gzip.decompress(path.read_bytes()) == b"a,b\n1,2\n"
    assert not list(path.parent.glob("*.tmp"))
    with pytest.raises(ValueError):
        ad.archive_path("pbp", "pbp:../../etc", digest)
    with pytest.raises(ValueError):
        ad.archive_path("pbp", "pbp:2025", "../../x")


@pytest.mark.parametrize("status,exc", [
    (500, ProviderTransientError), (403, ProviderTransientError), (429, ProviderTransientError),
    (404, ValueError),
])
async def test_status_mapping(status, exc):
    with pytest.raises(exc) as ei:
        await _dl(lambda r: httpx.Response(status), b"x")
    if status != 404:
        assert isinstance(ei.value, ProviderTransientError)
    else:
        assert not isinstance(ei.value, ProviderTransientError)


async def test_timeout_is_transient():
    def boom(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ProviderTransientError):
        await _dl(boom, b"x")


async def test_errors_never_contain_signed_query():
    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": SIGNED})
        return httpx.Response(200, content=b"zzz")

    with pytest.raises(ValueError) as ei:
        await _dl(handler, b"data")
    text = str(ei.value)
    assert "SECRETSIG" not in text and "sig=" not in text and "x.csv.gz" in text


# ----------------------------------------------------------------------------- fetch_analytics
from tests.nflverse_fixture_provider import install_nflverse_fixtures  # noqa: E402


async def _units(partition, monkeypatch, tmp_path, unit_rows=None):
    install_nflverse_fixtures(monkeypatch, tmp_path)
    if unit_rows:
        monkeypatch.setattr(settings, "nflverse_unit_rows", unit_rows)
    adp = ad.NflverseAdapter()
    batch = await adp.fetch_analytics("nfl", partition_key=partition, cursor={}, request_context=CTX)
    first, rows = batch, []
    while not batch.done:
        batch = await adp.fetch_analytics("nfl", partition_key=partition, cursor=batch.next_cursor,
                                          request_context=CTX)
        rows.extend(batch.rows)
    return first, batch, rows


async def test_first_unit_downloads_and_later_units_read_archive(monkeypatch, tmp_path):
    first, last, rows = await _units("pbp:2025", monkeypatch, tmp_path, unit_rows=7)
    assert first.rows == () and first.done is False
    c = first.next_cursor
    assert c["offset"] == 0 and c["row_total"] > 7 and c["size"] > 0 and len(c["header_hash"]) == 64
    assert len(rows) == c["row_total"] and last.done and last.next_cursor["offset"] == c["row_total"]
    assert (tmp_path / "pbp" / "pbp_2025").is_dir()

    async def no_net(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(ad, "_download", no_net)
    monkeypatch.setattr(ad, "_list_release", no_net)
    again = await ad.NflverseAdapter().fetch_analytics(
        "nfl", partition_key="pbp:2025", cursor={**c, "offset": 7}, request_context=CTX)
    assert len(again.rows) == 7 and again.next_cursor["offset"] == 14


async def test_stats_ngs_ref_tags(monkeypatch, tmp_path):
    _, _, stats = await _units("stats:2025", monkeypatch, tmp_path)
    assert {r["_file"] for r in stats} == {"week", "reg"}
    _, _, ngs = await _units("ngs:all", monkeypatch, tmp_path)
    assert {r["_family"] for r in ngs} == {"passing", "receiving", "rushing"}
    _, _, ref = await _units("ref:all", monkeypatch, tmp_path)
    assert {r["_file"] for r in ref} == {"players", "games"}


async def test_ftn_plain_csv_is_archived_gzipped(monkeypatch, tmp_path):
    first, _, rows = await _units("ftn:2025", monkeypatch, tmp_path)
    assert rows and first.next_cursor["row_total"] == len(rows)
    (f,) = list((tmp_path / "ftn" / "ftn_2025").glob("*.csv.gz"))
    assert gzip.decompress(f.read_bytes()).startswith(b"ftn_game_id,nflverse_game_id")


async def test_check_all_lists_without_downloading(monkeypatch, tmp_path):
    install_nflverse_fixtures(monkeypatch, tmp_path)

    async def no_dl(*a, **k):
        raise AssertionError("downloaded")

    monkeypatch.setattr(ad, "_download", no_dl)
    batch = await ad.NflverseAdapter().fetch_analytics(
        "nfl", partition_key="check:all", cursor={}, request_context=CTX)
    assert batch.done and batch.rows
    assert {"dataset", "partition", "asset", "digest", "size", "updated_at"} <= set(batch.rows[0])
    assert {r["partition"] for r in batch.rows} >= {"pbp:2025", "stats:2025", "ngs:all", "ref:all"}
    assert "pbp:2016" in {r["partition"] for r in batch.rows}


async def test_changed_cursor_digest_raises(monkeypatch, tmp_path):
    first, _, _ = await _units("pbp:2025", monkeypatch, tmp_path)
    bad = {**first.next_cursor, "files": [{"kind": "pbp", "digest": "0" * 64}], "digest": "0" * 64}
    with pytest.raises(ValueError):
        await ad.NflverseAdapter().fetch_analytics("nfl", partition_key="pbp:2025", cursor=bad,
                                                   request_context=CTX)
    tampered = {**first.next_cursor, "digest": "1" * 64}
    with pytest.raises(ValueError):
        await ad.NflverseAdapter().fetch_analytics("nfl", partition_key="pbp:2025", cursor=tampered,
                                                   request_context=CTX)


@pytest.mark.parametrize("key", ["bogus:2025", "pbp:abcd", "pbp:2015", "pbp:all", "ngs:2025", "pbp", "pbp:2025:1"])
async def test_invalid_partition_raises(key):
    with pytest.raises(ValueError):
        await ad.NflverseAdapter().fetch_analytics("nfl", partition_key=key, cursor={}, request_context=CTX)


async def test_other_sport_rejected():
    with pytest.raises(ValueError):
        await ad.NflverseAdapter().fetch_analytics("nba", partition_key="check:all", cursor={},
                                                   request_context=CTX)


async def test_stats_import_without_postseason_file(monkeypatch, tmp_path):
    """HI-01: stats_player_post_<season> is optional; week and reg import on their own."""
    from tests import nflverse_fixture_provider as fx

    monkeypatch.delitem(fx.SERVED, ("stats_player", "stats_player_post_2025.csv.gz"))
    first, _, rows = await _units("stats:2025", monkeypatch, tmp_path)
    kinds = [f["kind"] for f in first.next_cursor["files"]]
    assert kinds == ["week", "reg"] and rows
    assert first.next_cursor["digest"] == ad.combined_digest(f["digest"] for f in first.next_cursor["files"])


async def test_asset_without_published_digest_downloads_with_size_check():
    """HI-02: GitHub lists older assets with digest null; they import, verified by listed size."""
    body = b"old asset"
    async with _client(lambda r: httpx.Response(200, content=body)) as c:
        assert await ad._download(c, "pbp", "x.csv.gz", None, CTX, expected_size=len(body)) == body
        with pytest.raises(ValueError, match="size mismatch"):
            await ad._download(c, "pbp", "x.csv.gz", None, CTX, expected_size=len(body) + 1)
        with pytest.raises(ValueError, match="no sha256 digest or size"):
            await ad._download(c, "pbp", "x.csv.gz", None, CTX)


def test_change_key_prefers_digest_and_falls_back_to_listing():
    sha = "ab" * 32
    assert ad.change_key("a.csv", "sha256:" + sha.upper(), 10, "t") == sha
    meta = ad.change_key("a.csv", None, 10, "2026-01-01T00:00:00Z")
    assert len(meta) == 64 and meta != ad.change_key("a.csv", None, 11, "2026-01-01T00:00:00Z")
    assert meta != ad.change_key("a.csv", None, 10, "2026-02-01T00:00:00Z")
    assert ad.change_key("a.csv", None, 0, "t") is None and ad.change_key("a.csv", None, 10, None) is None
    assert ad.change_key("a.csv", "md5:abc", 10, "t") is None


async def test_first_unit_imports_asset_listed_without_digest(monkeypatch, tmp_path):
    """HI-02: pbp 2016 has no published digest; it is archived under the local sha256."""
    from tests import nflverse_fixture_provider as fx

    install = fx.install_nflverse_fixtures(monkeypatch, tmp_path)
    real_list = ad._list_release

    async def no_digest(client, tag, request_context):
        return {n: (None, s, u) for n, (_d, s, u) in (await real_list(client, tag, request_context)).items()}

    monkeypatch.setattr(ad, "_list_release", no_digest)
    adp = ad.NflverseAdapter()
    first = await adp.fetch_analytics("nfl", partition_key="pbp:2016", cursor={}, request_context=CTX)
    (entry,) = first.next_cursor["files"]
    data = fx.asset_bytes("pbp", "play_by_play_2016.csv.gz")
    assert entry["digest"] == hashlib.sha256(data).hexdigest()
    assert entry["key"] == ad.change_key("play_by_play_2016.csv.gz", None, len(data), "2026-01-01T00:00:00Z")
    assert first.next_cursor["digest"] == entry["key"] and first.next_cursor["row_total"] > 0
    later = await adp.fetch_analytics("nfl", partition_key="pbp:2016", cursor=first.next_cursor,
                                      request_context=CTX)
    assert later.rows
    install()


class _Endless(httpx.AsyncByteStream):
    """A chunked body with no Content-Length that counts how much was pulled from it."""

    def __init__(self, chunks=1000, size=10):
        self.pulled, self.chunks, self.size = 0, chunks, size

    async def __aiter__(self):
        for _ in range(self.chunks):
            self.pulled += 1
            yield b"x" * self.size


async def test_download_stops_reading_once_past_the_cap(monkeypatch):
    """ME-01: an oversized chunked body is abandoned early, never fully buffered."""
    monkeypatch.setattr(settings, "nflverse_max_download_bytes", 50)
    stream = _Endless()
    with pytest.raises(ValueError, match="download cap"):
        await _dl(lambda r: httpx.Response(200, stream=stream), b"x")
    assert stream.pulled < 10


async def test_download_rejects_on_listing_size_and_content_length_before_reading(monkeypatch):
    monkeypatch.setattr(settings, "nflverse_max_download_bytes", 50)
    calls = []

    def never(request):
        calls.append(request)
        return httpx.Response(200, content=b"x")

    async with _client(never) as c:
        with pytest.raises(ValueError, match="download cap"):
            await ad._download(c, "pbp", "x.csv.gz", _digest(b"x"), CTX, expected_size=51)
    assert calls == []  # rejected from the listing alone
    stream = _Endless()
    with pytest.raises(ValueError, match="download cap"):
        await _dl(lambda r: httpx.Response(200, headers={"content-length": "999"}, stream=stream), b"x")
    assert stream.pulled == 0


async def test_pooled_client_wrapper_is_streamed():
    from src.core.upstream import _TimedClient

    async with _client(lambda r: httpx.Response(200)) as c:
        assert ad._stream_client(_TimedClient(c, 5.0)) is c and ad._stream_client(c) is c
    assert ad._stream_client(object()) is None
