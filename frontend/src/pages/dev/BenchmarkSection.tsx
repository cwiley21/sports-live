// Dev-only benchmark (ADV-04). Rendered only when import.meta.env.DEV is true, from /dev/viz.
// It calls ScatterPlot, HexUnderlay and DensityPlot directly (not NbaShotChart), so the 10,000-event case
// bypasses the production 2,500 point cap. Every measured step runs from the Run button's click handler
// through flushSync; nothing here is measured in an effect (StrictMode double-invokes effects in development).
import { useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { createRoot, type Root } from 'react-dom/client';
import { BasketballCourt, HexHighlight, HexUnderlay, NBA_SMALL_SAMPLE, ScatterPlot, hexbin } from '../../viz';
import { DensityPlot } from '../../viz/plots/DensityPlot';
import { DENSITY_CONFIG } from '../../viz/plots/density';
import { benchmarkEvents, type BenchmarkShot } from '../../dev-fixtures/benchmarkFixtures';
import { Section } from './Section';
import {
  METRICS, MISSING, SIZES, SURFACES, emptyRows, formatMs, formatResultsMarkdown, formatSize, median, timeCommit,
  timePaint, type BenchmarkRow, type Surface,
} from './benchmarkTiming';

export const BENCH_TITLE = 'Benchmark (development only, synthetic fixture)';
export const BENCH_NOTE = 'Development only. Measures this browser. Results are not saved.';
export const BENCH_CAPTION = 'Benchmark results (ms, median of 5 runs)';
export const BENCH_CAP_NOTE = '10,000 events is above the production cap of 2,500. It measures the plot, not the page.';
export const COPY_FAILED = 'Copy failed. Select the table and copy it manually.';
const ROW_LIST_LIMIT = 20;
const IDLE = 'No active item';

interface HarnessProps { events: readonly BenchmarkShot[] }

const Court = ({ children, underlay }: { children?: React.ReactNode; underlay?: React.ReactNode }) => (
  <div className="axn-court">
    <BasketballCourt title="Benchmark court" description="Benchmark court" decorative underlay={underlay}>
      {children}
    </BasketballCourt>
  </div>
);

function PointsHarness({ events }: HarnessProps) {
  const [active, setActive] = useState<number | null>(null);
  // Memoized on events so an interaction re-render does not redo the split (DensityPlot is memoized too, so
  // the surfaces are compared fairly; WR-04).
  const makes = useMemo(() => events.filter((e) => e.made), [events]);
  const misses = useMemo(() => events.filter((e) => !e.made), [events]);
  return (
    <div>
      <Court><ScatterPlot primary={makes} secondary={misses} /></Court>
      <p data-bm-readout>{active === null ? IDLE : `Event ${active + 1}`}</p>
      <table>
        <tbody>
          {events.slice(0, ROW_LIST_LIMIT).map((e, i) => (
            <tr key={i} tabIndex={0} data-bm-target={i === 0 ? '' : undefined} className={active === i ? 'is-highlighted' : undefined}
              onFocus={() => setActive(i)} onBlur={() => setActive((a) => (a === i ? null : a))}>
              <th scope="row">{i + 1}</th><td>{e.x.toFixed(1)}</td><td>{e.y.toFixed(1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function HexHarness({ events }: HarnessProps) {
  const [active, setActive] = useState<string | null>(null);
  // Memoized on events: binning must not rerun on an interaction re-render (WR-04).
  const { bins, nmax } = useMemo(() => {
    const b = hexbin(events).bins;
    return { bins: b, nmax: b.reduce((m, x) => Math.max(m, x.fga), 1) };
  }, [events]);
  return (
    <div>
      <Court underlay={<HexUnderlay bins={bins} nmax={nmax} minSample={NBA_SMALL_SAMPLE} />}>
        <HexHighlight bins={bins} nmax={nmax} activeKey={active} />
      </Court>
      <p data-bm-readout>{active === null ? IDLE : `Hex ${active}`}</p>
      <table>
        <tbody>
          {bins.map((b, i) => (
            <tr key={b.key} tabIndex={0} data-bm-target={i === 0 ? '' : undefined} className={active === b.key ? 'is-highlighted' : undefined}
              onFocus={() => setActive(b.key)} onBlur={() => setActive((a) => (a === b.key ? null : a))}>
              <th scope="row">{b.key}</th><td>{b.fga}</td><td>{b.made}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function DensityHarness({ events }: HarnessProps) {
  const [band, setBand] = useState<number | null>(null);
  return (
    <div>
      <Court underlay={<DensityPlot points={events} mode="normalized" highlightBand={band} />} />
      <p data-bm-readout>{band === null ? IDLE : `Band ${band + 1} outlined`}</p>
      <ul>
        {DENSITY_CONFIG.fractions.map((f, i) => (
          <li key={f}>
            <button type="button" data-bm-target={i === 0 ? '' : undefined} onFocus={() => setBand(i)} onBlur={() => setBand(null)}>
              {`${Math.round(f * 100)}% of the peak or more`}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

const HARNESS: Record<Surface, (p: HarnessProps) => React.ReactElement> = {
  Points: PointsHarness, Hex: HexHarness, Density: DensityHarness,
};

const macrotask = () => new Promise<void>((r) => setTimeout(r, 0));

function makeHost(attached: boolean): { host: HTMLElement; root: Root; dispose: () => void } {
  const host = document.createElement('div');
  if (attached) {
    // Paint needs a laid-out tree, so the paint mount is attached off-screen. Other mounts stay detached.
    host.style.cssText = 'position:absolute;left:-99999px;top:0;width:640px';
    document.body.appendChild(host);
  }
  const root = createRoot(host);
  return { host, root, dispose: () => { root.unmount(); host.remove(); } };
}

/** One full run for one cell. All steps are synchronous commits through flushSync. */
async function runOnce(surface: Surface, size: number) {
  const H = HARNESS[surface];
  const first = benchmarkEvents(size, 1);
  const second = benchmarkEvents(size, 2);
  // Both hosts are released in finally, so a throwing run (for example the readout check) cannot leak React
  // roots or off-screen DOM nodes across the remaining runs (WR-06).
  const hosts: ReturnType<typeof makeHost>[] = [];
  try {
    const a = makeHost(false);
    hosts.push(a);
    const initial = timeCommit(() => a.root.render(<H events={first} />));
    const update = timeCommit(() => a.root.render(<H events={second} />));
    const readout = a.host.querySelector('[data-bm-readout]');
    const target = a.host.querySelector('[data-bm-target]');
    const before = readout?.textContent;
    // One dispatched focus event (focusin is what React's onFocus listens to), timed until the readout DOM has updated.
    const interaction = timeCommit(() => { target?.dispatchEvent(new FocusEvent('focusin', { bubbles: true })); });
    if (!readout || !target || readout.textContent === before) {
      throw new Error(`Interaction did not update the readout (${surface}, ${size})`);
    }
    flushSync(() => a.root.unmount());
    a.host.remove();
    await macrotask();
    const b = makeHost(true);
    hosts.push(b);
    const paint = await timePaint(() => b.root.render(<H events={first} />));
    return { initial, update, interaction, paint };
  } finally {
    for (const h of hosts) {
      try { h.dispose(); } catch { /* already unmounted */ }
    }
  }
}

interface Props { runs?: number; sizes?: readonly number[] }

export function BenchmarkSection({ runs = 5, sizes = SIZES }: Props = {}) {
  const [rows, setRows] = useState<BenchmarkRow[]>(emptyRows);
  const [running, setRunning] = useState(false);
  const [status, setStatus] = useState('');
  const measured = useRef('');
  if (!import.meta.env.DEV) return null;

  async function run() {
    setRunning(true);
    setRows(emptyRows());
    try {
      for (const surface of SURFACES) {
        for (const size of sizes) {
          setStatus(`Running ${surface}, ${formatSize(size)} events.`);
          await macrotask();
          const samples = { initial: [] as number[], update: [] as number[], interaction: [] as number[], paint: [] as number[] };
          for (let i = 0; i < runs; i += 1) {
            const r = await runOnce(surface, size);
            samples.initial.push(r.initial);
            samples.update.push(r.update);
            samples.interaction.push(r.interaction);
            samples.paint.push(r.paint);
          }
          const cell = {
            initial: median(samples.initial), update: median(samples.update),
            interaction: median(samples.interaction), paint: median(samples.paint),
          };
          setRows((prev) => prev.map((row) => (row.surface === surface && row.size === size ? { ...row, ...cell } : row)));
        }
      }
      measured.current = new Date().toISOString();
      setStatus('Benchmark complete.');
    } catch (e) {
      setStatus(`Benchmark stopped: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRunning(false);
    }
  }

  async function copy() {
    const when = measured.current || new Date().toISOString();
    const env = `Browser: ${navigator.userAgent}, viewport ${window.innerWidth} x ${window.innerHeight}px, measured ${when}`;
    try {
      await navigator.clipboard.writeText(formatResultsMarkdown(rows, env));
      setStatus('Copied.');
    } catch {
      setStatus(COPY_FAILED);
    }
  }

  return (
    <Section id="sec-benchmark" title={BENCH_TITLE}>
      <p className="viz-pg-note">{BENCH_NOTE}</p>
      <div className="viz-pg-controls">
        <button type="button" disabled={running} onClick={() => { void run(); }}>Run benchmark</button>
        <button type="button" onClick={() => { void copy(); }}>Copy results</button>
      </div>
      <p role="status">{status}</p>
      <table className="ax-table" data-testid="benchmark-table">
        <caption>{BENCH_CAPTION}</caption>
        <thead>
          <tr>
            <th scope="col">Surface and events</th>
            {METRICS.map((m) => <th key={m} scope="col">{m}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.surface}-${r.size}`}>
              <th scope="row">{`${r.surface}, ${formatSize(r.size)}`}</th>
              {[r.initial, r.update, r.interaction, r.paint].map((v, i) => <td key={i}>{v === null ? MISSING : formatMs(v)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="viz-pg-note">{BENCH_CAP_NOTE}</p>
    </Section>
  );
}
