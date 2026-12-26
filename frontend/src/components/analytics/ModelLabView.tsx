import { useQuery } from '@tanstack/react-query';
import { gameInsightsAPI } from '../../api/gameInsights';
import { CalibrationChart } from '../lab/CalibrationChart';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import '../../styles/Swiss.css';

export function ModelLabView({ sport }: { sport: 'nfl' | 'nba' }) {
  const q = useQuery({
    queryKey: ['public-model-lab', sport],
    queryFn: () => gameInsightsAPI.publicModelLab(sport),
    staleTime: 300_000,
  });

  if (q.isPending) return <AxSkeleton label="Loading model lab" />;
  if (q.isError || !q.data) {
    return <AxError message="Model Lab is unavailable right now." onRetry={() => void q.refetch()} />;
  }

  const lab = q.data;
  const brierRaw = lab.model && lab.elo ? Math.round((lab.model.brier - lab.elo.brier) * 10000) / 10000 : null;
  const llRaw = lab.model && lab.elo ? Math.round((lab.model.logloss - lab.elo.logloss) * 10000) / 10000 : null;
  const accRaw = lab.model && lab.elo ? Math.round((lab.model.accuracy - lab.elo.accuracy) * 10000) / 10000 : null;
  const fmtDelta = (d: number) => `${d > 0 ? '+' : ''}${d.toFixed(4)}`;
  const toneClass = (better: boolean | null, prefix = '') =>
    better === null ? '' : better ? `${prefix}pos` : `${prefix}neg`;
  const brierBetter = brierRaw === null || brierRaw === 0 ? null : brierRaw < 0;
  const llBetter = llRaw === null || llRaw === 0 ? null : llRaw < 0;
  const accBetter = accRaw === null || accRaw === 0 ? null : accRaw > 0;

  return (
    <div className="sw-model-lab" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <section className="sw-kpi-row" aria-label="Model Lab summary">
        <div className="sw-kpi">
          <div className="sw-kpi-label">Walk-forward games</div>
          <div className="sw-kpi-value">{lab.n_total > 0 ? lab.n_total.toLocaleString() : '—'}</div>
          <div className="sw-kpi-sub">
            {lab.seasons.length === 2 ? `Seasons ${lab.seasons[0]}–${lab.seasons[1]}` : 'Pending backtest export'}
          </div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Model Brier score</div>
          <div className={`sw-kpi-value ${toneClass(brierBetter)}`.trim()}>
            {lab.model ? lab.model.brier.toFixed(4) : '—'}
          </div>
          <div className="sw-kpi-sub">
            {brierRaw !== null ? `${fmtDelta(brierRaw)} vs Elo baseline (lower is better)` : 'No backtest rows yet'}
          </div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Log loss</div>
          <div className={`sw-kpi-value ${toneClass(llBetter)}`.trim()}>
            {lab.model ? lab.model.logloss.toFixed(4) : '—'}
          </div>
          <div className="sw-kpi-sub">
            {llRaw !== null ? `${fmtDelta(llRaw)} vs Elo baseline` : 'No backtest rows yet'}
          </div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Live track record</div>
          <div className="sw-kpi-value">{lab.live.n_graded} graded</div>
          <div className="sw-kpi-sub">
            {lab.live.avg_brier != null ? `Avg Brier ${lab.live.avg_brier.toFixed(4)}. ` : ''}
            CLV requires pre-kickoff closing odds.
          </div>
        </div>
      </section>

      <div className={lab.bins.length > 0 ? 'sw-grid-lab' : undefined}>
        {lab.bins.length > 0 && (
          <section className="sw-card sw-cal">
            <CalibrationChart bins={lab.bins} />
          </section>
        )}

        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {lab.model && (
            <section className="sw-card">
              <div className="sw-card-head">
                <h3 className="sw-card-title">Baseline comparison</h3>
                <span className="sw-card-sub">Out-of-sample, n={lab.n_total.toLocaleString()}</span>
              </div>
              <table className="sw-table">
                <thead>
                  <tr>
                    <th>Model / Baseline</th>
                    <th className="r">Brier ↓</th>
                    <th className="r">Log Loss ↓</th>
                    <th className="r">Acc ↑</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className="sw-strong">{sport.toUpperCase()} Win Probability</td>
                    <td className={`r ${toneClass(brierBetter, 'sw-')}`.trim()}>{lab.model.brier.toFixed(4)}</td>
                    <td className={`r ${toneClass(llBetter, 'sw-')}`.trim()}>{lab.model.logloss.toFixed(4)}</td>
                    <td className={`r ${toneClass(accBetter, 'sw-')}`.trim()}>{(lab.model.accuracy * 100).toFixed(1)}%</td>
                  </tr>
                  {lab.elo && (
                    <tr>
                      <td>Elo Baseline</td>
                      <td className="r">{lab.elo.brier.toFixed(4)}</td>
                      <td className="r">{lab.elo.logloss.toFixed(4)}</td>
                      <td className="r">{(lab.elo.accuracy * 100).toFixed(1)}%</td>
                    </tr>
                  )}
                  {lab.always_home && (
                    <tr>
                      <td className="sw-dim">Always Home</td>
                      <td className="r sw-dim">{lab.always_home.brier.toFixed(4)}</td>
                      <td className="r sw-dim">{lab.always_home.logloss.toFixed(4)}</td>
                      <td className="r sw-dim">{(lab.always_home.accuracy * 100).toFixed(1)}%</td>
                    </tr>
                  )}
                  <tr>
                    <td className="sw-dim">Closing No-Vig Market</td>
                    <td className="r sw-dim">{lab.market ? lab.market.brier.toFixed(4) : '—'}</td>
                    <td className="r sw-dim">{lab.market ? lab.market.logloss.toFixed(4) : '—'}</td>
                    <td className="r sw-dim">
                      {lab.market ? `${(lab.market.accuracy * 100).toFixed(1)}%` : 'Pending'}
                    </td>
                  </tr>
                </tbody>
              </table>
            </section>
          )}

          <section className="sw-card">
            <div className="sw-card-head">
              <h3 className="sw-card-title">Published models</h3>
              <span className="sw-card-sub">Frozen versions, public view</span>
            </div>
            {lab.models.length === 0 ? (
              <p className="ax-note">No frozen {sport.toUpperCase()} models published yet.</p>
            ) : (
              <table className="sw-table">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Target</th>
                    <th className="r">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {lab.models.map((m) => (
                    <tr key={m.id}>
                      <td>
                        <div className="sw-strong">{m.name}</div>
                        <div className="sw-dim" style={{ fontSize: 10.5 }}>{m.summary}</div>
                      </td>
                      <td>{m.target}</td>
                      <td className="r">
                        <span
                          className={`sw-tag ${
                            m.status === 'live' ? 'pos' : m.status === 'provisional' ? 'warn' : ''
                          }`}
                        >
                          {m.status === 'live'
                            ? 'Live'
                            : m.status === 'provisional'
                              ? 'Provisional'
                              : 'Backtest only'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="sw-dim" style={{ fontSize: 10.5, margin: '10px 0 0', lineHeight: 1.5 }}>
              Model predictions are read-only and never alter pick settlement. Closing-line value (CLV) appears once T-60 close snapshots are stored.
            </p>
          </section>
        </div>
      </div>
    </div>
  );
}
