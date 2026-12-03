import { describe, expect, it } from 'vitest';
import { coverageBucket, coverageFixtureFor, coverageItem } from '../../../dev-fixtures/coverageFixtures';
import type { CoverageRushResponse } from '../../../api/nflAnalytics';
import {
  buildCoverageTabs,
  buildCoverageView,
  buildMatchupSentence,
  buildQbSeasonTotalLine,
  buildTabsNote,
  coverageSelectValue,
  buildUsageHeadline,
  otherKeysOf,
  resolveCoverageTab,
} from './coverageModel';

function withItems(items: ReturnType<typeof coverageItem>[]): CoverageRushResponse {
  const base = coverageFixtureFor('dense');
  const all = items.reduce((s, c) => s + c.dropbacks, 0);
  return {
    ...base,
    coverages: items.map((c) => ({ ...c, usage_share: all ? c.dropbacks / all : null })),
  };
}

describe('buildCoverageTabs', () => {
  const resp = coverageFixtureFor('dense');
  const tabs = buildCoverageTabs(resp);

  it('lists All, the top 3 shell coverages by dropbacks, then Other', () => {
    expect(tabs.map((t) => t.id)).toEqual(['all', 'cover-3', 'cover-1', 'cover-2', 'other']);
    expect(tabs[0].usageText).toBeNull();
    expect(tabs[0].label).toBe('All coverages');
    expect(tabs[1].usageText).toBe(`${Math.round(resp.coverages[0].usage_share! * 100)}%`);
    const other = resp.coverages.filter((c) => !['cover-3', 'cover-1', 'cover-2'].includes(c.key));
    const share = other.reduce((s, c) => s + c.usage_share!, 0);
    expect(tabs[4].usageText).toBe(`${Math.round(share * 100)}%`);
  });

  it('folds combo, prevent and blown into Other even when they are larger', () => {
    const r = withItems([
      coverageItem('combo', 'Combo', [10, 90, 30, 0], { man_zone: null }),
      coverageItem('prevent', 'Prevent', [10, 60, 30, 0], { man_zone: 'zone' }),
      coverageItem('cover-3', 'Cover 3', [1, 10, 5, 0], { man_zone: 'zone' }),
    ]);
    const t = buildCoverageTabs(r);
    expect(t.map((x) => x.id)).toEqual(['all', 'cover-3', 'other']);
    expect(otherKeysOf(r)).toEqual(['combo', 'prevent']);
  });

  it('appends man/zone only when the payload has it', () => {
    expect(tabs[1].label).toBe('Cover 3 (zone)');
    expect(tabs[2].label).toBe('Cover 1 (man)');
    const r = withItems([coverageItem('cover-0', 'Cover 0', [1, 5, 1, 0], { man_zone: null })]);
    expect(buildCoverageTabs(r)[1].label).toBe('Cover 0');
  });

  it('omits Other when nothing is outside the top 3, and handles fewer shells', () => {
    const r = withItems([
      coverageItem('cover-3', 'Cover 3', [1, 10, 5, 0]),
      coverageItem('cover-1', 'Cover 1', [1, 10, 5, 0]),
    ]);
    expect(buildCoverageTabs(r).map((t) => t.id)).toEqual(['all', 'cover-1', 'cover-3']);
    expect(buildCoverageTabs(undefined)).toEqual([]);
  });

  it('top 3 plus Other usage sums to 1', () => {
    const sum = tabs.slice(1).reduce((s, t) => s + (t.usageShare ?? 0), 0);
    expect(Math.abs(sum - 1)).toBeLessThan(1e-9);
  });
});

describe('resolveCoverageTab', () => {
  const tabs = buildCoverageTabs(coverageFixtureFor('dense'));
  it('resolves positional, key, unknown and other', () => {
    expect(resolveCoverageTab('top2', tabs)).toBe('cover-1');
    expect(resolveCoverageTab('cover-2', tabs)).toBe('cover-2');
    expect(resolveCoverageTab('nope', tabs)).toBe('all');
    expect(resolveCoverageTab('', tabs)).toBe('all');
    expect(resolveCoverageTab('other', tabs)).toBe('other');
    const noOther = tabs.filter((t) => t.id !== 'other');
    expect(resolveCoverageTab('other', noOther)).toBe('all');
    expect(resolveCoverageTab('top3', noOther.slice(0, 2))).toBe('all');
  });
});

describe('coverageSelectValue', () => {
  it('shows the served season, including after a fallback, and total for the pooled scope', () => {
    expect(coverageSelectValue(resp([cover1()], { scope: 'season', season: 2025, fell_back: true, requested_season: 2031 }))).toBe(2025);
    expect(coverageSelectValue(resp([cover1()], { scope: 'season', season: 2024 }))).toBe(2024);
    expect(coverageSelectValue(resp([cover1()], { scope: 'total', season: 2025 }))).toBe('total');
  });
});

describe('buildTabsNote', () => {
  it('says shares are of labelled dropbacks and names the unlabelled count', () => {
    const r = resp([cover1()], { unlabelled_dropbacks: 22 });
    expect(buildTabsNote(r)).toBe(
      'Tab percentages are shares of labelled dropbacks. 22 dropbacks without a coverage label are not included.',
    );
    expect(buildTabsNote(resp([cover1()], { unlabelled_dropbacks: 0 }))).toBe(
      'Tab percentages are shares of labelled dropbacks.',
    );
    expect(buildTabsNote(undefined)).toBeNull();
  });
});

describe('buildUsageHeadline', () => {
  it('writes the defense and offense sentences', () => {
    const only = withItems([
      coverageItem('cover-1', 'Cover 1', [0, 54, 46, 0], { man_zone: 'man' }),
      coverageItem('combo', 'Combo', [0, 130, 127, 0], { man_zone: null }),
    ]);
    expect(buildUsageHeadline(only, 'KC', 'defense')).toBe(
      'KC plays Cover 1 on 28% of labelled dropbacks and sends 5 or more on 46% of rusher-charted dropbacks.',
    );
    expect(buildUsageHeadline(only, 'KC', 'offense')).toBe(
      'KC faced Cover 1 on 28% of labelled dropbacks and saw 5 or more on 46% of rusher-charted dropbacks.',
    );
  });
  it('is null without coverages or rusher counts', () => {
    expect(buildUsageHeadline(coverageFixtureFor('empty'), 'KC', 'defense')).toBeNull();
    const r = withItems([coverageItem('cover-1', 'Cover 1', [0, 0, 0, 20])]);
    expect(buildUsageHeadline(r, 'KC', 'defense')).toBeNull();
  });
});

// ---- Task 2 ----
const b = coverageBucket;
const SMALL_NOTE = 'Fewer than 30 dropbacks. This is a stability flag, not a significance test.';
/** Cover 1: 4 rushers 100 dropbacks (80 att, 40 comp), 5+ 60 dropbacks (50 att, 40 comp). */
function cover1(over: Partial<ReturnType<typeof coverageItem>> = {}) {
  const base = coverageItem('cover-1', 'Cover 1', [10, 100, 60, 5], { man_zone: 'man' });
  return {
    ...base,
    buckets: [
      b('3_or_fewer', 10),
      b('4', 100, 80, 40, 4, 2, 0.12),
      b('5_plus', 60, 50, 40, 6, 1, -0.05),
      b('not_charted', 5),
    ],
    league_buckets: [
      b('3_or_fewer', 100),
      b('4', 1000, 800, 480, 40, 20, 0.05),
      b('5_plus', 600, 500, 290, 30, 10, 0.0),
      b('not_charted', 50),
    ],
    ...over,
  };
}
function resp(items: ReturnType<typeof coverageItem>[], over: Partial<CoverageRushResponse> = {}) {
  return { ...coverageFixtureFor('dense'), coverages: items, ...over };
}
const OPTS = { subjectLabel: 'KC' };

function ready(r: CoverageRushResponse, tab: string, opts: { subjectLabel: string; otherKeys?: string[]} = OPTS) {
  const v = buildCoverageView(r, tab, opts);
  if (v.kind !== 'ready') throw new Error(`expected ready, got ${v.kind}`);
  return v;
}

describe('buildCoverageView panels', () => {
  const v = ready(resp([cover1()]), 'cover-1');

  it('computes completion over attempts with text-signed league difference', () => {
    expect(v.four.rate).toBeCloseTo(0.5, 9);
    expect(v.four.rateText).toBe('50.0%');
    expect(v.four.attemptsText).toBe('40 of 80 attempts');
    expect(v.four.sacksText).toBe('4 sacks · 4.0% of dropbacks');
    expect(v.four.interceptionsText).toBe('2 interceptions · 2.0% of dropbacks');
    expect(v.four.leagueRateText).toBe('60.0%');
    expect(v.four.vsLeague).toBe('▼ -10.0 pts vs league');
    expect(v.four.epaText).toBe('EPA/dropback +0.12');
    expect(v.fivePlus.rateText).toBe('80.0%');
    expect(v.fivePlus.vsLeague).toBe('▲ +22.0 pts vs league');
    expect(v.fivePlus.epaText).toBe('EPA/dropback -0.05');
    expect(v.four.dropbacks).toBe(100);
  });

  it('uses zero-difference text without an arrow', () => {
    const item = cover1({
      league_buckets: [b('3_or_fewer', 1), b('4', 10, 80, 40), b('5_plus', 10, 50, 25), b('not_charted', 1)],
    });
    expect(ready(resp([item]), 'cover-1').four.vsLeague).toBe('0.0 pts vs league');
  });

  it('count captions and titles', () => {
    expect(v.four.countLine).toBe('7 in coverage');
    expect(v.fivePlus.countLine).toBe('6 in coverage');
    expect(v.four.titleText).toBe('4 rushers');
    expect(v.fivePlus.titleText).toBe('5 or more rushers');
  });

  it('null values stay null, never 0', () => {
    const item = cover1({
      buckets: [b('3_or_fewer', 10), b('4', 100, null, null, null, null, null), b('5_plus', 60), b('not_charted', 5)],
    });
    const n = ready(resp([item]), 'cover-1');
    expect(n.four.rateText).toBeNull();
    expect(n.four.sacksText).toBeNull();
    expect(n.four.interceptionsText).toBeNull();
    expect(n.four.epaText).toBeNull();
    expect(n.four.vsLeague).toBeNull();
    expect(n.headline).toBeNull();
  });

  it('flags small samples without hiding or swapping values', () => {
    const item = cover1({
      buckets: [b('3_or_fewer', 0), b('4', 12, 10, 5), b('5_plus', 60, 50, 40), b('not_charted', 0)],
    });
    const s = ready(resp([item]), 'cover-1');
    expect(s.four.small).toBe(true);
    expect(s.four.rateText).toBe('50.0%');
    expect(s.four.leagueRateText).toBe('60.0%');
    expect(s.fivePlus.small).toBe(false);
    expect(s.smallSampleFootnote).toBe(SMALL_NOTE);
    expect(v.smallSampleFootnote).toBeNull();
  });

  it('headline is 5+ minus 4 with arrow and sign, plus small-sample note', () => {
    expect(v.headline?.text).toBe('5 or more vs 4 rushers: ▲ +30.0 pts');
    expect(v.headline?.small).toBe(false);
    const item = cover1({
      buckets: [b('3_or_fewer', 0), b('4', 12, 10, 8), b('5_plus', 60, 50, 25), b('not_charted', 0)],
    });
    const s = ready(resp([item]), 'cover-1');
    expect(s.headline?.text).toBe('5 or more vs 4 rushers: ▼ -30.0 pts');
    expect(s.headline?.small).toBe(true);
    expect(s.headline?.note).toBe('Difference uses a small sample: 60 and 12 dropbacks.');
  });

  it('footnote, hash, disclaimer and mix note', () => {
    expect(v.notShownFootnote).toBe('Not shown: 10 dropbacks with 3 or fewer rushers, 5 dropbacks with no rusher count.');
    expect(v.disclaimer).toBe('Observed splits. They do not show why the rates differ.');
    expect(v.hash.charted).toBe(false);
    expect(typeof v.ballLateral).toBe('number');
    expect(v.ftn).toBe(true);
    expect(v.mixNote).toBeNull();
    const mixed = ready(resp([cover1({ man_dropbacks: 62, zone_dropbacks: 38 })]), 'cover-1');
    expect(mixed.mixNote).toBe('Man on 62% and zone on 38% of these dropbacks.');
    const none = ready(
      resp([cover1({ buckets: [b('3_or_fewer', 0), b('4', 100, 80, 40), b('5_plus', 60, 50, 40), b('not_charted', 0)] })]),
      'cover-1',
    );
    expect(none.notShownFootnote).toBeNull();
  });
});

describe('not charted cells', () => {
  it('shows not charted, never 0', () => {
    const item = { ...coverageItem('cover-1', 'Cover 1', [0, 0, 0, 12]), charted_dropbacks: 0 };
    const vw = ready(resp([item]), 'cover-1');
    for (const p of [vw.four, vw.fivePlus]) {
      expect(p.notCharted).toBe(true);
      expect(p.rateText).toBeNull();
      expect(p.sacks).toBeNull();
      expect(p.notChartedText).toBe('not charted');
      expect(p.small).toBe(false);
    }
    expect(vw.headline).toBeNull();
  });

  it('Other made only of uncharted coverages is not charted', () => {
    const unch = { ...coverageItem('combo', 'Combo', [0, 0, 0, 9], { man_zone: null }), charted_dropbacks: 0 };
    const r = resp([
      coverageItem('cover-3', 'Cover 3', [1, 50, 20, 0]),
      coverageItem('cover-1', 'Cover 1', [1, 50, 20, 0]),
      coverageItem('cover-2', 'Cover 2', [1, 50, 20, 0]),
      coverageItem('cover-4', 'Cover 4', [1, 50, 20, 0]),
      unch,
    ]);
    const o = ready(r, 'other', { subjectLabel: 'KC', otherKeys: ['combo'] });
    expect(o.four.notCharted).toBe(true);
  });
});

describe('Other tab', () => {
  const r = coverageFixtureFor('dense');
  const o = ready(r, 'other');
  it('combines non-top-3 coverages bucket by bucket', () => {
    const members = r.coverages.filter((c) => otherKeysOf(r).includes(c.key));
    const sum = (k: '4' | '5_plus') =>
      members.reduce((s, c) => s + (c.buckets.find((x) => x.key === k)!.dropbacks ?? 0), 0);
    expect(o.isOther).toBe(true);
    expect(o.four.dropbacks).toBe(sum('4'));
    expect(o.fivePlus.dropbacks).toBe(sum('5_plus'));
    expect(o.mixNote).toBeNull();
    expect(o.coverageLabel).toBe('Other');
  });
  it('lists members with one-decimal usage', () => {
    expect(o.otherList).toMatch(/^Cover 4 \d+\.\d% of labelled dropbacks · 2-Man \d+\.\d% of labelled dropbacks · Combo \d+\.\d% of labelled dropbacks · Prevent \d+\.\d% of labelled dropbacks$/);
    const explicit = ready(r, 'other', { subjectLabel: 'KC', otherKeys: ['combo'] });
    expect(explicit.otherList).toMatch(/^Combo \d+\.\d% of labelled dropbacks$/);
  });
});

describe('states and notes', () => {
  it('not charted and unavailable', () => {
    expect(buildCoverageView(coverageFixtureFor('not_charted'), 'all', OPTS)).toEqual({
      kind: 'not_charted',
      message: 'Coverage labels are charted from 2018.',
    });
    expect(buildCoverageView(coverageFixtureFor('unavailable'), 'all', OPTS)).toEqual({
      kind: 'unavailable',
      message: 'KC has no coverage split charted for 2021.',
    });
  });
  it('empty for a coverage the subject never played', () => {
    expect(buildCoverageView(resp([cover1()]), 'cover-0', OPTS)).toEqual({
      kind: 'empty',
      message: 'No Cover 0 dropbacks for KC in 2025.',
    });
  });
  it('fallback, unlabelled, total and source notes', () => {
    const f = ready(coverageFixtureFor('fallback'), 'cover-3');
    expect(f.fallbackNote).toBe("Coverage for 2026 isn't published yet. Showing last completed season (2025).");
    expect(f.unlabelledNote).toBe('22 dropbacks without a coverage label.');
    expect(f.seasonLabel).toBe('2025');
    const t = ready(coverageFixtureFor('total'), 'cover-3');
    expect(t.seasonLabel).toBe('Total 2018-2025');
    expect(t.sourceNote?.startsWith('Total 2018-2025 pools all charted seasons.')).toBe(true);
    expect(t.sourceNote).toContain('Combined across charted seasons 2018 to 2025.');
    const s = ready(resp([cover1()], { source_note: 'NGS to FTN.', unlabelled_dropbacks: 0 }), 'cover-1');
    expect(s.sourceNote).toBe('NGS to FTN.');
    expect(s.fallbackNote).toBeNull();
    expect(s.unlabelledNote).toBeNull();
  });
});

describe('buildMatchupSentence', () => {
  const defense = resp([cover1()]);
  const offItem = cover1({
    buckets: [b('3_or_fewer', 0), b('4', 20, 18, 10), b('5_plus', 48, 48, 34), b('not_charted', 0)],
  });
  const offense = resp([offItem], { subject: { kind: 'qb', key: '4000' } });
  it('reads the offense side of the defense most-used cell, with small flag', () => {
    const s = buildMatchupSentence({ defense, offense, defenseLabel: 'KC', subjectLabel: 'Burrow' });
    expect(s).toBe(
      "KC's most-used look (Cover 1 with 4 rushers) is where Burrow has completed 55.6% vs a 60.0% league rate, over 18 attempts. Small sample.",
    );
  });
  it('uses 5 or more wording when that cell leads, no small flag when large', () => {
    const d = resp([
      cover1({ buckets: [b('3_or_fewer', 0), b('4', 10, 8, 4), b('5_plus', 90, 80, 40), b('not_charted', 0)] }),
    ]);
    const o = resp([
      cover1({ buckets: [b('3_or_fewer', 0), b('4', 10), b('5_plus', 60, 48, 34), b('not_charted', 0)] }),
    ]);
    const s = buildMatchupSentence({ defense: d, offense: o, defenseLabel: 'KC', subjectLabel: 'Burrow' });
    expect(s).toBe(
      "KC's most-used look (Cover 1 with 5 or more rushers) is where Burrow has completed 70.8% vs a 58.0% league rate, over 48 attempts.",
    );
    expect(s).not.toMatch(/\b(will|because|causes|forces|leads to)\b/);
  });
  it('is null when the offense lacks the cell or attempts', () => {
    expect(buildMatchupSentence({ defense, offense: resp([]), defenseLabel: 'KC', subjectLabel: 'Burrow' })).toBeNull();
    const zero = resp([cover1({ buckets: [b('3_or_fewer', 0), b('4', 20, 0, 0), b('5_plus', 0, 0, 0), b('not_charted', 0)] })]);
    expect(buildMatchupSentence({ defense, offense: zero, defenseLabel: 'KC', subjectLabel: 'Burrow' })).toBeNull();
  });
});

describe('buildQbSeasonTotalLine', () => {
  const qb = resp([cover1()], {
    subject: { kind: 'qb', key: '4000' },
    total: { dropbacks: 612, attempts: 500, completions: 331, sacks: 41, interceptions: 8, epa_sum: 10 },
    league_total: { dropbacks: 9000, attempts: 7000, completions: 4340, sacks: 500, interceptions: 150, epa_sum: 1 },
  });
  it('writes the season total line', () => {
    expect(buildQbSeasonTotalLine(qb, 'Burrow')).toBe(
      'Burrow season total (2025): 66.2% completions, 41 sacks, 8 interceptions, 612 dropbacks. League 62.0%.',
    );
  });
  it('uses the range for Total and is null with no attempts', () => {
    const t = buildQbSeasonTotalLine({ ...qb, scope: 'total', season_range: { from: 2018, to: 2025 } }, 'Burrow');
    expect(t).toContain('Burrow season total (2018-2025):');
    expect(buildQbSeasonTotalLine({ ...qb, total: { ...qb.total, attempts: 0 } }, 'Burrow')).toBeNull();
  });
});
