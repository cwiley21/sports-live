import type { BinaryScore, ContinuousScore, FoldRow, RunResults } from '../../api/labClient';
import { fmtCi, fmtInt, fmtNum, fmtPct, fmtUnit } from './format';

const NA = 'Comparison unavailable';
const BINARY_ROWS: Array<[string, string]> = [
  ['model', 'Model'],
  ['market', 'Market'],
  ['elo', 'Elo'],
  ['const', 'Always home'],
];

function BinaryTable({ caption, data }: { caption: string; data: Record<string, BinaryScore | null> }) {
  return (
    <div className="lab-scroll">
      <table className="lab-table">
        <caption>{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Predictor</th>
            <th scope="col">Games</th>
            <th scope="col">Brier</th>
            <th scope="col">Log loss</th>
            <th scope="col">Accuracy</th>
            <th scope="col">Accuracy 95% interval</th>
          </tr>
        </thead>
        <tbody>
          {BINARY_ROWS.map(([key, label]) => {
            const s = data[key];
            return (
              <tr key={key}>
                <th scope="row">{label}</th>
                {s ? (
                  <>
                    <td>{fmtInt(s.n)}</td>
                    <td>{fmtNum(s.brier, 4)}</td>
                    <td>{fmtNum(s.log_loss, 4)}</td>
                    <td>{fmtPct(s.accuracy)}</td>
                    <td>
                      {Array.isArray(s.accuracy_ci) && s.accuracy_ci.length === 2
                        ? `${fmtPct(s.accuracy_ci[0])} to ${fmtPct(s.accuracy_ci[1])}`
                        : NA}
                    </td>
                  </>
                ) : (
                  <td colSpan={5}>{NA}</td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function ContinuousTable({ r }: { r: RunResults }) {
  const m = r.metrics?.model;
  const base = Object.entries(r.metrics?.baselines ?? {});
  const row = (label: string, s: ContinuousScore | null | undefined, model: boolean) => (
    <tr key={label}>
      <th scope="row">{label}</th>
      {s ? (
        <>
          <td>{fmtInt(s.n)}</td>
          <td>{fmtUnit(s.mae, 2, 'points')}</td>
          <td>{fmtUnit(s.rmse, 2, 'points')}</td>
          <td>{model ? fmtNum(s.r2_vs_train_mean, 3, true) : 'n/a'}</td>
        </>
      ) : (
        <td colSpan={4}>{NA}</td>
      )}
    </tr>
  );
  const diffs = Object.entries(r.metrics?.vs_baseline ?? {});
  return (
    <>
      <div className="lab-scroll">
        <table className="lab-table">
          <caption>Error against baselines</caption>
          <thead>
            <tr>
              <th scope="col">Predictor</th>
              <th scope="col">Games</th>
              <th scope="col">MAE</th>
              <th scope="col">RMSE</th>
              <th scope="col">R2 vs training mean</th>
            </tr>
          </thead>
          <tbody>
            {row('Model', m, true)}
            {base.map(([k, s]) => row(k, s, false))}
          </tbody>
        </table>
      </div>
      <div className="lab-scroll">
        <table className="lab-table">
          <caption>Model MAE minus baseline MAE</caption>
          <thead>
            <tr>
              <th scope="col">Baseline</th>
              <th scope="col">Games in common</th>
              <th scope="col">Difference</th>
              <th scope="col">95% interval</th>
            </tr>
          </thead>
          <tbody>
            {diffs.map(([k, d]) => (
              <tr key={k}>
                <th scope="row">{k}</th>
                {d && typeof d.mae_diff === 'number' ? (
                  <>
                    <td>{fmtInt(d.n_common)}</td>
                    <td>{fmtUnit(d.mae_diff, 2, 'points', true)}</td>
                    <td>{fmtCi(d.ci ?? null, 2, true, ' points').replace('95% interval ', '')}</td>
                  </>
                ) : (
                  <td colSpan={3}>{NA}</td>
                )}
              </tr>
            ))}
            {diffs.length === 0 ? (
              <tr>
                <td colSpan={4}>{NA}</td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
      <p className="lab-hint">A negative difference (negative means the model is closer) favors the model.</p>
    </>
  );
}

function foldStatus(f: FoldRow): string {
  const s = f.status ?? '';
  if (s === 'skipped' || s.startsWith('skipped')) return 'Skipped: too few training games or one outcome';
  if (s === 'ok' || s === 'done' || s === '') return 'Scored';
  return s.replace(/_/g, ' ');
}

export function ResultsTables({ r }: { r: RunResults }) {
  const continuous = r.target_kind === 'continuous' || (!!r.metrics && !r.overall);
  const seasons = Object.entries(r.by_season ?? {}).sort((a, b) => Number(a[0]) - Number(b[0]));
  const folds = r.folds ?? [];
  const incomplete = folds.filter((f) => (f.status ?? '').startsWith('skipped')).length || (r.skipped_folds ?? 0);
  const summarized = folds.some((f) => typeof f.n_folds === 'number' && f.block == null);
  const cov = Object.entries(r.feature_coverage ?? {});
  const covNotes = Object.entries(r.coverage ?? {}).filter(([, v]) => typeof v === 'number' || typeof v === 'string');

  return (
    <section className="lab-results" aria-label="Results tables">
      <h3 className="lab-h">Metrics</h3>
      {continuous ? (
        <ContinuousTable r={r} />
      ) : (
        <>
          {r.overall ? <BinaryTable caption="All predictions" data={r.overall} /> : <p>{NA}</p>}
          {r.common && Object.keys(r.common).length > 0 ? (
            <BinaryTable caption="Games with a market price" data={r.common} />
          ) : (
            <p className="muted">Games with a market price: {NA}</p>
          )}
        </>
      )}

      {!continuous && seasons.length > 0 ? (
        <div className="lab-scroll">
          <table className="lab-table">
            <caption>By season (model)</caption>
            <thead>
              <tr>
                <th scope="col">Season</th>
                <th scope="col">Games</th>
                <th scope="col">Brier</th>
                <th scope="col">Log loss</th>
                <th scope="col">Accuracy</th>
                <th scope="col">Market Brier</th>
              </tr>
            </thead>
            <tbody>
              {seasons.map(([season, v]) => {
                const m = v?.model;
                return (
                  <tr key={season}>
                    <th scope="row">{season}</th>
                    {m ? (
                      <>
                        <td>{fmtInt(m.n)}</td>
                        <td>{fmtNum(m.brier, 4)}</td>
                        <td>{fmtNum(m.log_loss, 4)}</td>
                        <td>{fmtPct(m.accuracy)}</td>
                        <td>{v?.market ? fmtNum(v.market.brier, 4) : NA}</td>
                      </>
                    ) : (
                      <td colSpan={5}>{NA}</td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}

      {folds.length > 0 ? (
        <>
          <h3 className="lab-h">Folds</h3>
          <p className="lab-hint">
            {fmtInt(folds.length)} rows{incomplete > 0 ? `; ${incomplete} skipped or incomplete` : ''}
            {summarized ? '; folds are summarized per season' : ''}.
          </p>
          <div className="lab-scroll">
            <table className="lab-table">
              <caption>Walk-forward folds</caption>
              <thead>
                <tr>
                  <th scope="col">Season</th>
                  <th scope="col">Block</th>
                  <th scope="col">Cutoff</th>
                  <th scope="col">Training rows</th>
                  <th scope="col">Test rows</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {folds.map((f, i) => (
                  <tr key={`${f.season ?? 'x'}-${f.block ?? i}-${i}`}>
                    <th scope="row">{f.season ?? 'unavailable'}</th>
                    <td>{f.block ?? (typeof f.n_folds === 'number' ? `${f.n_folds} folds` : 'n/a')}</td>
                    <td>{f.cutoff ? String(f.cutoff).slice(0, 10) : 'n/a'}</td>
                    <td>{fmtInt(f.n_train)}</td>
                    <td>{fmtInt(f.n_test)}</td>
                    <td>{foldStatus(f)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}

      {cov.length > 0 || covNotes.length > 0 ? (
        <>
          <h3 className="lab-h">Coverage</h3>
          <ul className="lab-list">
            {cov.map(([k, v]) => (
              <li key={k}>
                {k.replace(/_/g, ' ')}: {fmtPct(v)} of rows have a value
              </li>
            ))}
            {covNotes.map(([k, v]) => (
              <li key={`c-${k}`}>
                {k.replace(/_/g, ' ')}: {typeof v === 'number' && v <= 1 && v >= 0 ? fmtPct(v) : String(v)}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </section>
  );
}
