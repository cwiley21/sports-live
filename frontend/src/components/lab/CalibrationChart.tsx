import { CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis, ZAxis } from 'recharts';

export interface CalibrationBinProps {
  lo: number;
  hi: number;
  n: number;
  mean_p: number | null;
  frac_pos: number | null;
}

const pct = (v: number | null | undefined, d = 1) =>
  typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(d)}%` : 'unavailable';

/** Predicted probability against observed frequency, with a perfect-calibration reference and a native table. */
export function CalibrationChart({ bins }: { bins: CalibrationBinProps[] }) {
  const pts = bins
    .filter((b) => b.n > 0 && typeof b.mean_p === 'number' && typeof b.frac_pos === 'number')
    .map((b) => ({ x: b.mean_p as number, y: b.frac_pos as number, n: b.n }));
  if (bins.length === 0) return null;
  return (
    <section className="lab-chart" aria-label="Calibration">
      <h3 className="lab-h">Calibration</h3>
      <div className="lab-chart__row">
        <figure className="lab-chart__fig" role="img" aria-label="Calibration chart: predicted probability against observed frequency, with the perfect calibration diagonal">
          <ResponsiveContainer width="100%" height={280}>
            <ComposedChart data={pts} margin={{ top: 8, right: 16, bottom: 24, left: 0 }}>
              <CartesianGrid stroke="var(--border-subtle)" strokeDasharray="2 4" />
              <XAxis
                type="number"
                dataKey="x"
                domain={[0, 1]}
                ticks={[0, 0.2, 0.4, 0.6, 0.8, 1]}
                tickFormatter={(v: number) => `${Math.round(v * 100)}%`}
                tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                stroke="var(--border-subtle)"
                label={{ value: 'Predicted probability', position: 'insideBottom', offset: -12, fill: 'var(--text-secondary)', fontSize: 11 }}
              />
              <YAxis
                type="number"
                dataKey="y"
                domain={[0, 1]}
                ticks={[0, 0.2, 0.4, 0.6, 0.8, 1]}
                width={44}
                tickFormatter={(v: number) => `${Math.round(v * 100)}%`}
                tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
                stroke="var(--border-subtle)"
              />
              <ZAxis type="number" dataKey="n" range={[50, 260]} />
              <Tooltip
                contentStyle={{
                  background: 'var(--bg-elevated)',
                  border: '1px solid var(--border-light)',
                  borderRadius: 8,
                  color: 'var(--text-primary)',
                  fontSize: 11,
                }}
                formatter={(v, name) => [name === 'n' ? String(v) : pct(Number(v)), name === 'x' ? 'Predicted' : name === 'y' ? 'Observed' : 'Games']}
              />
              <ReferenceLine
                segment={[
                  { x: 0, y: 0 },
                  { x: 1, y: 1 },
                ]}
                stroke="var(--accent-blue)"
                strokeDasharray="6 4"
                strokeWidth={2}
                ifOverflow="visible"
                label={{ value: 'Perfect calibration', position: 'insideTopLeft', fill: 'var(--accent-blue)', fontSize: 11 }}
              />
              <Line type="linear" dataKey="y" stroke="var(--accent-green)" strokeWidth={2} dot={false} isAnimationActive={false} legendType="line" />
              <Scatter name="Model (marker size is games in bin)" dataKey="y" fill="var(--accent-green)" shape="circle" isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
          <figcaption className="lab-hint">
            Solid green line with round markers: model, marker size shows games in the bin. Dashed blue line: perfect calibration.
          </figcaption>
        </figure>
        <div className="lab-scroll">
          <table className="lab-table">
            <caption>Calibration bins</caption>
            <thead>
              <tr>
                <th scope="col">Bin</th>
                <th scope="col">Games</th>
                <th scope="col">Mean predicted</th>
                <th scope="col">Observed</th>
              </tr>
            </thead>
            <tbody>
              {bins.map((b, i) => (
                <tr key={i}>
                  <th scope="row">
                    {pct(b.lo, 0)} to {pct(b.hi, 0)}
                  </th>
                  <td>{b.n.toLocaleString()}</td>
                  <td>{b.n > 0 ? pct(b.mean_p) : 'no games'}</td>
                  <td>{b.n > 0 ? pct(b.frac_pos) : 'no games'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
