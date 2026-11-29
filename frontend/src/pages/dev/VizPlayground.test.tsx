import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, Navigate, Route, Routes } from 'react-router-dom';
import { devRoutes } from '../../App';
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
    }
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
});
