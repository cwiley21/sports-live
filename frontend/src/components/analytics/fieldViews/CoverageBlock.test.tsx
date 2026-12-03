import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { CoverageBlock, CoverageResultsPair } from './CoverageBlock';
import { buildCoverageView, otherKeysOf, type CoverageView } from '../passRush/coverageModel';
import { coverageFixtureFor } from '../../../dev-fixtures/coverageFixtures';
import type { CoverageRushResponse } from '../../../api/nflAnalytics';

afterEach(cleanup);

const charted = {
  hash_l: 2, hash_m: 3, hash_r: 40, most_common_hash: 'R' as const, hash_tied: false, box_avg: 6.4, box_n: 120,
};

function viewFor(tab: string, resp: CoverageRushResponse = coverageFixtureFor('dense')): CoverageView {
  return buildCoverageView(resp, tab, { subjectLabel: 'KC', otherKeys: otherKeysOf(resp) });
}

describe('CoverageBlock shell pair', () => {
  it('both figures are described by one adjacent illustrative summary', () => {
    const { container } = render(<CoverageBlock view={viewFor('cover-1')} coverageKey="cover-1" />);
    const svgs = Array.from(container.querySelectorAll('svg[role="img"]'));
    const ids = new Set(svgs.map((s) => s.getAttribute('aria-describedby')));
    expect(ids.size).toBe(1);
    const p = container.querySelector(`#${[...ids][0]}`)!;
    expect(p.tagName).toBe('P');
    expect(p.textContent).toContain('Cover 1');
    expect(p.textContent).toContain('Illustrative: typical alignment, not tracked.');
    expect(p.previousElementSibling?.classList.contains('viz-comparison')).toBe(true);
  });

  it('draws two Illustrative panels with descriptions and captions', () => {
    const { container } = render(<CoverageBlock view={viewFor('cover-1')} coverageKey="cover-1" />);
    expect(screen.getByRole('heading', { name: /^4 rushers/, level: 4 })).toBeTruthy();
    expect(screen.getByRole('heading', { name: /^5 or more rushers/, level: 4 })).toBeTruthy();
    expect(screen.getAllByText('Illustrative').length).toBeGreaterThanOrEqual(2);
    const svgs = container.querySelectorAll('svg[role="img"]');
    expect(svgs.length).toBe(2);
    const descs = Array.from(svgs).map((s) => s.textContent);
    expect(descs[0]).toContain('4 rushers, 7 in coverage: typical Cover 1 alignment, not tracked.');
    expect(descs[1]).toContain('5 rushers, 6 in coverage: typical Cover 1 alignment, not tracked.');
    expect(screen.getByText('7 in coverage. Typical alignment for Cover 1, not tracked.')).toBeTruthy();
    expect(
      screen.getByText(
        '6 in coverage. Typical alignment for Cover 1, not tracked. Example of the 5 or more rusher category, not a reconstruction of any play.',
      ),
    ).toBeTruthy();
  });

  it('marks: 4 and 5 rush arrows, equal marker counts', () => {
    const { container } = render(<CoverageBlock view={viewFor('cover-3')} coverageKey="cover-3" />);
    const svgs = Array.from(container.querySelectorAll('svg[role="img"]'));
    expect(svgs.map((s) => s.querySelectorAll('g.viz-arrow').length)).toEqual([4, 5]);
    const markers = svgs.map((s) => s.querySelectorAll('g.viz-marker').length);
    expect(markers[0]).toBe(markers[1]);
    expect(markers[0]).toBeGreaterThanOrEqual(22);
  });

  it('hash/box rule on every panel: charted', () => {
    const resp = { ...coverageFixtureFor('dense'), charting: charted };
    const { container } = render(<CoverageBlock view={viewFor('cover-1', resp)} coverageKey="cover-1" />);
    const metrics = container.querySelectorAll('.viz-comparison-metrics');
    expect(metrics.length).toBe(2);
    metrics.forEach((m) => {
      expect(m.firstElementChild?.className).toContain('fv-hash-note');
      expect(m.textContent).toContain('Ball spot: most common charted hash (R).');
      expect(m.textContent).toContain('Average defenders in box: 6.4 (120 plays charted).');
    });
  });

  it('hash/box rule on every panel: not charted fallback', () => {
    const { container } = render(<CoverageBlock view={viewFor('cover-1')} coverageKey="cover-1" />);
    const metrics = container.querySelectorAll('.viz-comparison-metrics');
    expect(metrics.length).toBe(2);
    metrics.forEach((m) => expect(m.textContent).toContain('Illustrative: hash/box not charted.'));
  });

  it('mix note shows for a coverage with man and zone dropbacks', () => {
    render(<CoverageBlock view={viewFor('all')} coverageKey="cover-3" />);
    expect(screen.getByText(/^Man on \d+% and zone on \d+% of these dropbacks\./)).toBeTruthy();
  });

  it('headline appears once with notes', () => {
    render(<CoverageBlock view={viewFor('cover-1')} coverageKey="cover-1" />);
    expect(screen.getAllByText(/^5 or more vs 4 rushers: /).length).toBe(1);
    expect(screen.getByText('Observed splits. They do not show why the rates differ.')).toBeTruthy();
  });

  it('a panel with no charted dropbacks reads not charted, never 0', () => {
    const base = coverageFixtureFor('dense');
    const resp: CoverageRushResponse = {
      ...base,
      coverages: base.coverages.map((c) =>
        c.key === 'cover-1'
          ? { ...c, buckets: c.buckets.map((b) => (b.key === '5_plus' ? { ...b, dropbacks: null } : b)) }
          : c,
      ),
    };
    const v = viewFor('cover-1', resp);
    const { container } = render(<CoverageBlock view={v} coverageKey="cover-1" />);
    expect(container.querySelectorAll('svg[role="img"]').length).toBe(2);
    expect(v.kind === 'ready' && v.fivePlus.notCharted).toBe(true);
    expect(screen.getAllByText('not charted').length).toBeGreaterThan(0);
  });
});

describe('CoverageBlock other', () => {
  it('has no field, two metric blocks, the list and a hash note per block', () => {
    const resp = { ...coverageFixtureFor('dense'), charting: charted };
    const { container } = render(<CoverageBlock view={viewFor('other', resp)} coverageKey="other" />);
    expect(container.querySelector('svg')).toBeNull();
    expect(screen.getByRole('heading', { name: '4 rushers', level: 4 })).toBeTruthy();
    expect(screen.getByRole('heading', { name: '5 or more rushers', level: 4 })).toBeTruthy();
    expect(container.querySelectorAll('dl').length).toBe(2);
    expect(container.textContent).toContain('Combo');
    expect(container.textContent).toContain('% of dropbacks');
    expect(container.querySelectorAll('.fv-hash-note').length).toBe(2);
    expect(screen.queryByText('Illustrative')).toBeNull();
  });
});

describe('CoverageBlock states', () => {
  it.each(['not_charted', 'unavailable', 'empty'] as const)('%s renders its message and no panels', (kind) => {
    const { container } = render(<CoverageBlock view={{ kind, message: `m ${kind}` }} coverageKey="cover-1" />);
    expect(screen.getByText(`m ${kind}`)).toBeTruthy();
    expect(container.querySelector('svg')).toBeNull();
  });
  it('loading and error, retry calls onRetry', () => {
    const fn = vi.fn();
    const { rerender } = render(<CoverageBlock view={{ kind: 'loading' }} coverageKey="cover-1" />);
    expect(screen.getByText('Loading coverage split')).toBeTruthy();
    rerender(<CoverageBlock view={{ kind: 'error' }} coverageKey="cover-1" onRetry={fn} />);
    fireEvent.click(screen.getByRole('button', { name: 'Retry coverage split' }));
    expect(fn).toHaveBeenCalledTimes(1);
  });
  it('fallback and not-shown notes render', () => {
    render(<CoverageBlock view={viewFor('cover-1', coverageFixtureFor('fallback'))} coverageKey="cover-1" />);
    expect(screen.getByText(/published yet/)).toBeTruthy();
    expect(screen.getByText(/^Not shown:/)).toBeTruthy();
  });
});

describe('layout', () => {
  it('cov-block has min-width 0, no overflow-x; panel svg is 312px', () => {
    const { container } = render(<CoverageBlock view={viewFor('cover-1')} coverageKey="cover-1" />);
    expect(container.querySelector('.cov-block')).toBeTruthy();
    const css = readFileSync(join(process.cwd(), 'src/components/analytics/fieldViews/coverage.css'), 'utf8');
    expect(css).toMatch(/\.cov-block\s*\{[^}]*min-width:\s*0/);
    expect(css).not.toMatch(/overflow-x/);
    const viz = readFileSync(join(process.cwd(), 'src/viz/viz.css'), 'utf8');
    expect(viz).toMatch(/\.viz-comparison-svg\s*\{[^}]*width:\s*312px/);
  });
});

describe('CoverageResultsPair', () => {
  it('renders heading and two metric blocks, no svg', () => {
    const { container } = render(
      <CoverageResultsPair
        view={viewFor('cover-1', coverageFixtureFor('dense', { kind: 'offense' }))}
        heading="KC offense vs Cover 1"
      />,
    );
    expect(screen.getByText('KC offense vs Cover 1')).toBeTruthy();
    expect(container.querySelectorAll('dl').length).toBe(2);
    expect(container.querySelector('svg')).toBeNull();
  });

  it('carries a hash/box note per block, the notes and the attribution', () => {
    const resp = { ...coverageFixtureFor('dense', { kind: 'offense' }), charting: charted };
    const { container } = render(<CoverageResultsPair view={viewFor('cover-1', resp)} heading="KC vs Cover 1" />);
    expect(container.querySelectorAll('.fv-hash-note').length).toBe(2);
    expect(container.querySelector('.cov-notes')).toBeTruthy();
    expect(container.textContent).toContain('FTN Data');
  });
});
