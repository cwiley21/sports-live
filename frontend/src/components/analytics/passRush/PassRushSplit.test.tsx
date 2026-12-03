import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, within, fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { PassRushSplit } from './PassRushSplit';
import { buildPassRushView, type PassRushView } from './passRushModel';
import * as fx from '../../../dev-fixtures/passRushFixtures';
import type { PassRushResponse } from '../../../api/nflAnalytics';

afterEach(cleanup);

const view = (r: PassRushResponse): PassRushView =>
  buildPassRushView(r, { subjectLabel: 'KC', kind: 'defense' });

const FIXTURES: Record<string, PassRushResponse> = {
  ready: fx.fixtureReady,
  small: fx.fixtureSmallSample,
  sparse: fx.fixtureSparse,
  dense: fx.fixtureDense,
  preFtn: fx.fixturePreFtn,
  empty: fx.fixtureEmpty,
  unavailable: fx.fixtureUnavailable,
  unavailablePast: fx.fixtureUnavailablePast,
};

describe('PassRushSplit showTitle', () => {
  it('omits the heading when showTitle is false, keeps it by default', () => {
    const { container, rerender } = render(<PassRushSplit view={view(fx.fixtureReady)} showTitle={false} />);
    expect(container.querySelector('h3.ax-pr-heading')).toBeNull();
    rerender(<PassRushSplit view={view(fx.fixtureReady)} />);
    expect(container.querySelector('h3.ax-pr-heading')).toBeTruthy();
  });
});

describe('PassRushSplit summary adjacency', () => {
  it('summary sits right after the panels and both svgs describe by it', () => {
    const v = view(fx.fixtureReady);
    const { container } = render(<PassRushSplit view={v} />);
    const cmp = container.querySelector('.viz-comparison') as HTMLElement;
    const p = cmp.nextElementSibling as HTMLElement;
    expect(p.tagName).toBe('P');
    expect(p.classList.contains('ax-pr-body')).toBe(true);
    expect(p.textContent).toBe(v.kind === 'ready' ? v.summary : null);
    expect(p.id).toBeTruthy();
    const svgs = cmp.querySelectorAll('svg[aria-describedby]');
    expect(svgs.length).toBe(2);
    svgs.forEach((s) => expect(s.getAttribute('aria-describedby')).toContain(p.id));
  });

  it('headline and hash note render after the summary', () => {
    const { container } = render(<PassRushSplit view={view(fx.fixtureReady)} />);
    const p = container.querySelector('p.ax-pr-body') as HTMLElement;
    const head = container.querySelector('.ax-pr-headline') as HTMLElement;
    expect(p.compareDocumentPosition(head) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText('Ball spot: most common charted hash (R).')).toBeTruthy();
  });

  it('no summary: no dangling describedby id', () => {
    const v = view(fx.fixtureReady);
    if (v.kind === 'ready') v.summary = null;
    const { container } = render(<PassRushSplit view={v} />);
    container.querySelectorAll('[aria-describedby]').forEach((el) => {
      for (const id of (el.getAttribute('aria-describedby') ?? '').split(' ')) {
        expect(container.querySelector(`[id="${id}"]`)).toBeTruthy();
      }
    });
  });
});

describe('PassRushSplit', () => {
  it('ready: panels, badges, caption, headline, disclaimer', () => {
    render(<PassRushSplit view={view(fx.fixtureReady)} />);
    expect(screen.getByRole('heading', { name: 'Pass rush: 4 vs 5+' })).toBeTruthy();
    expect(screen.getByRole('heading', { name: /^4 rushers/, level: 4 })).toBeTruthy();
    expect(screen.getByRole('heading', { name: /^5 or more rushers/ })).toBeTruthy();
    expect(screen.getAllByText('Illustrative').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('Example alignment: 5 rushers, 6 in coverage. An example of the 5+ rusher category, not a reconstruction of any play.')).toBeTruthy();
    expect(screen.getByText('5+ vs 4 rushers: -23.5 pts')).toBeTruthy();
    expect(screen.getByText('Observed splits. They do not show why the rates differ.')).toBeTruthy();
  });

  it('metrics: dl text equivalents for both panels', () => {
    const { container } = render(<PassRushSplit view={view(fx.fixtureReady)} />);
    const dls = container.querySelectorAll('dl');
    expect(dls.length).toBe(2);
    const a = within(dls[0] as HTMLElement);
    expect(a.getByText('64.8%')).toBeTruthy();
    expect(a.getByText('125 attempts')).toBeTruthy();
    expect(a.getByText('210')).toBeTruthy();
    expect(a.getByText('61.0%')).toBeTruthy();
    expect(a.getByText('+3.8 pts')).toBeTruthy();
    const b = within(dls[1] as HTMLElement);
    expect(b.getByText('41.3%')).toBeTruthy();
    expect(b.getByText('92')).toBeTruthy();
  });

  it('small sample: badge, italic rate, muted card, note, footnote, difference still shown', () => {
    const { container } = render(<PassRushSplit view={view(fx.fixtureSmallSample)} />);
    expect(screen.getAllByText('Small sample').length).toBeGreaterThanOrEqual(1);
    const cards = container.querySelectorAll('.ax-pr-card');
    expect(cards[0].classList.contains('ax-pr-card--small')).toBe(true);
    expect(cards[1].classList.contains('ax-pr-card--small')).toBe(false);
    expect(cards[0].querySelector('.ax-pr-rate')?.classList.contains('ax-pr-small')).toBe(true);
    expect(cards[1].querySelector('.ax-pr-rate')?.classList.contains('ax-pr-small')).toBe(false);
    expect(screen.getByText('Difference uses a small sample: 92 and 29 dropbacks.')).toBeTruthy();
    expect(screen.getByText('Fewer than 30 dropbacks. This is a stability flag, not a significance test.')).toBeTruthy();
    expect(screen.getByText(/5\+ vs 4 rushers: [-+]\d+\.\d pts/)).toBeTruthy();
    const css = readFileSync(join(process.cwd(), 'src/styles/Analytics.css'), 'utf8');
    expect(css).toMatch(/\.ax-pr-card--small\s*\{[^}]*background:\s*var\(--bg-surface\)/);
    expect(css).toMatch(/\.ax-pr-card--small \.ax-pr-rate\s*\{[^}]*color:\s*var\(--text-secondary\)/);
    expect(css).not.toMatch(/\.ax-pr[^{]*\{[^}]*overflow-x/);
  });

  it('nulls render an em dash with sr text, never 0%', () => {
    const resp: PassRushResponse = {
      ...fx.fixtureReady,
      buckets: [
        fx.bucket('3_or_fewer', 0, 0, 0),
        fx.bucket('4', 100, null, null),
        fx.bucket('5_plus', 100, 80, 40),
        fx.bucket('not_charted', 0, 0, 0),
      ],
    };
    const { container } = render(<PassRushSplit view={view(resp)} />);
    const first = container.querySelectorAll('dl')[0] as HTMLElement;
    expect(first.textContent).toContain('—');
    expect(within(first).getAllByText('not available').length).toBeGreaterThan(0);
    expect(first.textContent).not.toMatch(/(^|[^0-9.])0(\.0)?%/);
  });

  it('states: loading, error with retry, not charted, empty, unavailable', () => {
    const { container, rerender } = render(<PassRushSplit view={{ kind: 'loading' }} />);
    expect(screen.getByText('Loading pass-rush split')).toBeTruthy();
    expect(container.querySelector('svg')).toBeNull();

    const retry = vi.fn();
    rerender(<PassRushSplit view={{ kind: 'error' }} onRetry={retry} />);
    expect(screen.getByRole('alert').textContent).toContain("Pass-rush split didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Retry pass-rush split' }));
    expect(retry).toHaveBeenCalledTimes(1);

    rerender(<PassRushSplit view={view(fx.fixturePreFtn)} />);
    expect(screen.getByText('Rusher counts are charted from 2022.')).toBeTruthy();
    expect(container.querySelector('svg')).toBeNull();

    rerender(<PassRushSplit view={view(fx.fixtureEmpty)} />);
    expect(screen.getByText('No pass-rush split for this season')).toBeTruthy();
    expect(screen.getByText(/No dropbacks are charted for KC in 2025\. Pick another season from the list\./)).toBeTruthy();

    rerender(<PassRushSplit view={view(fx.fixtureUnavailable)} />);
    expect(screen.getByText('2027 data is not available yet.')).toBeTruthy();
    expect(container.querySelector('svg')).toBeNull();

    rerender(<PassRushSplit view={view(fx.fixtureUnavailablePast)} />);
    expect(screen.getByText('KC has no dropbacks charted for 2024.')).toBeTruthy();
    expect(container.querySelector('svg')).toBeNull();
  });

  it('not-drawn footnote', () => {
    render(<PassRushSplit view={view(fx.fixtureReady)} />);
    expect(
      screen.getByText('Not shown: 23 dropbacks with 3 or fewer rushers, 5 dropbacks with no rusher count.'),
    ).toBeTruthy();
  });

  it('attribution wording; default AxAttribution unchanged', async () => {
    const { container } = render(<PassRushSplit view={view(fx.fixtureReady)} />);
    expect(container.querySelector('footer')?.textContent).toContain(
      'Rusher counts: FTN Data (CC BY-SA 4.0) via nflverse',
    );
    cleanup();
    const { AxAttribution } = await import('../AxAttribution');
    const r = render(<AxAttribution ftn ngs={false} />);
    expect(r.container.querySelector('footer')?.textContent).toContain(
      'Charting data: FTN Data via nflverse (CC BY-SA 4.0).',
    );
  });

  it('copy gate: no causal language in any state', () => {
    const states = [
      ...Object.values(FIXTURES).map(view),
      { kind: 'loading' as const },
      { kind: 'error' as const },
    ];
    for (const s of states) {
      const { container } = render(<PassRushSplit view={s} />);
      expect(container.textContent ?? '').not.toMatch(/causes|caused|because|forces|leads to|when sending/i);
      cleanup();
    }
  });

  it('source_note renders when present and nothing when null', () => {
    render(<PassRushSplit view={view({ ...fx.fixtureReady, source_note: 'Pressure source: FTN charting.' })} />);
    expect(screen.getByText('Pressure source: FTN charting.')).toBeTruthy();
    cleanup();
    const { container } = render(<PassRushSplit view={view(fx.fixtureReady)} />);
    expect(container.textContent).not.toContain('Pressure source');
  });

  describe('hash and box', () => {
    it('charted: box line once, ball spot offset shared by both panels', () => {
      const { container } = render(<PassRushSplit view={view(fx.fixtureReady)} />);
      expect(screen.getAllByText('Average defenders in box: 6.4 (212 plays charted).')).toHaveLength(1);
      expect(screen.getByText('Ball spot: most common charted hash (R).')).toBeTruthy();
      expect(screen.queryByText('Illustrative: hash/box not charted.')).toBeNull();
      expect(container.querySelectorAll('.viz-comparison-panel')).toHaveLength(2);
      expect(screen.getAllByText('Ball spot')).toHaveLength(2);
    });

    it('not charted: illustrative text, middle ball, badges stay, no extra attribution', () => {
      const v = view({ ...fx.fixtureReady, charting: null, attribution: { ...fx.fixtureReady.attribution, ftn: false } });
      const { container } = render(<PassRushSplit view={v} />);
      expect(screen.getByText('Illustrative: hash/box not charted.')).toBeTruthy();
      expect(screen.getByText(/Ball spot: not charted/)).toBeTruthy();
      expect(container.querySelectorAll('.viz-comparison-title .viz-badge')).toHaveLength(2);
      expect(container.querySelectorAll('footer')).toHaveLength(0);
    });

    it('renders the FTN attribution exactly once', () => {
      const { container } = render(<PassRushSplit view={view(fx.fixtureReady)} />);
      expect(container.querySelectorAll('footer')).toHaveLength(1);
      expect(container.textContent ?? '').not.toContain('Charted fields: FTN Data');
    });
  });
});
