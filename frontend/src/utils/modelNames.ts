/**
 * Human-readable model names and plain-language summaries for public & analyst UI.
 * Keeps raw internal model_key / lab_<hash> identifiers out of headlines.
 */

const KNOWN_NAMES: Record<string, { name: string; summary: string }> = {
  nfl_gw_logit_perf: {
    name: 'NFL Win Probability',
    summary: 'Team efficiency, opponent-adjusted ratings, rest & home field',
  },
  nfl_gw_logit_wx_perf: {
    name: 'NFL Win Probability (Weather)',
    summary: 'Team efficiency, rest, home field & kickoff weather forecast',
  },
  nfl_gw_matchup_perf: {
    name: 'NFL Matchup Power',
    summary: 'Opponent-adjusted passing & rushing EPA unit ratings',
  },
  nfl_gw_blended: {
    name: 'NFL Market Blend',
    summary: 'Win probability model blended with the opening sportsbook line',
  },
  nba_gw_logit_perf: {
    name: 'NBA Win Probability',
    summary: 'Elo, net rating, recent form, rest differential & back-to-backs',
  },
};

const TARGET_LABEL: Record<string, string> = {
  home_win: 'Win Probability',
  home_margin: 'Spread Projection',
  total_points: 'Point Total',
  player_stat: 'Player Projection',
};

export function humanModelName(
  modelKey: string,
  fallback?: string | null,
  sport?: string | null,
  target?: string | null,
): string {
  const known = KNOWN_NAMES[modelKey];
  if (known) return known.name;
  if (fallback && KNOWN_NAMES[fallback]) return KNOWN_NAMES[fallback].name;

  if (modelKey.startsWith('lab_') && sport && target) {
    const s = sport.toUpperCase();
    const t = TARGET_LABEL[target] ?? target.replace(/_/g, ' ');
    return `${s} ${t}`;
  }
  if (fallback && !fallback.startsWith('lab_')) {
    if (/matchup ratings/i.test(fallback)) return 'NFL Matchup Power';
    if (/logistic win model \(weather/i.test(fallback)) return 'NFL Win Probability (Weather)';
    if (/logistic win model/i.test(fallback) && !/nba/i.test(fallback)) return 'NFL Win Probability';
    if (/nba logistic win model/i.test(fallback)) return 'NBA Win Probability';
    if (/blended with opening line/i.test(fallback)) return 'NFL Market Blend';
    return fallback;
  }
  if (sport && target) {
    return `${sport.toUpperCase()} ${TARGET_LABEL[target] ?? target}`;
  }
  return modelKey;
}

export function humanModelSummary(modelKey: string, fallback?: string | null): string {
  if (KNOWN_NAMES[modelKey]) return KNOWN_NAMES[modelKey].summary;
  if (fallback) return fallback;
  return 'Walk-forward evaluated sports prediction model';
}
