"""SQLite backup and read-only checks for the Phase 12.1 season refresh.

No application engine or session is imported: these tools cannot trigger migrations.
The source always opens with mode=ro. Counter NULLs mean a season has not been rebuilt.
SQLite-file tooling kept for the pre-migration backup; not used by the running app.
"""
from __future__ import annotations

from pathlib import Path
from contextlib import closing
import shutil
import sqlite3

RESERVE_BYTES = 300 * 1024 * 1024
BANDS = {'pass_rate': (.58, .62), 'third_down_rate': (.38, .42),
         'plays_per_game': (58, 62), 'sack_rate': (.06, .075), 'red_zone_td_rate': (.55, .62)}
_ASSET_COUNT_SQL = {
    'pbp': 'SELECT COUNT(*) FROM nflverse_plays WHERE season = ?',
    'stats': 'SELECT COUNT(*) FROM nflverse_player_stats WHERE season = ?',
}


def sqlite_path_from_url(url: str) -> Path:
    prefix = 'sqlite:///'
    if not url.startswith(prefix) or url[len(prefix):] in ('', ':memory:'):
        raise ValueError('A file-backed sqlite:/// database URL is required.')
    path = url[len(prefix):]
    if '?' in path or '#' in path:
        raise ValueError('SQLite URL query strings are not supported by this tool.')
    return Path(path)


def _readonly(path: Path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)


def _check_integrity(connection):
    if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
        raise RuntimeError('Backup integrity check failed.')


def _counts(connection):
    names = [r[0] for r in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND (name LIKE 'nflverse!_%' ESCAPE '!' OR name IN ('users', 'predictions', 'games')) "
        "ORDER BY name")]
    # Identifiers originate in sqlite_master and are quoted, never taken from CLI input.
    return {name: connection.execute('SELECT COUNT(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0]
            for name in names}


def backup_database(src, dest):
    src, dest = Path(src).resolve(), Path(dest)
    resolved = dest.resolve()
    if src == resolved:
        raise ValueError('Backup destination must differ from the source.')
    if 'onedrive' in str(resolved).lower() or 'onedrive' in str(dest.parent.resolve()).lower():
        raise ValueError('Backup destination must be outside OneDrive.')
    if dest.exists():
        raise FileExistsError(f'Backup destination already exists: {dest}')
    if shutil.disk_usage(dest.parent).free < src.stat().st_size + RESERVE_BYTES:
        raise RuntimeError('Insufficient free space: database size plus 300 MB is required.')
    # Exclusive creation protects an existing file even if another process creates it now.
    with dest.open('xb'):
        pass
    try:
        with closing(_readonly(src)) as source, closing(sqlite3.connect(dest)) as copy:
            source.backup(copy)
            _check_integrity(copy)
            counts = _counts(source)
            if _counts(copy) != counts:
                raise RuntimeError('Backup table counts do not match the source.')
        return {'dest': str(resolved), 'bytes': dest.stat().st_size, 'tables': counts}
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def verify_reimport(db_path):
    with closing(_readonly(Path(db_path))) as db:
        seasons = {int(s): {'rows': n, 'pending': bool(pending)} for s, n, pending in db.execute(
            'SELECT season, COUNT(*), MAX(pass_att IS NULL OR rz_trips IS NULL OR g4_n IS NULL '
            'OR pace_n IS NULL) FROM nflverse_team_game GROUP BY season ORDER BY season')}
        assets = db.execute("SELECT dataset, partition, sha256, row_count FROM nflverse_assets "
                            "WHERE dataset IN ('pbp', 'stats') ORDER BY dataset, partition").fetchall()
        pending = sum(digest is None for _, _, digest, _ in assets)
        mismatches = []
        for dataset, part, _, count in assets:
            try:
                season = int(part)
            except (ValueError, TypeError):
                mismatches.append(f'{dataset}:{part}')
                continue
            real = db.execute(_ASSET_COUNT_SQL[dataset], (season,)).fetchone()[0]
            if count is None or count != real:
                mismatches.append(f'{dataset}:{part}')
        filled = [season for season, r in seasons.items() if not r['pending']]
        bands = {}
        if filled:
            totals = db.execute(
                'SELECT SUM(dropbacks), SUM(plays), SUM(t3_conv), SUM(t3_att), COUNT(*), '
                'SUM(sacks), SUM(sack_d), SUM(rz_td), SUM(rz_trips) '
                "FROM nflverse_team_game WHERE season = ? AND side = 'off'", (max(filled),)).fetchone()
            dropbacks, plays, conv, attempts, games, sacks, sack_d, td, trips = totals
            pairs = ((dropbacks, plays), (conv, attempts), (plays, games), (sacks, sack_d), (td, trips))
            for (name, (low, high)), (num, den) in zip(BANDS.items(), pairs):
                value = num / den if num is not None and den else None
                bands[name] = {'value': value, 'low': low, 'high': high,
                               'ok': value is not None and low <= value <= high}
        ok = bool(seasons) and not any(r['pending'] for r in seasons.values()) and pending == 0
        ok = ok and not mismatches and len(bands) == len(BANDS) and all(b['ok'] for b in bands.values())
        return {'seasons': seasons, 'assets_pending': pending, 'row_count_mismatches': mismatches,
                'bands': bands, 'ok': ok}
