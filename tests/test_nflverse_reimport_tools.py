"""Backup and re-import verification operate only on disposable file databases."""
import hashlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from src.models import Base, NflverseAsset, NflverseTeamGame, NflversePlay, NflversePlayerStat
from src.nflverse import reimport_tools as tools
from tests._pgdb import session_factory


@pytest.fixture
def source(tmp_path):
    # These retained legacy tools use sqlite3 backup/mode=ro on an actual file.
    # This is the deliberate SQLite schema exception documented in plan 08.
    engine = create_engine("sqlite:///" + str(tmp_path / "race.db").replace("\\", "/"))
    Base.metadata.create_all(engine)
    with session_factory(engine)() as db:
        db.add(NflverseTeamGame(game_id='G', team='KC', side='off', season=2025,
            season_type='REG', plays=60, dropbacks=36, pass_att=34, rz_trips=10,
            rz_td=6, g4_n=3, pace_n=59, sacks=2, sack_d=30, t3_conv=4, t3_att=10))
        db.add(NflversePlay(game_id='G', play_id=1, season=2025, season_type='REG'))
        db.add(NflversePlayerStat(gsis_id='P', season=2025, season_type='REG', week=1))
        for dataset in ('pbp', 'stats'):
            db.add(NflverseAsset(dataset=dataset, partition='2025', sha256='a', row_count=1))
        db.commit()
    engine.dispose()
    return tmp_path / 'race.db'


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def change(path, statement):
    with sqlite3.connect(path) as db:
        db.execute(statement)


def test_sqlite_path_from_url():
    assert tools.sqlite_path_from_url('sqlite:///./nfl-live.db') == Path('./nfl-live.db')
    assert str(tools.sqlite_path_from_url('sqlite:///C:/data/nfl-live.db')).replace('\\', '/') == 'C:/data/nfl-live.db'
    with pytest.raises(ValueError):
        tools.sqlite_path_from_url('postgresql://server/db')
    with pytest.raises(ValueError):
        tools.sqlite_path_from_url('sqlite:///:memory:')


def test_backup_valid_copy_counts_and_source_unchanged(source):
    before = fingerprint(source)
    dest = source.with_name('copy.db')
    report = tools.backup_database(source, dest)
    assert report['dest'] == str(dest.resolve()) and report['bytes'] > 0
    assert report['tables']['nflverse_team_game'] == 1
    with sqlite3.connect(dest) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert fingerprint(source) == before


def test_existing_destination_and_same_source_refused(source):
    dest = source.with_name('copy.db')
    dest.write_bytes(b'keep')
    with pytest.raises(FileExistsError):
        tools.backup_database(source, dest)
    assert dest.read_bytes() == b'keep'
    with pytest.raises(ValueError):
        tools.backup_database(source, source)


def test_onedrive_destination_refused(source):
    with pytest.raises(ValueError, match='OneDrive'):
        tools.backup_database(source, source.parent / 'OneDrive' / 'copy.db')


def test_resolved_junction_into_onedrive_refused(source, monkeypatch):
    dest = source.with_name('linked.db')
    resolve = Path.resolve
    def resolved(path, *args, **kwargs):
        if path == dest:
            return source.parent / 'OneDrive' / 'linked.db'
        return resolve(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'resolve', resolved)
    with pytest.raises(ValueError, match='OneDrive'):
        tools.backup_database(source, dest)


def test_insufficient_disk_refused(source, monkeypatch):
    monkeypatch.setattr(tools.shutil, 'disk_usage', lambda _: SimpleNamespace(free=1))
    dest = source.with_name('copy.db')
    with pytest.raises(RuntimeError, match='space'):
        tools.backup_database(source, dest)
    assert not dest.exists()


def test_partial_copy_removed_on_integrity_failure(source, monkeypatch):
    def fail(_):
        raise RuntimeError('integrity failed')
    monkeypatch.setattr(tools, '_check_integrity', fail)
    dest = source.with_name('copy.db')
    with pytest.raises(RuntimeError, match='integrity'):
        tools.backup_database(source, dest)
    assert not dest.exists()


def test_verify_filled_season_in_bands_and_no_writes(source):
    before = fingerprint(source)
    report = tools.verify_reimport(source)
    assert report['ok'] and report['assets_pending'] == 0
    assert report['seasons'][2025] == {'rows': 1, 'pending': False}
    assert all(v['ok'] for v in report['bands'].values())
    assert fingerprint(source) == before


def test_verify_pending_null_counters(source):
    change(source, 'UPDATE nflverse_team_game SET pace_n = NULL')
    report = tools.verify_reimport(source)
    assert report['seasons'][2025]['pending'] and not report['ok']


def test_verify_out_of_band(source):
    change(source, 'UPDATE nflverse_team_game SET dropbacks = 50')
    report = tools.verify_reimport(source)
    assert not report['bands']['pass_rate']['ok'] and not report['ok']


def test_verify_asset_count_mismatch(source):
    change(source, "UPDATE nflverse_assets SET row_count = 2 WHERE dataset = 'stats'")
    report = tools.verify_reimport(source)
    assert report['row_count_mismatches'] == ['stats:2025'] and not report['ok']


def test_verify_pending_assets(source):
    change(source, "UPDATE nflverse_assets SET sha256 = NULL WHERE dataset = 'pbp'")
    report = tools.verify_reimport(source)
    assert report['assets_pending'] == 1 and not report['ok']
