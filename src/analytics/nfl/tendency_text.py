"""Pure selection and descriptive copy for observed team tendencies."""
from collections import Counter
import math

from src.analytics.nfl.takeaways import possessive, window_phrase

GROUP_LABELS = {'pace': 'volume and pace', 'calling': 'play calling',
                'passing': 'passing style', 'outcomes': 'outcomes and situational play'}


def raw_z(row):
    dist = row.get('league_distribution') or {}
    sd, avg, value = dist.get('sd'), row.get('league_avg'), row.get('value')
    if not sd or avg is None or value is None or row.get('status') != 'usable':
        return None
    z = (value - avg) / sd
    return z if math.isfinite(z) else None


def select_stands_out(rows):
    candidates = [(r, raw_z(r)) for r in rows]
    candidates = [(r, z) for r, z in candidates if z is not None and abs(z) >= 1]
    candidates.sort(key=lambda item: -abs(item[1]))
    groups, sides, picked = Counter(), Counter(), []
    for row, _ in candidates:
        if groups[row['group']] >= 2 or sides[row['side']] >= 2:
            continue
        picked.append(row['key'])
        groups[row['group']] += 1
        sides[row['side']] += 1
        if len(picked) == 3:
            break
    return picked


def format_value_text(value, fmt):
    if fmt == 'share':
        return f'{value * 100:.1f}%'
    if fmt == 'pts':
        return f'{value:+.1f} pts'
    suffix = {'sec1': ' s', 'yd': ' yd'}.get(fmt, '')
    return f'{value:.1f}{suffix}'


def format_gap_text(value, fmt):
    if fmt == 'share':
        return f'{value * 100:.1f} pts'
    if fmt == 'pts':
        return f'{value:.1f} pts'
    return format_value_text(value, fmt)


def t7(nickname, picked_rows, window_k=None, group_labels=GROUP_LABELS):
    win = window_phrase(window_k)
    counts = Counter(r['group'] for r in picked_rows)
    if not counts:
        return f'{nickname} sit close to the league average in how they play{win}.'
    group = max(counts, key=counts.get)  # stable insertion order resolves ties
    label = group_labels[group]
    if len(counts) == 1:
        return f'Most of what sets the {nickname} apart is in {label}{win}.'
    if counts[group] >= 2:
        return (f"The {possessive(nickname)} biggest difference from the league is in {label}: "
                f'{counts[group]} of their {len(picked_rows)} standouts{win}. Open it below.')
    return f'The {nickname} stand out in {len(counts)} different areas of how they play{win}.'


def t8(nickname, side, group, rows, window_k=None):
    eligible = [r for r in rows if raw_z(r) is not None]
    if not rows:
        return None
    pick = max(eligible, key=lambda r: abs(raw_z(r)), default=None)
    if pick is None or abs(raw_z(pick)) < 1 or not pick.get('delta'):
        return f'Close to the league average in all {len(rows)} {GROUP_LABELS[group]} measures.'
    value = format_value_text(pick['value'], pick['format'])
    gap = format_gap_text(abs(pick['delta']), pick['format'])
    relation = 'above' if pick['delta'] > 0 else 'below'
    who = nickname if side == 'offense' else f'Opponents against {nickname}'
    return (f"{who}: {pick['label'].lower()} is {value}, {gap} {relation} league average"
            f'{window_phrase(window_k)}.')
