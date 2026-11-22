"""Team tendency comparisons over pooled sums; no raw charting records leave this module."""
from __future__ import annotations

import math

from sqlalchemy import text

from src.analytics.nfl import queries as q
from src.analytics.nfl.catalog import CATALOG
from src.analytics.nfl.status import metric_season_status
from src.analytics.nfl.team_queries import (
    TEAM_METRICS, DIRECTION_TEXT, GROUP_OF, SOURCE_TEXT, FTN_SOURCE_TEXT,
    pooled_team, rank_of_values, season_spans,
)
from src.analytics.nfl.windows import normalise_window, normalise_season_type, standardise

TENDENCY_GROUPS = ('pace', 'calling', 'passing', 'outcomes')
TENDENCY_KEYS = tuple(k for k, e in CATALOG.items() if e.entity == 'team' and e.group in TENDENCY_GROUPS)


def build_rows(db, code, season, season_type, window, now):
    from src.analytics.metrics.nfl_advanced import DEFINITIONS
    st, window = normalise_season_type(season_type), normalise_window(window)
    pools = {side: pooled_team(db, season, st, side, window) for side in ('off', 'def')}
    rows, season_only = [], False
    for key in TENDENCY_KEYS:
        entry = CATALOG[key]
        if window not in entry.periods:
            season_only = True
            continue
        side, num, den = TEAM_METRICS[key]
        pool = {t: r for t, r in pools[side].items() if r[num] is not None and r[den]}
        # Never turn an unrebuilt season's NULL counter into an observed zero.
        if code not in pool:
            continue
        status = metric_season_status(db, key, season, st, now, has_value=True)
        if status not in ('usable', 'stale'):
            continue
        values = {t: r[num] / r[den] for t, r in pool.items()}
        avg = sum(r[num] for r in pool.values()) / sum(r[den] for r in pool.values())
        sd = math.sqrt(sum((v - avg) ** 2 for v in values.values()) / len(values))
        value, n = values[code], int(pool[code][den])
        delta = value - avg
        rank, rank_of = rank_of_values(values, entry.direction == 'lower_better')[code]
        ftn = entry.source_kind == 'ftn'
        rows.append({
            'key': key, 'label': entry.label, 'group': entry.group, 'side': GROUP_OF[side],
            'value': value, 'unit': entry.unit, 'format': entry.format, 'n': n,
            'n_unit': entry.n_unit[0 if n == 1 else 1], 'direction': entry.direction,
            'periods': list(entry.periods), 'league_avg': avg, 'delta': delta,
            'better': None if entry.direction == 'descriptive' else (delta < 0 if entry.direction == 'lower_better' else delta > 0),
            'z': standardise(value, avg, sd), 'rank': rank, 'rank_of': rank_of,
            'rank_order': 'highest_first' if entry.direction == 'descriptive' else 'best_first',
            'cohort_size': rank_of, 'cohort_unit': 'teams',
            'league_distribution': {'mean': avg, 'sd': sd, 'min': min(values.values()), 'max': max(values.values())},
            'definition': f'{DEFINITIONS[key]} {DIRECTION_TEXT[entry.direction]}',
            'cohort_text': f'vs {rank_of} teams with data', 'source': 'ftn' if ftn else 'pbp',
            'source_text': FTN_SOURCE_TEXT if ftn else SOURCE_TEXT, 'coverage_text': None,
            'status': status, 'source_as_of': q.asset_as_of(db, key, season),
        })
    return rows, season_only


def build_block(db, code, team, season, st, window, c, now):
    from src.analytics.nfl import tendency_text as copy
    rows, season_only = build_rows(db, code, season, st, window, now)
    usable = [r for r in rows if r['status'] == 'usable']
    keys = copy.select_stands_out(usable)
    by_key = {r['key']: r for r in usable}
    picked = [by_key[k] for k in keys]
    window_k = None if window == 'season' else min(c, 5 if window == 'l5' else 10)
    nickname = team['name']
    ftn_seasons = [r[0] for r in db.execute(text(
        'SELECT DISTINCT season FROM nflverse_team_game WHERE pa_d > 0 ORDER BY season'))]
    coverage = None
    if ftn_seasons:
        ftn_keys = [k for k in TENDENCY_KEYS if CATALOG[k].source_kind == 'ftn']
        coverage = {'first_season': min(ftn_seasons), 'last_season': max(ftn_seasons), 'keys': ftn_keys}
        for row in rows:
            if row['source'] == 'ftn':
                row['coverage_text'] = f"{row['label']} is available for {season_spans(ftn_seasons)}."
    t8 = {side: {group: copy.t8(nickname, side, group,
               [r for r in usable if r['side'] == side and r['group'] == group], window_k)
               for group in TENDENCY_GROUPS} for side in ('offense', 'defense')}
    return {'rows': rows, 'stands_out': keys, 'coverage': coverage, 'season_only_note': season_only,
            'takeaways': {'t7': copy.t7(nickname, picked, window_k), 't8': t8}}
