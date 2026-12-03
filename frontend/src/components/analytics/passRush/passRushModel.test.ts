import { describe, it, expect } from 'vitest';
import {
  buildPassRushView,
  completionRate,
  formatPts,
  SMALL_SAMPLE_DROPBACKS,
  FTN_FIRST_SEASON,
  type PassRushView,
} from './passRushModel';
import * as fx from '../../../dev-fixtures/passRushFixtures';

const team = { subjectLabel: 'KC', kind: 'defense' as const };
const ready = (v: PassRushView) => {
  if (v.kind !== 'ready') throw new Error(`expected ready, got ${v.kind}`);
  return v;
};

describe('passRushModel', () => {
  it('constants', () => {
    expect(SMALL_SAMPLE_DROPBACKS).toBe(30);
    expect(FTN_FIRST_SEASON).toBe(2022);
  });

  it('1: completion rate uses attempts, not dropbacks', () => {
    expect(completionRate(fx.bucket('4', 210, 176, 114))).toBeCloseTo(114 / 176, 6);
    expect(completionRate(fx.bucket('4', 210, null, 114))).toBeNull();
    expect(completionRate(fx.bucket('4', 210, 0, 0))).toBeNull();
  });

  it('2: formatPts', () => {
    expect(formatPts(-0.235)).toBe('-23.5 pts');
    expect(formatPts(0.052)).toBe('+5.2 pts');
    expect(formatPts(0)).toBe('0.0 pts');
    expect(formatPts(0.0004)).toBe('0.0 pts');
    expect(formatPts(-0.0004)).toBe('0.0 pts');
    expect(formatPts(null)).toBeNull();
  });

  it('3: headline and vs league', () => {
    const v = ready(buildPassRushView(fx.fixtureReady, team));
    expect(v.four.rateText).toBe('64.8%');
    expect(v.fivePlus.rateText).toBe('41.3%');
    expect(v.headline?.pts).toBe('-23.5 pts');
    expect(v.headline?.label).toBe('5+ vs 4 rushers');
    expect(v.headline?.text).toBe('5+ vs 4 rushers: -23.5 pts');
    expect(v.four.vsLeaguePts).toBe('+3.8 pts');
    expect(v.fivePlus.vsLeaguePts).toBe('-14.7 pts');
    expect(v.four.titleText).toBe('4 rushers');
    expect(v.fivePlus.titleText).toBe('5 or more rushers');
  });

  it('4a: sparse and dense fixtures', () => {
    const s = ready(buildPassRushView(fx.fixtureSparse, team));
    expect(s.four.small).toBe(true);
    expect(s.fivePlus.small).toBe(true);
    expect(s.headline).not.toBeNull();
    expect(s.headline?.note).toBe('Difference uses a small sample: 7 and 12 dropbacks.');
    const d = ready(buildPassRushView(fx.fixtureDense, team));
    expect(d.four.small).toBe(false);
    expect(d.fivePlus.small).toBe(false);
    expect(d.headline?.small).toBe(false);
    expect(d.smallSampleFootnote).toBeNull();
    expect(fx.passRushFixtureFor('empty')).toBe(fx.fixtureEmpty);
    expect(fx.passRushFixtureFor('sparse')).toBe(fx.fixtureSparse);
    expect(fx.passRushFixtureFor('dense')).toBe(fx.fixtureDense);
  });

  it('4: small sample threshold is 30', () => {
    const v = ready(buildPassRushView(fx.fixtureSmallSample, team));
    expect(v.four.dropbacks).toBe(29);
    expect(v.four.small).toBe(true);
    expect(v.fivePlus.small).toBe(false);
    expect(v.headline?.small).toBe(true);
    expect(v.headline?.note).toBe('Difference uses a small sample: 92 and 29 dropbacks.');
    expect(v.smallSampleFootnote).toBe(
      'Fewer than 30 dropbacks. This is a stability flag, not a significance test.',
    );
    const at30 = {
      ...fx.fixtureSmallSample,
      buckets: fx.fixtureSmallSample.buckets.map((b) => (b.key === '4' ? { ...b, dropbacks: 30 } : b)),
    };
    expect(ready(buildPassRushView(at30, team)).four.small).toBe(false);
  });

  it('5: states and order', () => {
    expect(buildPassRushView(fx.fixturePreFtn, team)).toEqual({
      kind: 'not_charted',
      message: 'Rusher counts are charted from 2022.',
    });
    expect(buildPassRushView(fx.fixtureUnavailable, team)).toEqual({
      kind: 'unavailable',
      message: '2027 data is not available yet.',
    });
    expect(
      buildPassRushView({ ...fx.fixtureUnavailable, last_completed_season: null }, team),
    ).toEqual({ kind: 'unavailable', message: '2027 data is not available yet.' });
    expect(buildPassRushView(fx.fixtureUnavailablePast, team)).toEqual({
      kind: 'unavailable',
      message: 'KC has no dropbacks charted for 2024.',
    });
    expect(buildPassRushView(fx.fixtureEmpty, team)).toEqual({
      kind: 'empty',
      heading: 'No pass-rush split for this season',
      body: 'No dropbacks are charted for KC in 2025. Pick another season from the list.',
    });
    const nullBuckets = {
      ...fx.fixtureReady,
      buckets: fx.fixtureReady.buckets.map((b) =>
        b.key === '4' || b.key === '5_plus' ? { ...b, dropbacks: null } : b,
      ),
    };
    expect(buildPassRushView(nullBuckets, team).kind).toBe('empty');
    expect(buildPassRushView({ ...fx.fixturePreFtn, available: false }, team).kind).toBe('unavailable');
    expect(buildPassRushView(fx.fixtureReady, team).kind).toBe('ready');
  });

  it('6: footnote', () => {
    const v = ready(buildPassRushView(fx.fixtureReady, team));
    expect(v.footnote).toBe(
      'Not shown: 23 dropbacks with 3 or fewer rushers, 5 dropbacks with no rusher count.',
    );
    const none = {
      ...fx.fixtureReady,
      buckets: fx.fixtureReady.buckets.map((b) =>
        b.key === '3_or_fewer' || b.key === 'not_charted' ? { ...b, dropbacks: null } : b,
      ),
    };
    expect(ready(buildPassRushView(none, team)).footnote).toBeNull();
  });

  it('WR-04: null counts are never printed as 0 in the footnote or the small-sample note', () => {
    const only3 = {
      ...fx.fixtureReady,
      buckets: fx.fixtureReady.buckets.map((b) => (b.key === 'not_charted' ? { ...b, dropbacks: null } : b)),
    };
    const f = ready(buildPassRushView(only3, team)).footnote;
    expect(f).toBe('Not shown: 23 dropbacks with 3 or fewer rushers.');
    expect(f).not.toMatch(/0/);
    const nullDrop = {
      ...fx.fixtureReady,
      buckets: fx.fixtureReady.buckets.map((b) => (b.key === '5_plus' ? { ...b, dropbacks: null } : b)),
    };
    const v = ready(buildPassRushView(nullDrop, team));
    expect(v.headline?.small).toBe(true);
    expect(v.headline?.note).toBe('Difference uses a small sample: not charted and 210 dropbacks.');
  });

  it('7: nulls stay null', () => {
    const resp = {
      ...fx.fixtureReady,
      buckets: fx.fixtureReady.buckets.map((b) =>
        b.key === '5_plus' ? { ...b, attempts: null, epa_per_dropback: null } : b,
      ),
    };
    const v = ready(buildPassRushView(resp, team));
    expect(v.fivePlus.rate).toBeNull();
    expect(v.fivePlus.rateText).toBeNull();
    expect(v.fivePlus.vsLeaguePts).toBeNull();
    expect(v.fivePlus.epaPerDropback).toBeNull();
    expect(v.headline).toBeNull();
    expect(v.summary).toBeNull();
  });

  it('8: copy and no causal wording', () => {
    const resp = {
      ...fx.fixtureDense,
      buckets: fx.fixtureDense.buckets.map((b) =>
        b.key === '5_plus' ? { ...b, attempts: 1000, completions: 612 } : b,
      ),
      league: fx.fixtureDense.league.map((b) =>
        b.key === '5_plus' ? { ...b, attempts: 1000, completions: 560 } : b,
      ),
    };
    expect(ready(buildPassRushView(resp, team)).summary).toBe(
      'KC defense with 5+ rushers: 61.2% completions allowed (league 56.0%), +5.2 pts.',
    );
    expect(ready(buildPassRushView(resp, { subjectLabel: 'Pat Mahomes', kind: 'qb' })).summary).toBe(
      'Pat Mahomes against 5+ rushers: 61.2% completions (league 56.0%), +5.2 pts.',
    );
    expect(ready(buildPassRushView(resp, { subjectLabel: 'KC', kind: 'offense' })).summary).toBe(
      'KC against 5+ rushers: 61.2% completions (league 56.0%), +5.2 pts.',
    );
    const all = [
      fx.fixtureReady, fx.fixtureSmallSample, fx.fixtureSparse, fx.fixtureDense, fx.fixturePreFtn,
      fx.fixtureEmpty, fx.fixtureUnavailable, fx.fixtureUnavailablePast, fx.fixtureQb,
    ];
    for (const f of all) {
      for (const kind of ['defense', 'offense', 'qb'] as const) {
        const text = JSON.stringify(buildPassRushView(f, { subjectLabel: 'KC', kind }));
        expect(text).not.toMatch(/causes|caused|because|forces|leads to|when sending/i);
      }
    }
  });

  it('9: source note passthrough', () => {
    expect(ready(buildPassRushView(fx.fixtureReady, team)).sourceNote).toBeNull();
    const withNote = { ...fx.fixtureReady, source_note: 'Pressure is not charted.' };
    expect(ready(buildPassRushView(withNote, team)).sourceNote).toBe('Pressure is not charted.');
  });
});

describe('hash and box passthrough', () => {
  const rd = (r: typeof fx.fixtureReady) => {
    const v = buildPassRushView(r, { subjectLabel: 'KC', kind: 'defense' });
    if (v.kind !== 'ready') throw new Error('not ready');
    return v;
  };
  const base = { hash_l: null, hash_m: null, hash_r: null, most_common_hash: null, hash_tied: false, box_avg: null, box_n: 0 };

  it('charted R hash with box average', () => {
    const v = rd({ ...fx.fixtureReady, charting: { ...base, most_common_hash: 'R', box_avg: 6.4, box_n: 212 } });
    expect(v.hash).toMatchObject({ ballHash: 'R', charted: true, boxText: 'Average defenders in box: 6.4 (212 plays charted).' });
    expect(v.ballLateral).toBeCloseTo(3.083, 2);
  });

  it('null or missing charting is not charted', () => {
    for (const charting of [null, undefined]) {
      const v = rd({ ...fx.fixtureReady, charting });
      expect(v.hash.charted).toBe(false);
      expect(v.hash.label).toBe('Illustrative: hash/box not charted.');
      expect(v.hash.ballLabel).toBe('Ball spot: not charted');
      expect(v.ballLateral).toBe(0);
    }
  });

  it('tied hashes show the middle with the split label', () => {
    const v = rd({ ...fx.fixtureReady, charting: { ...base, most_common_hash: 'M', hash_tied: true } });
    expect(v.hash.tied).toBe(true);
    expect(v.ballLateral).toBe(0);
    expect(v.hash.label).toBe('Ball spot: hashes evenly split (middle shown).');
  });

  it('ftn is true from attribution or from non-empty charting', () => {
    const noFtn = { ...fx.fixtureReady.attribution, ftn: false };
    expect(rd({ ...fx.fixtureReady, attribution: noFtn, charting: null }).ftn).toBe(false);
    expect(rd({ ...fx.fixtureReady, attribution: noFtn, charting: { ...base, box_avg: 6, box_n: 3 } }).ftn).toBe(true);
    expect(rd({ ...fx.fixtureReady, attribution: noFtn, charting: { ...base, hash_l: 4, most_common_hash: 'L' } }).ftn).toBe(true);
    expect(rd({ ...fx.fixtureReady, attribution: { ...noFtn, ftn: true }, charting: null }).ftn).toBe(true);
  });
});
