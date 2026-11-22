"""LEGACY / SQLite only. Unsupported on PostgreSQL. Kept for reference and for
inspecting the pre-migration SQLite backup.

Read-only verification of pending tendency seasons, asset counts and league bands.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.nflverse.reimport_tools import sqlite_path_from_url, verify_reimport


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, help='SQLite file (default: configured DATABASE_URL)')
    args = parser.parse_args()
    try:
        source = args.db
        if source is None:
            from src.config.settings import settings
            source = sqlite_path_from_url(settings.database_url)
        report = verify_reimport(source)
        print('Season  Rows  Counters')
        for season, row in report['seasons'].items():
            print(f"{season}  {row['rows']:6d}  {'PENDING' if row['pending'] else 'filled'}")
        print(f"Pending pbp/stats assets: {report['assets_pending']}")
        print('Row-count mismatches: ' + (', '.join(report['row_count_mismatches']) or 'none'))
        print('Band                     Value        Range          Result')
        for name, band in report['bands'].items():
            value = 'missing' if band['value'] is None else f"{band['value']:.4f}"
            print(f"{name:24s} {value:10s} {band['low']:.3f}-{band['high']:.3f}  {'PASS' if band['ok'] else 'WARN'}")
        if not report['bands']:
            print('WARN: no fully rebuilt season available for sanity bands.')
        if report['assets_pending'] == 0 and any(r['pending'] for r in report['seasons'].values()):
            print('WARN: seasons are PENDING but no pbp/stats asset is queued, so nothing will '
                  'fill them. Restart the app once (init_db re-queues seasons missing 12.1 '
                  'inputs), then enqueue the check.')
        print('PASS: re-import verified' if report['ok'] else 'WARN: re-import needs attention')
        return 0 if report['ok'] else 1
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f'Verification failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
