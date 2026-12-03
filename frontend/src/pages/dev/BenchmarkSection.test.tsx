import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor, within } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { BenchmarkSection, BENCH_CAP_NOTE, COPY_FAILED } from './BenchmarkSection';

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const bodyCells = () => Array.from(screen.getByTestId('benchmark-table').querySelectorAll('tbody td'));
const run = () => fireEvent.click(screen.getByRole('button', { name: 'Run benchmark' }));

describe('BenchmarkSection', () => {
  it('shows heading, note, caption, 9 rows, 4 metric columns and dashes before a run', () => {
    render(<BenchmarkSection />);
    expect(screen.getByRole('heading', { level: 2 }).textContent).toContain('Benchmark (development only, synthetic fixture)');
    expect(screen.getByText('Development only. Measures this browser. Results are not saved.')).toBeTruthy();
    const table = screen.getByRole('table');
    expect(within(table).getByText('Benchmark results (ms, median of 5 runs)')).toBeTruthy();
    expect(table.querySelectorAll('tbody tr')).toHaveLength(9);
    expect(Array.from(table.querySelectorAll('thead th')).map((t) => t.textContent)).toEqual(
      ['Surface and events', 'Initial render', 'Update', 'Interaction', 'Paint']);
    const cells = bodyCells();
    expect(cells).toHaveLength(36);
    expect(cells.every((c) => c.textContent === '—')).toBe(true);
    expect(screen.getAllByText(BENCH_CAP_NOTE)).toHaveLength(1);
  });

  it('fills every cell with a finite number, drives interaction by focus, and finishes', async () => {
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => setTimeout(() => cb(0), 0));
    const types: string[] = [];
    const orig = EventTarget.prototype.dispatchEvent;
    vi.spyOn(EventTarget.prototype, 'dispatchEvent').mockImplementation(function (this: EventTarget, e: Event) {
      types.push(e.type);
      return orig.call(this, e);
    });
    render(<BenchmarkSection runs={1} />);
    run();
    types.length = 0; // the Run click itself is not part of the measured steps
    expect((screen.getByRole('button', { name: 'Run benchmark' }) as HTMLButtonElement).disabled).toBe(true);
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Benchmark complete.'), { timeout: 60000 });
    for (const c of bodyCells()) {
      expect(c.textContent).toMatch(/^\d+\.\d$/);
      expect(Number.isFinite(Number(c.textContent))).toBe(true);
    }
    expect(types).toContain('focusin');
    expect(types).not.toContain('click');
    expect((screen.getByRole('button', { name: 'Run benchmark' }) as HTMLButtonElement).disabled).toBe(false);
  }, 120000);

  it('removes its off-screen hosts when a run throws (WR-06)', async () => {
    vi.stubGlobal('requestAnimationFrame', () => { throw new Error('raf boom'); });
    const offscreen = () => Array.from(document.body.children).filter((el) => (el as HTMLElement).style.left === '-99999px');
    render(<BenchmarkSection runs={1} sizes={[100]} />);
    run();
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Benchmark stopped: raf boom'), { timeout: 30000 });
    expect(offscreen()).toHaveLength(0);
  }, 60000);

  it('copies Markdown with the environment line first, and reports a failed copy', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    render(<BenchmarkSection />);
    fireEvent.click(screen.getByRole('button', { name: 'Copy results' }));
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Copied.'));
    const md = writeText.mock.calls[0][0] as string;
    expect(md.split('\n')[0]).toMatch(/^Browser: .+, viewport \d+ x \d+px, measured \d{4}-/);
    expect(md.split('\n').filter((l) => l.startsWith('|'))).toHaveLength(11);
    writeText.mockRejectedValueOnce(new Error('no'));
    fireEvent.click(screen.getByRole('button', { name: 'Copy results' }));
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe(COPY_FAILED));
  });

  it('measures only from handlers: no effect hooks, Section from ./Section, cap note once', () => {
    const src = readFileSync(resolve(__dirname, 'BenchmarkSection.tsx'), 'utf8');
    expect(src.match(/useEffect/g)).toBeNull();
    expect(src).toContain("from './Section'");
    expect(src.split(BENCH_CAP_NOTE).length - 1).toBe(1);
  });
});
