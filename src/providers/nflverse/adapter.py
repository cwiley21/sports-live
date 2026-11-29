"""nflverse ANALYTICS adapter: bounded, verified downloads archived by digest.

Deviation note: AnalyticsBatch.rows carry staged nflverse dataset records (parsed dicts keyed by
model column names, plus a `_file` / `_family` tag where a partition mixes sources), not
AnalyticsValueIn dicts. execute_operation does not validate row shape, so this is allowed.

Security: follow_redirects is off and redirects are followed manually (max 2 hops) with a host
allowlist on every hop; downloads are size-capped and sha256-verified against the GitHub release
digest; archive paths are built only from allowlisted dataset names, int seasons and hex digests.
Only asset names are ever logged or put in error text, never URLs (signed query strings).
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import itertools
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from cachetools import TTLCache

from src.config.settings import settings
from src.core.upstream import upstream_client
from src.nflverse import columns as C
from src.nflverse import parse
from src.providers.base import AnalyticsBatch, ProviderTransientError

ALLOWED_HOSTS = frozenset({"github.com", "api.github.com", "release-assets.githubusercontent.com"})
RELEASE_TAGS = frozenset({"pbp", "stats_player", "nextgen_stats", "ftn_charting", "players", "schedules",
                          "pbp_participation"})
DATASETS = frozenset({"pbp", "stats", "ftn", "participation", "ngs", "ref", "check"})
_SEASONAL = frozenset({"pbp", "stats", "ftn", "participation"})
MAX_REDIRECTS = 2
_API = "https://api.github.com/repos/nflverse/nflverse-data/releases/tags/{tag}"
_DOWNLOAD = "https://github.com/nflverse/nflverse-data/releases/download/{tag}/{asset}"
DOWNLOAD_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)
LIST_TIMEOUT = httpx.Timeout(10.0)
_HEADERS = {"User-Agent": "nfl-live-client", "Accept": "application/vnd.github+json"}
_TRANSIENT = (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError)
_REDIRECTS = (301, 302, 303, 307, 308)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_RELEASE_CACHE: TTLCache = TTLCache(maxsize=16, ttl=600)


class RestartImport(ValueError):
    """The job's cursor can never succeed (archive gone, digest mismatch, generation replaced).
    The job runner clears the cursor of a job failing with this, so the next attempt and an
    admin retry start again from unit 0 instead of repeating the same failure."""

    reset_cursor = True

# Asset kinds a partition imports without: stats_player_post_<season> is only published once the
# playoffs start, so the regular season must import from the week and reg files alone.
OPTIONAL_KINDS = frozenset({"post"})


def required_assets(dataset: str, season) -> set:
    """Asset names that must be listed before a partition can be imported."""
    return {asset for _tag, asset, kind in assets_for(dataset, season) if kind not in OPTIONAL_KINDS}


def _season_assets(dataset: str, season: int) -> list:
    if dataset == "pbp":
        return [("pbp", f"play_by_play_{season}.csv.gz", "pbp")]
    if dataset == "stats":
        return [("stats_player", f"stats_player_{k}_{season}.csv.gz", k) for k in ("week", "reg", "post")]
    if dataset == "participation":
        return [("pbp_participation", f"pbp_participation_{season}.csv", "participation")]
    return [("ftn_charting", f"ftn_charting_{season}.csv", "ftn")]


# dataset + partition -> [(release tag, asset name, kind)]
def assets_for(dataset: str, season) -> list:
    if dataset in _SEASONAL:
        return _season_assets(dataset, int(season))
    if dataset == "ngs":
        return [("nextgen_stats", f"ngs_{k}.csv.gz", k) for k in ("passing", "receiving", "rushing")]
    if dataset == "ref":
        return [("players", "players.csv.gz", "players"), ("schedules", "games.csv.gz", "games")]
    raise ValueError(f"no assets for dataset {dataset!r}")


def parse_partition(partition_key) -> tuple:
    """Validate '<dataset>:<season|all>'; returns (dataset, season_or_None, canonical partition)."""
    if not isinstance(partition_key, str) or partition_key.count(":") != 1:
        raise ValueError("invalid nflverse partition")
    dataset, tail = partition_key.split(":")
    if dataset not in DATASETS:
        raise ValueError("unknown nflverse dataset")
    if dataset in _SEASONAL:
        if not re.fullmatch(r"\d{4}", tail):
            raise ValueError("season must be a four digit year")
        season = int(tail)
        if season < int(settings.nflverse_first_season) or season > datetime.now(timezone.utc).year + 1:
            raise ValueError("season out of range")
        return dataset, season, f"{dataset}:{season}"
    if tail != "all":
        raise ValueError(f"{dataset} partitions must be '{dataset}:all'")
    return dataset, None, f"{dataset}:all"


def archive_path(dataset: str, partition: str, digest: str) -> Path:
    """<data_dir>/<dataset>/<partition with ':' as '_'>/<sha256>.csv.gz from validated parts only."""
    dataset_ok, _season, canonical = parse_partition(partition)
    if dataset_ok != dataset or not _HEX64.match(digest or ""):
        raise ValueError("invalid archive reference")
    root = Path(settings.nflverse_data_dir)
    return root / dataset / canonical.replace(":", "_") / f"{digest}.csv.gz"


def _archive(dataset: str, partition: str, digest: str, data: bytes) -> Path:
    """Atomically write gzip bytes into the digest-named archive file."""
    path = archive_path(dataset, partition, digest)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


def _check_status(resp, label: str) -> None:
    code = resp.status_code
    if code in (403, 429) or code >= 500:
        raise ProviderTransientError(f"nflverse upstream status {code} ({label})")
    if code == 404:
        raise ValueError(f"nflverse asset not found: {label}")
    if not 200 <= code < 300:
        raise ValueError(f"nflverse unexpected status {code} ({label})")


async def _get(client, url: str, *, timeout, label: str, request_context):
    await request_context.before_request(0)
    try:
        return await client.get(url, timeout=timeout, follow_redirects=False, headers=_HEADERS)
    except _TRANSIENT as exc:
        raise ProviderTransientError(f"nflverse transport failure: {type(exc).__name__} ({label})") from None


async def _list_release(client, tag: str, request_context) -> dict:
    """{asset_name: (digest, size, updated_at)} for a release tag; cached for 10 minutes."""
    if tag not in RELEASE_TAGS:
        raise ValueError("unknown release tag")
    if tag in _RELEASE_CACHE:
        return dict(_RELEASE_CACHE[tag])
    resp = await _get(client, _API.format(tag=tag), timeout=LIST_TIMEOUT, label=f"release {tag}",
                      request_context=request_context)
    _check_status(resp, f"release {tag}")
    try:
        assets = resp.json().get("assets") or []
        listing = {a["name"]: (a.get("digest"), int(a.get("size") or 0), a.get("updated_at")) for a in assets}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError(f"nflverse release listing malformed ({tag})") from None
    _RELEASE_CACHE[tag] = listing
    return dict(listing)


def change_key(asset: str, digest, size, updated_at):
    """Per-file change signal for one listed asset (64 hex chars), or None when there is none.

    GitHub publishes a sha256 `digest` only for assets uploaded since mid-2025; older nflverse
    files list `digest: null`. Those are keyed on the listed size and updated_at instead (a
    re-upload changes both), downloaded over the same allowlisted https path, checked against
    the listed size, and archived under the sha256 computed locally (trust on first use).
    """
    if digest:
        value = str(digest).lower()
        if value.startswith("sha256:") and _HEX64.match(value[len("sha256:"):]):
            return value[len("sha256:"):]
        return None  # a digest in some other form: never guess
    if not updated_at or not isinstance(size, int) or size <= 0:
        return None
    return hashlib.sha256(f"nflverse-listing\n{asset}\n{size}\n{updated_at}".encode()).hexdigest()


def _check_declared(resp, cap: int, asset: str) -> None:
    declared = resp.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > cap:
        raise ValueError(f"nflverse asset exceeds the download cap ({asset})")


def _stream_client(client):
    """The httpx.AsyncClient to stream with: the client itself, or the pooled client wrapped by
    src.core.upstream._TimedClient (which only exposes get()). None for any other object."""
    if isinstance(client, httpx.AsyncClient):
        return client
    inner = getattr(client, "client", None)
    return inner if isinstance(inner, httpx.AsyncClient) else None


async def _hop(client, url: str, asset: str, cap: int, request_context):
    """One download request -> (response, body or None).

    The body of a 2xx response is streamed: Content-Length is checked before reading, and the
    read stops as soon as the byte count passes the cap, so an oversized or endless body is never
    buffered. Redirect and error responses are returned without reading their body. A client
    that cannot stream falls back to a buffered get (the caller still applies the cap).
    """
    raw = _stream_client(client)
    if raw is None:
        return await _get(client, url, timeout=DOWNLOAD_TIMEOUT, label=asset,
                          request_context=request_context), None
    await request_context.before_request(0)
    try:
        async with raw.stream("GET", url, timeout=DOWNLOAD_TIMEOUT, follow_redirects=False,
                              headers=_HEADERS) as resp:
            if not 200 <= resp.status_code < 300:
                return resp, None
            _check_declared(resp, cap, asset)
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf += chunk
                if len(buf) > cap:
                    raise ValueError(f"nflverse asset exceeds the download cap ({asset})")
            return resp, bytes(buf)
    except _TRANSIENT as exc:
        raise ProviderTransientError(f"nflverse transport failure: {type(exc).__name__} ({asset})") from None


async def _download(client, tag: str, asset: str, expected_digest, request_context, *,
                    expected_size=None) -> bytes:
    """Fetch one release asset: host allowlist per hop, size cap, sha256 against the listed digest
    (or, for an asset listed without a digest, the exact listed size)."""
    if tag not in RELEASE_TAGS or not re.fullmatch(r"[A-Za-z0-9_.-]+", asset or ""):
        raise ValueError("invalid asset reference")
    if expected_digest:
        if not isinstance(expected_digest, str) or not expected_digest.startswith("sha256:"):
            raise ValueError(f"no sha256 digest published for {asset}")
        want = expected_digest[len("sha256:"):].lower()
    elif isinstance(expected_size, int) and expected_size > 0:
        want = None  # no published digest: verified against the listed size below
    else:
        raise ValueError(f"no sha256 digest or size published for {asset}")
    cap = int(settings.nflverse_max_download_bytes)
    if isinstance(expected_size, int) and expected_size > cap:  # the listing already says too big
        raise ValueError(f"nflverse asset exceeds the download cap ({asset})")
    url, hops = _DOWNLOAD.format(tag=tag, asset=asset), 0
    while True:
        resp, body = await _hop(client, url, asset, cap, request_context)
        if resp.status_code in _REDIRECTS:
            hops += 1
            target = urljoin(url, resp.headers.get("location", ""))
            parsed = urlparse(target)
            if hops > MAX_REDIRECTS or parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
                raise ValueError(f"nflverse redirect refused ({asset})")
            url = target
            continue
        break
    _check_status(resp, asset)
    _check_declared(resp, cap, asset)
    data = body if body is not None else resp.content
    if len(data) > cap:
        raise ValueError(f"nflverse asset exceeds the download cap ({asset})")
    if want is None:
        if len(data) != expected_size:
            raise ValueError(f"nflverse size mismatch ({asset})")
    elif hashlib.sha256(data).hexdigest() != want:
        raise ValueError(f"nflverse sha256 mismatch ({asset})")
    return data


def _to_gzip(asset: str, data: bytes) -> bytes:
    """Plain CSV assets are gzipped locally so every archive file is .csv.gz."""
    return data if asset.endswith(".gz") else gzip.compress(data, mtime=0)


_WANTED = {
    "pbp": C.PBP_COLUMNS, "ftn": C.FTN_COLUMNS, "players": C.PLAYERS_COLUMNS, "games": C.GAMES_COLUMNS,
    "participation": C.PARTICIPATION_COLUMNS,
}


def _parsed_stream(dataset: str, kind: str, path):
    """Parsed, tagged rows for one archived file (the only reader; never touches the network)."""
    if dataset == "pbp":
        yield from parse.parse_pbp(parse.stream_rows(path, _WANTED["pbp"]))
    elif dataset == "ftn":
        yield from parse.parse_ftn(parse.stream_rows(path, _WANTED["ftn"]))
    elif dataset == "participation":
        yield from parse.parse_participation(parse.stream_rows(path, _WANTED["participation"]))
    elif dataset == "stats":
        mode = "week" if kind == "week" else "season"
        for raw in parse.stream_rows(path, parse.stats_wanted(mode)):
            st = raw.get("season_type") or ("POST" if kind == "post" else "REG")
            for row in parse.parse_stats([raw], st, mode):  # empty for rows without a player id
                row["_file"] = kind
                yield row
    elif dataset == "ngs":
        for row in parse.parse_ngs(parse.stream_rows(path, parse.ngs_wanted(kind)), kind):
            row["_family"] = kind
            yield row
    else:  # ref
        builder = parse.parse_players if kind == "players" else parse.parse_games
        for row in builder(parse.stream_rows(path, _WANTED[kind])):
            row["_file"] = kind
            yield row


def _all_rows(dataset: str, partition: str, files: list):
    for entry in files:
        path = archive_path(dataset, partition, entry["digest"])
        if not path.is_file():
            raise ValueError(f"archived nflverse file missing ({entry['kind']})")
        yield from _parsed_stream(dataset, entry["kind"], path)


def _header_hash(dataset: str, partition: str, files: list) -> str:
    h = hashlib.sha256()
    for entry in files:
        with parse.open_text(archive_path(dataset, partition, entry["digest"])) as fh:
            h.update(fh.readline().encode("utf-8"))
    return h.hexdigest()


def combined_digest(digests) -> str:
    """One digest for a partition: the file digest itself, or sha256 of the sorted, newline-joined
    digests. Used by unit 0 (cursor) and the daily check so both sides compare equal."""
    items = sorted(str(d).lower() for d in digests)
    if len(items) == 1:
        return items[0]
    return hashlib.sha256("\n".join(items).encode()).hexdigest()


def _combined_digest(files: list) -> str:
    # `key` is the listing change signal (equal to `digest` when GitHub publishes a sha256);
    # cursors written before it existed carry only `digest`.
    return combined_digest([f.get("key") or f["digest"] for f in files])


def _scan(dataset: str, partition: str, files: list) -> tuple:
    total = sum(1 for _ in _all_rows(dataset, partition, files))
    return total, _header_hash(dataset, partition, files)


def _read_unit(dataset: str, partition: str, files: list, offset: int, size: int) -> list:
    return list(itertools.islice(_all_rows(dataset, partition, files), offset, offset + size))


def _classify(tag: str, name: str):
    """Map a release asset to its (dataset, partition) or None when it is not one we import."""
    first = int(settings.nflverse_first_season)
    patterns = (
        ("pbp", r"play_by_play_(\d{4})\.csv\.gz", "pbp"),
        ("stats_player", r"stats_player_(?:week|reg|post)_(\d{4})\.csv\.gz", "stats"),
        ("ftn_charting", r"ftn_charting_(\d{4})\.csv", "ftn"),
        ("pbp_participation", r"pbp_participation_(\d{4})\.csv", "participation"),
    )
    for want_tag, rx, dataset in patterns:
        m = re.fullmatch(rx, name)
        if dataset == "participation" and not settings.nflverse_participation_enabled:
            continue  # owner-gated: invisible to the daily check unless explicitly enabled
        if tag == want_tag and m and int(m.group(1)) >= first:
            return dataset, f"{dataset}:{m.group(1)}"
    if tag == "nextgen_stats" and re.fullmatch(r"ngs_(passing|receiving|rushing)\.csv\.gz", name):
        return "ngs", "ngs:all"
    if (tag, name) in (("players", "players.csv.gz"), ("schedules", "games.csv.gz")):
        return "ref", "ref:all"
    return None


class NflverseAdapter:
    async def fetch_analytics(self, sport, *, partition_key, cursor, request_context) -> AnalyticsBatch:
        if sport != "nfl":
            raise ValueError(f"nflverse does not serve sport {sport!r}")
        dataset, season, partition = parse_partition(partition_key)
        cursor = cursor or {}
        if dataset == "check":
            return await self._check(request_context)
        if "digest" not in cursor:
            return await self._first_unit(dataset, season, partition, request_context)
        return await self._later_unit(dataset, partition, cursor)

    async def _check(self, request_context) -> AnalyticsBatch:
        rows = []
        async with upstream_client(timeout=10.0, provider="nflverse") as client:
            for tag in sorted(RELEASE_TAGS):
                listing = await _list_release(client, tag, request_context)
                for name, (digest, size, updated) in sorted(listing.items()):
                    hit = _classify(tag, name)
                    if hit:
                        rows.append({"dataset": hit[0], "partition": hit[1], "asset": name,
                                     "digest": digest, "size": size, "updated_at": updated})
        return AnalyticsBatch(rows=tuple(rows), next_cursor={}, done=True)

    async def _first_unit(self, dataset, season, partition, request_context) -> AnalyticsBatch:
        files, size, updated = [], 0, []
        async with upstream_client(timeout=10.0, provider="nflverse") as client:
            for tag, asset, kind in assets_for(dataset, season):
                listing = await _list_release(client, tag, request_context)
                if asset not in listing:
                    if kind in OPTIONAL_KINDS:
                        continue  # not published yet; its later appearance changes the digest
                    raise ValueError(f"nflverse asset not published: {asset}")
                digest, listed_size, listed_updated = listing[asset]
                key = change_key(asset, digest, listed_size, listed_updated)
                if key is None:
                    raise ValueError(f"nflverse asset has no digest or size to verify: {asset}")
                if listed_updated:
                    updated.append(str(listed_updated))
                if digest and key and archive_path(dataset, partition, key).is_file():
                    # listed sha256 names an archive written earlier from verified bytes: reuse it
                    files.append({"kind": kind, "digest": key, "key": key})
                    size += listed_size
                    continue
                data = await _download(client, tag, asset, digest, request_context,
                                       expected_size=listed_size)
                file_digest = hashlib.sha256(data).hexdigest()  # verified bytes name the archive
                _archive(dataset, partition, file_digest, _to_gzip(asset, data))
                files.append({"kind": kind, "digest": file_digest, "key": key})
                size += len(data)
        total, header_hash = await asyncio.to_thread(_scan, dataset, partition, files)
        cursor = {"digest": _combined_digest(files), "files": files, "offset": 0,
                  "header_hash": header_hash, "size": size, "row_total": total,
                  "release_updated_at": max(updated) if updated else None}
        return AnalyticsBatch(rows=(), next_cursor=cursor, done=False)

    async def _later_unit(self, dataset, partition, cursor) -> AnalyticsBatch:
        files, offset, total = cursor.get("files"), cursor.get("offset"), cursor.get("row_total")
        if (not isinstance(files, list) or not files or not isinstance(offset, int) or offset < 0
                or not isinstance(total, int) or total < 0):
            raise RestartImport("invalid nflverse cursor; restart the job")
        for entry in files:
            try:
                ok = isinstance(entry, dict) and archive_path(dataset, partition, entry.get("digest")).is_file()
            except ValueError:
                ok = False  # not a valid archive reference
            if not ok:
                raise RestartImport("archived nflverse file missing; restart the job")
        if _combined_digest(files) != cursor["digest"]:
            raise RestartImport("nflverse cursor digest does not match its files; restart the job")
        size = int(settings.nflverse_unit_rows)
        rows = await asyncio.to_thread(_read_unit, dataset, partition, files, offset, size)
        new_offset = min(offset + len(rows), total)
        done = new_offset >= total or not rows
        return AnalyticsBatch(rows=tuple(rows), next_cursor={**cursor, "offset": new_offset}, done=done)
