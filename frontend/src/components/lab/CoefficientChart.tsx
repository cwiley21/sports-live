import { Bar, BarChart, Cell, ReferenceLine, ResponsiveContainer, XAxis, YAxis } from 'recharts';

export interface CoefficientItem {
  feature: string;
  value: number;
}

interface TickProps {
  x?: number;
  y?: number;
  payload?: { value?: string };
}

/** Wrap long names at underscores onto up to three lines. */
function wrapName(name: string, width = 18): string[] {
  const parts = name.split('_');
  const lines: string[] = [];
  let cur = '';
  for (const p of parts) {
    const next = cur ? `${cur}_${p}` : p;
    if (next.length > width && cur) {
      lines.push(cur);
      cur = p;
    } else cur = next;
  }
  if (cur) lines.push(cur);
  return lines.slice(0, 3);
}

function Tick({ x = 0, y = 0, payload }: TickProps) {
  const lines = wrapName(String(payload?.value ?? ''));
  return (
    <text x={x - 4} y={y - ((lines.length - 1) * 6)} textAnchor="end" fill="var(--text-secondary)" fontSize={11}>
      {lines.map((l, i) => (
        <tspan key={i} x={x - 4} dy={i === 0 ? 4 : 12}>
          {l}
        </tspan>
      ))}
    </text>
  );
}

/** Signed standardized coefficients (linear family) or normalized gain importance (trees), with a native table. */
export function CoefficientChart({
  items,
  method,
  intercept,
}: {
  items: CoefficientItem[];
  method: string | null | undefined;
  intercept?: number | null;
}) {
  const data = items.filter((i) => typeof i.value === 'number' && Number.isFinite(i.value));
  if (data.length === 0) return null;
  const height = Math.max(160, data.length * 40 + 40);
  return (
    <section className="lab-chart" aria-label="Feature effects">
      <h3 className="lab-h">Feature effects</h3>
      <p className="lab-hint">{method ?? 'Method unavailable'}</p>
      {typeof intercept === 'number' && Number.isFinite(intercept) ? (
        <p className="lab-hint">Intercept: {intercept.toFixed(4)}</p>
      ) : null}
      <div className="lab-chart__row">
        <div className="lab-chart__fig" role="img" aria-label={`Bar chart of ${data.length} feature values. ${method ?? ''}`}>
          <ResponsiveContainer width="100%" height={height}>
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 40, bottom: 4, left: 8 }}>
              <XAxis type="number" tick={{ fill: 'var(--text-muted)', fontSize: 11 }} stroke="var(--border-subtle)" />
              <YAxis type="category" dataKey="feature" width={130} interval={0} tick={<Tick />} stroke="var(--border-subtle)" />
              <ReferenceLine x={0} stroke="var(--text-secondary)" />
              <Bar
                dataKey="value"
                isAnimationActive={false}
                label={{ position: 'right', fill: 'var(--text-primary)', fontSize: 11, formatter: (v: unknown) => (typeof v === 'number' ? v.toFixed(3) : '') }}
              >
                {data.map((d, i) => (
                  <Cell
                    key={i}
                    fill={d.value < 0 ? 'var(--accent-blue)' : 'var(--accent-green)'}
                    stroke={d.value < 0 ? 'var(--accent-blue)' : 'var(--accent-green)'}
                    strokeDasharray={d.value < 0 ? '4 2' : undefined}
                  />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          <p className="lab-hint">Green solid bars are positive values; blue dashed-outline bars are negative.</p>
        </div>
        <div className="lab-scroll">
          <table className="lab-table">
            <caption>Feature values</caption>
            <thead>
              <tr>
                <th scope="col">Feature</th>
                <th scope="col">Value</th>
                <th scope="col">Direction</th>
              </tr>
            </thead>
            <tbody>
              {data.map((d) => (
                <tr key={d.feature}>
                  <th scope="row">{d.feature}</th>
                  <td>{d.value > 0 ? '+' : ''}{d.value.toFixed(4)}</td>
                  <td>{d.value < 0 ? 'Negative' : d.value > 0 ? 'Positive' : 'Zero'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
