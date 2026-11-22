"""LEGACY / SQLite only. Unsupported on PostgreSQL. Kept for reference and for
inspecting the pre-migration SQLite backup.

Back up the configured SQLite DB outside OneDrive without migrating the source.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.nflverse.reimport_tools import backup_database, sqlite_path_from_url


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, help='Source SQLite file (default: configured DATABASE_URL)')
    parser.add_argument('--dest', type=Path, help='New backup file outside OneDrive')
    args = parser.parse_args()
    try:
        source = args.db
        if source is None:
            from src.config.settings import settings
            source = sqlite_path_from_url(settings.database_url)
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / '.local' / 'share')
        dest = args.dest or base / 'nfl-live' / 'backups' / f'nfl-live-{datetime.now():%Y%m%d-%H%M%S}.db'
        dest.parent.mkdir(parents=True, exist_ok=True)
        report = backup_database(source, dest)
        print(f"Backup: {report['dest']}\nBytes: {report['bytes']}\nintegrity ok; matching table counts:")
        for table, count in report['tables'].items():
            print(f'  {table}: {count}')
        return 0
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f'Backup failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
