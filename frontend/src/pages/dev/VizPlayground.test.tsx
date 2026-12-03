import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Navigate, Route, Routes } from 'react-router-dom';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { devRoutes } from '../../App';
import { CONTRAST_BOARD } from '../../dev-fixtures/crossSportFixtures';
import { VizPlayground } from './VizPlayground';

afterEach(cleanup);

const SECTIONS = [
  ['sec-field-full', 'Football field (full)'],
  ['sec-field-local', 'Football field (local viewport)'],
  ['sec-markers', 'Markers and arrows'],
  ['sec-paths', 'Paths and polygons'],
  ['sec-annotation', 'Annotation and legend'],
  ['sec-stack', 'Layer stack'],
  ['sec-passrush', 'Pass-rush comparison'],
  ['sec-field-drives', 'Drive chart'],
  ['sec-field-zones', 'Throw zones'],
  ['sec-field-gaps', 'Run gaps'],
  ['sec-field-routes', 'Route tree'],
  ['sec-coverage-shells', 'Coverage shells'],
  ['sec-court-empty', 'Basketball court (empty)'],
  ['sec-shot-zones', 'Shot chart, zones view'],
  ['sec-shot-points', 'Shot chart, points view'],
  ['sec-shared-plots', 'Shared plots'],
  ['sec-strikezone', 'Strike zone (Illustrative)'],
  ['sec-diamond', 'Baseball diamond (Illustrative)'],
  ['sec-contrast', 'Contrast board'],
  ['sec-hexbin', 'Hexbin (NBA court)'],
  ['sec-hex-comparison', 'Hex comparison'],
  ['sec-density', 'Density'],
  ['sec-scales', 'Shared scales board'],
  ['sec-scene-registry', 'Scene registry'],
  ['sec-benchmark', 'Benchmark (development only, synthetic fixture)'],
] as const;

const sec = (id: string) => screen.getByTestId(id);
const n = (id: string, sel: string) => sec(id).querySelectorAll(sel).length;
const pick = (name: string) => fireEvent.click(within(screen.getByRole('group', { name: 'Sample' })).getByRole('button', { name }));
const pickW = (name: string) => fireEvent.click(within(screen.getByRole('group', { name: 'Width' })).getByRole('button', { name }));
const pickPr = (name: string) => fireEvent.click(within(screen.getByRole('group', { name: 'Pass-rush state' })).getByRole('button', { name }));
const small = () => Array.from(sec('sec-passrush').querySelectorAll('.viz-badge')).filter((e) => e.textContent === 'Small sample').length;
const between = (v: number, lo: number, hi: number) => expect(v >= lo && v <= hi).toBe(true);

describe('VizPlayground', () => {
  it('renders the heading and every section', () => {
    render(<VizPlayground />);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Development only. Synthetic fixture.');
    for (const [id, title] of SECTIONS) {
      expect(within(sec(id)).getByRole('heading', { level: 2 }).textContent).toContain(title);
      expect(within(sec(id)).getByRole('heading', { level: 2 }).textContent).toContain('Synthetic fixture');
    }
  }, 20_000); // renders all 25 sections; can exceed 5 s under full parallel CI load

  it('renders all 25 sections in order', () => {
    render(<VizPlayground />);
    const ids = Array.from(screen.getByTestId('pg-frame').querySelectorAll(':scope > section')).map((e) => e.getAttribute('data-testid'));
    expect(ids).toEqual(SECTIONS.map(([id]) => id));
  }, 20_000); // full playground render, same as above

  it('court, zones view and points view', () => {
    render(<VizPlayground />);
    expect(within(sec('sec-court-empty')).getAllByRole('img').length).toBeGreaterThanOrEqual(1);
    expect(n('sec-court-empty', '.viz-scatter-filled, .viz-scatter-cross, .viz-zone')).toBe(0);
    const zones = sec('sec-shot-zones');
    expect(within(zones).getByRole('group', { name: /^Shot chart by zone/ })).toBeTruthy();
    expect(zones.querySelectorAll('tbody tr')).toHaveLength(7);
    expect(zones.querySelectorAll('path.is-highlighted')).toHaveLength(0);
    fireEvent.click(within(within(zones).getByRole('group', { name: 'Highlight zone' })).getByRole('button', { name: 'Mid-Range' }));
    expect(zones.querySelectorAll('path.is-highlighted')).toHaveLength(1);
    const pts = sec('sec-shot-points');
    expect(within(pts).getByRole('img', { name: /12 shots plotted/ })).toBeTruthy();
    expect(within(pts).getByRole('img', { name: /2500 shots plotted/ })).toBeTruthy();
  });

  it('shared plots show a chart and an NFL band table', () => {
    render(<VizPlayground />);
    const shared = sec('sec-shared-plots');
    expect(shared.querySelectorAll('.viz-zone').length).toBeGreaterThan(0);
    expect(within(shared).getByRole('img', { name: /Shared plots on the court/ })).toBeTruthy();
    const rows = Array.from(within(screen.getByTestId('nfl-depth-table')).getAllByRole('row')).slice(1);
    // Behind-line band first (empty in the fixture), then the five forward bands.
    expect(rows).toHaveLength(6);
    expect(rows[0].textContent).toContain('—');
    expect(rows[5].textContent).toContain('—');
    expect(rows[1].textContent).toContain('6');
  });

  it('strike zone and diamond are labelled and respond to samples', () => {
    render(<VizPlayground />);
    expect(within(sec('sec-strikezone')).getAllByText('Illustrative').length).toBeGreaterThan(0);
    expect(within(sec('sec-diamond')).getAllByText('Illustrative').length).toBeGreaterThan(0);
    expect(within(sec('sec-strikezone')).getByText("Illustrative zone: 1.5 to 3.5 ft above ground. Plate 17 in wide. Catcher's view.")).toBeTruthy();
    expect(within(sec('sec-diamond')).getByText('Illustrative diamond. Bases 90 ft apart. No park-specific outfield.')).toBeTruthy();
    const marks = (id: string) => n(id, '.viz-scatter-filled, .viz-scatter-cross');
    const pickSz = (name: string) => fireEvent.click(within(screen.getByRole('group', { name: 'Pitch sample' })).getByRole('button', { name }));
    expect(marks('sec-strikezone')).toBe(12);
    pickSz('Empty');
    expect(marks('sec-strikezone')).toBe(0);
    pickSz('Dense');
    expect(marks('sec-strikezone')).toBe(60);
    expect(marks('sec-diamond')).toBe(6);
    fireEvent.click(within(screen.getByRole('group', { name: 'Diamond sample' })).getByRole('button', { name: 'Empty' }));
    expect(marks('sec-diamond')).toBe(0);
  });

  it('contrast board lists every pairing with a ratio and Pass', () => {
    render(<VizPlayground />);
    const rows = sec('sec-contrast').querySelectorAll('tbody tr');
    expect(rows).toHaveLength(CONTRAST_BOARD.length);
    for (const r of Array.from(rows)) {
      expect(r.textContent).toMatch(/\d+\.\d{2}/);
      expect(r.textContent).toContain('Pass');
    }
  });

  it('hexbin shows every sample class and the invalid drop count', () => {
    render(<VizPlayground />);
    const hex = sec('sec-hexbin');
    for (const k of ['empty', 'sparse', 'identical', 'dense', 'invalid']) {
      expect(within(hex).getByTestId(`hex-${k}`).querySelector('.axn-hex__chart')).toBeTruthy();
    }
    expect(within(hex).getByTestId('hex-invalid-dropped').textContent).toBe('10 invalid or off-court shots dropped.');
  });

  it('hex comparison uses one size scale in both panels', () => {
    render(<VizPlayground />);
    const cmp = sec('sec-hex-comparison');
    const legends = Array.from(cmp.querySelectorAll('.viz-legend')).map((e) => e.textContent);
    expect(legends).toHaveLength(2);
    expect(legends[0]).toBe(legends[1]);
    expect(legends[0]).toMatch(/\d+ shots/);
  });

  it('every density display has the exact heading, a units tag, the note and the legend sentence', () => {
    render(<VizPlayground />);
    const d = sec('sec-density');
    const heads = within(d).getAllByText('Shot concentration (not efficiency)');
    expect(heads.length).toBeGreaterThanOrEqual(6);
    const displays = within(d).getAllByTestId('density-display');
    expect(displays).toHaveLength(8);
    for (const el of displays) {
      expect(el.textContent).toMatch(/Absolute: shots per sq ft|Normalized: share of the panel's peak/);
      expect(el.textContent).toContain('Shows where shots are taken, not how well they are made.');
      expect(el.textContent).toContain('Not shaded: below the lowest band. Missing data is not shaded either.');
    }
    const pair = within(within(d).getByTestId('density-pair')).getAllByTestId('density-display');
    expect(pair.every((p) => p.textContent?.includes('Absolute: shots per sq ft'))).toBe(true);
    const thresholds = pair.map((p) => Array.from(p.querySelectorAll('button')).map((b) => b.textContent));
    expect(thresholds[0]).toEqual(thresholds[1]);
    expect(within(within(d).getByTestId('density-normalized')).getByText("Normalized: share of the panel's peak")).toBeTruthy();
    expect(within(d).getAllByText('No shots to plot.').length).toBeGreaterThanOrEqual(1);
  });

  it('density display is named once by its image wrapper, with a sanitized describedby id (WR-05)', () => {
    render(<VizPlayground />);
    const display = within(within(sec('sec-density')).getByTestId('density-normalized')).getByTestId('density-display');
    const wrap = display.querySelector('.axn-court')!;
    expect(wrap.getAttribute('role')).toBe('img');
    expect(display.querySelector('.viz-density[role="group"], .viz-scatter[aria-describedby], [role="group"][aria-describedby]')).toBeNull();
    const id = wrap.getAttribute('aria-describedby')!;
    expect(id).not.toContain(':');
    expect(display.querySelector(`[id="${id}"]`)).not.toBeNull();
  });

  it('focusing a density legend swatch highlights only that band, blur clears it', () => {
    render(<VizPlayground />);
    const display = within(within(sec('sec-density')).getByTestId('density-normalized')).getByTestId('density-display');
    const active = () => Array.from(display.querySelectorAll('path.viz-density-band--active')).map((e) => e.getAttribute('data-band'));
    expect(active()).toEqual([]);
    const buttons = within(display).getAllByRole('button');
    expect(buttons).toHaveLength(5);
    fireEvent.focus(buttons[2]);
    expect(active()).toEqual(['2']);
    fireEvent.blur(buttons[2]);
    expect(active()).toEqual([]);
    fireEvent.click(buttons[4]);
    expect(active()).toEqual(['4']);
  });

  it('shared scales: glyphs on every diverging value, missing differs from low', () => {
    render(<VizPlayground />);
    const sc = sec('sec-scales');
    const rows = within(sc).getAllByTestId('diverging-sample').map((e) => e.textContent ?? '');
    expect(rows).toHaveLength(9);
    for (const r of rows) expect(r).toMatch(/▲|▼|level with league|Missing/);
    expect(rows[0]).toContain('▼');
    expect(rows[7]).toContain('▲');
    expect(within(sc).getAllByText('10 pts or more below').length).toBe(1);
    expect(within(sc).getAllByText('Level with league').length).toBe(1);
    expect(within(sc).getAllByText('10 pts or more above').length).toBe(1);
    const seq = within(sc).getByTestId('scale-sequential');
    const swatches = Array.from(seq.querySelectorAll('.viz-pg-scale-swatch'));
    const low = swatches[0];
    const missing = swatches[swatches.length - 1];
    expect(low.getAttribute('data-kind')).toBe('unshaded');
    expect(missing.getAttribute('data-kind')).toBe('missing');
    expect(missing.textContent).toBe('—');
    expect(within(sc).getByText('Missing (—): no value, not a small value')).toBeTruthy();
    expect(within(sc).getByText('Italic or dashed: fewer than 20 shots.')).toBeTruthy();
    expect(within(sc).getByTestId('scale-categorical').textContent).toContain('Hex (shot volume)');
  });

  it('playground CSS has no horizontal clipping', () => {
    const css = readFileSync(resolve(__dirname, '../../styles/VizPlayground.css'), 'utf8');
    expect(css).not.toMatch(/overflow-x\s*:\s*hidden/);
    expect(css).toMatch(/\.viz-pg-fixture\s*\{[^}]*max-width: 100%/);
  });

  it('one sample selector drives every section', () => {
    render(<VizPlayground />);
    pick('Empty');
    for (const [id] of SECTIONS.slice(0, 6)) expect(within(sec(id)).getByText('No items')).toBeTruthy();
    expect(n('sec-field-full', '.viz-marker')).toBe(0);
    expect(n('sec-field-local', '.viz-marker')).toBe(0);
    expect(n('sec-markers', '.viz-marker, .viz-arrow')).toBe(0);
    expect(n('sec-paths', 'path.viz-path-line, .viz-polygon')).toBe(0);
    expect(n('sec-annotation', '.viz-annotation, .viz-legend-item')).toBe(0);
    expect(n('sec-stack', '[data-layer]:not([data-layer="surface"]) > *')).toBe(0);
    expect(n('sec-passrush', '.viz-comparison-panel')).toBe(0);
    expect(within(sec('sec-passrush')).getByText('No pass-rush split for this season')).toBeTruthy();

    pick('Sparse');
    between(n('sec-field-full', '.viz-marker'), 1, 10);
    between(n('sec-field-local', '.viz-marker'), 1, 10);
    between(n('sec-markers', '.viz-marker, .viz-arrow'), 1, 10);
    between(n('sec-paths', 'path.viz-path-line, .viz-polygon'), 1, 5);
    between(n('sec-annotation', '.viz-annotation, .viz-legend-item'), 1, 5);
    between(n('sec-stack', '[data-layer]:not([data-layer="surface"]) > *'), 1, 10);
    expect(n('sec-passrush', '.viz-comparison-panel')).toBe(2);
    expect(small()).toBeGreaterThanOrEqual(2);

    pick('Dense');
    expect(n('sec-field-full', '.viz-marker')).toBeGreaterThanOrEqual(150);
    expect(n('sec-field-local', '.viz-marker')).toBeGreaterThanOrEqual(150);
    expect(n('sec-markers', '.viz-marker, .viz-arrow')).toBeGreaterThanOrEqual(40);
    expect(n('sec-paths', 'path.viz-path-line, .viz-polygon')).toBeGreaterThanOrEqual(20);
    expect(n('sec-annotation', '.viz-annotation, .viz-legend-item')).toBeGreaterThanOrEqual(8);
    expect(n('sec-stack', '[data-layer]:not([data-layer="surface"]) > *')).toBeGreaterThanOrEqual(100);
    expect(n('sec-passrush', '.viz-comparison-panel')).toBe(2);
    expect(small()).toBe(0);
  });

  it('layer toggles hide and show the matching layer group', () => {
    render(<VizPlayground />);
    const frame = screen.getByTestId('pg-frame');
    for (const layer of ['zone', 'path', 'vector', 'marker', 'annotation']) {
      const box = screen.getByRole('checkbox', { name: layer }) as HTMLInputElement;
      expect(box.checked).toBe(true);
      fireEvent.click(box);
      expect(frame.classList.contains(`viz-pg-hide-${layer}`)).toBe(true);
      fireEvent.click(box);
      expect(frame.classList.contains(`viz-pg-hide-${layer}`)).toBe(false);
    }
    pick('Dense');
    expect(frame.querySelector('[data-layer="marker"]')).not.toBeNull();
  });

  it('width presets set the wrapper width and the page explains the media query', () => {
    render(<VizPlayground />);
    const frame = screen.getByTestId('pg-frame');
    pickW('360px');
    expect(frame.style.width).toBe('360px');
    pickW('1024px');
    expect(frame.style.width).toBe('1024px');
    pickW('Fit');
    expect(frame.style.width).toBe('100%');
    expect(screen.getByText(/viewport media query/)).toBeTruthy();
  });

  it('pass-rush section has a state selector for fixture variants', () => {
    render(<VizPlayground />);
    pickPr('Ready');
    expect(n('sec-passrush', '.viz-comparison-panel')).toBe(2);
    pickPr('Small sample');
    expect(small()).toBeGreaterThanOrEqual(2);
    pickPr('Pre-FTN');
    expect(n('sec-passrush', '.viz-comparison-panel')).toBe(0);
    pickPr('Empty');
    expect(within(sec('sec-passrush')).getByText('No pass-rush split for this season')).toBeTruthy();
  });
});

describe('field view sections', () => {
  const pickIn = (group: string, name: string) =>
    fireEvent.click(within(screen.getByRole('group', { name: group })).getByRole('button', { name }));
  const pressed = (group: string, name: string) =>
    within(screen.getByRole('group', { name: group })).getByRole('button', { name }).getAttribute('aria-pressed');

  it('each section has empty, sparse and dense buttons that toggle aria-pressed', () => {
    render(<VizPlayground />);
    for (const g of ['Drive chart state', 'Throw zone state', 'Run gap state', 'Route tree state']) {
      for (const name of ['Empty', 'Sparse', 'Dense']) {
        pickIn(g, name);
        expect(pressed(g, name)).toBe('true');
      }
      expect(pressed(g, 'Empty')).toBe('false');
    }
  });

  it('empty shows empty-state copy and dense renders the view', () => {
    render(<VizPlayground />);
    pickIn('Drive chart state', 'Empty');
    expect(within(sec('sec-field-drives')).getByText('No drive data for this game.')).toBeTruthy();
    pickIn('Drive chart state', 'Dense');
    expect(within(sec('sec-field-drives')).getByText('8 drives')).toBeTruthy();
    pickIn('Throw zone state', 'Empty');
    expect(sec('sec-field-zones').querySelectorAll('.fv-panel')).toHaveLength(0);
    pickIn('Throw zone state', 'Dense');
    expect(sec('sec-field-zones').querySelectorAll('.fv-panel').length).toBeGreaterThanOrEqual(1);
    pickIn('Run gap state', 'Empty');
    expect(sec('sec-field-gaps').querySelectorAll('.fv-panel')).toHaveLength(0);
    pickIn('Run gap state', 'Dense');
    expect(sec('sec-field-gaps').querySelectorAll('.fv-panel').length).toBeGreaterThanOrEqual(1);
    pickIn('Route tree state', 'Empty');
    expect(within(sec('sec-field-routes')).getByText('No routes for this season.')).toBeTruthy();
    pickIn('Route tree state', 'Dense');
    expect(sec('sec-field-routes').querySelectorAll('dl').length).toBeGreaterThanOrEqual(1);
  });

  it('zones sparse shows a small-sample cell', () => {
    render(<VizPlayground />);
    pickIn('Throw zone state', 'Sparse');
    expect(within(sec('sec-field-zones')).getAllByText('Small sample').length).toBeGreaterThanOrEqual(1);
  });

  it('gap charted and not-charted fixtures show the hash notes', () => {
    render(<VizPlayground />);
    pickIn('Run gap state', 'Charted (hash L, box avg)');
    expect(within(sec('sec-field-gaps')).getAllByText('Ball spot: most common charted hash (L).').length).toBeGreaterThanOrEqual(1);
    expect(within(sec('sec-field-gaps')).getAllByText(/Average defenders in box/).length).toBeGreaterThanOrEqual(1);
    pickIn('Run gap state', 'Not charted');
    expect(within(sec('sec-field-gaps')).getAllByText('Illustrative: hash/box not charted.').length).toBeGreaterThanOrEqual(1);
  });

  it('drives live fixture shows the Live chip and caveat; Opp touchdown shows the TD return', () => {
    render(<VizPlayground />);
    pickIn('Drive chart state', 'Live (unverified)');
    const s = sec('sec-field-drives');
    expect(within(s).getByText('Live')).toBeTruthy();
    expect(within(s).getByText('Live drives come from ESPN play-by-play and are not yet checked against a live game.')).toBeTruthy();
    pickIn('Drive chart state', 'Opp touchdown');
    expect(within(s).getAllByText(/Turnover, returned for TD/).length).toBeGreaterThanOrEqual(1);
  });
});

describe('devRoutes', () => {
  it('returns the /dev/viz route when dev is on and null when off', () => {
    const el = devRoutes(true);
    expect(el).not.toBeNull();
    expect((el as { props: { path: string } }).props.path).toBe('/dev/viz');
    expect(devRoutes(false)).toBeNull();
  });

  it('with dev off, /dev/viz falls through to the catch-all redirect', () => {
    render(
      <MemoryRouter initialEntries={['/dev/viz']}>
        <Routes>
          <Route path="/scores" element={<p>scores page</p>} />
          {devRoutes(false)}
          <Route path="*" element={<Navigate to="/scores" replace />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByText('scores page')).toBeTruthy();
  });

  it('coverage shells lists all eight shells with both panels', () => {
    render(<VizPlayground />);
    const s = sec('sec-coverage-shells');
    expect(s.textContent).toContain('Development only. Synthetic fixture.');
    expect(within(s).getAllByRole('button').map((b) => b.textContent)).toEqual(['Empty', 'Sparse', 'Dense']);
    for (const k of ['cover-0', 'cover-1', 'cover-2', '2-man', 'cover-3', 'cover-4', 'cover-6', 'cover-9']) {
      const e = within(screen.getByTestId(`cov-shell-${k}`));
      expect(e.getAllByRole('heading', { level: 4, name: /^4 rushers/ }).length).toBeGreaterThan(0);
      expect(e.getAllByRole('heading', { level: 4, name: /^5 or more rushers/ }).length).toBeGreaterThan(0);
      expect(screen.getByTestId(`cov-shell-${k}`).textContent).toContain('7 in coverage');
      expect(screen.getByTestId(`cov-shell-${k}`).textContent).toContain('6 in coverage');
    }
    expect(screen.getByTestId('cov-shell-cover-6').textContent).toContain('provisional (owner review)');
    expect(screen.getByTestId('cov-shell-cover-3').textContent).not.toContain('provisional');
  });

  it('coverage shells empty and sparse states render without errors', () => {
    render(<VizPlayground />);
    const s = sec('sec-coverage-shells');
    fireEvent.click(within(s).getByRole('button', { name: 'Empty' }));
    expect(within(s).getAllByText(/No Cover 3 dropbacks/).length).toBe(1);
    fireEvent.click(within(s).getByRole('button', { name: 'Sparse' }));
    expect(within(s).getAllByRole('heading', { level: 4 }).length).toBeGreaterThanOrEqual(16);
  });

  it('scene registry section shows valid specs and each error case', () => {
    render(<VizPlayground />);
    const reg = sec('sec-scene-registry');
    expect(within(reg).getAllByTestId('registry-valid')).toHaveLength(5);
    expect(reg.querySelectorAll('svg.viz-court').length).toBe(5);
    expect(reg.querySelector('.viz-density')).not.toBeNull();
    // The density group has no inert label of its own inside a presentational image (WR-05).
    expect(reg.querySelector('.viz-density[aria-label], .viz-density[role="group"]')).toBeNull();
    const errs = within(reg).getAllByTestId('registry-error').map((e) => e.textContent ?? '');
    expect(errs).toHaveLength(4);
    expect(errs[0]).toContain('surface');
    expect(errs[1]).toContain('allowed: zone, points, hex, annotation, legend');
    expect(errs[2]).toContain('allowed: zone, points, hex, annotation, legend');
    expect(errs[2]).not.toMatch(/allowed:[^"]*density/);
    expect(errs[3]).toContain('"x"');
  }, 20_000);
});
