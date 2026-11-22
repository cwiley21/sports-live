import type { PreviewRow } from '../../api/sportradarPreview';
import { TableWrap } from '../admin/TableWrap';
import { fmtDate, fmtDateTime } from '../admin/adminFormat';
import { formatSample, formatValue } from './previewFormat';

export function PreviewTable({ rows, loading }: { rows: PreviewRow[]; loading: boolean }) {
  return (
    <TableWrap minWidth={880} caption="Sportradar NBA values">
      <table className="admin-table">
        <thead>
          <tr>
            <th>Entity</th>
            <th>Metric</th>
            <th>Value</th>
            <th>League</th>
            <th>Sample</th>
            <th>Fetched</th>
            <th>Version</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {loading
            ? [0, 1, 2, 3].map((i) => (
                <tr key={`sk-${i}`}>
                  <td colSpan={8}>
                    <div className="skeleton-block" style={{ height: 36 }} />
                  </td>
                </tr>
              ))
            : rows.map((r) => (
                <tr key={`${r.entity_key}:${r.metric_key}:${r.period_key}`}>
                  <th scope="row" className="admin-table__sticky" title={r.entity_name}>
                    {r.entity_name}
                    {r.entity_type === 'player' && r.team_alias ? ` (${r.team_alias})` : ''}
                  </th>
                  <td>{r.metric_key}</td>
                  <td>
                    <strong>{formatValue(r.value, r.unit)}</strong>
                  </td>
                  <td>
                    {r.league_avg === null ? 'Not enough values' : formatValue(r.league_avg, r.unit)}
                  </td>
                  <td>
                    {formatSample(r.sample_size, r.sample_unit)}
                    {r.below_min_sample ? (
                      <span className="admin-stat-note" title={`Below the ${r.min_sample} minimum: ranked last and left out of the league average`}>
                        {' '}· small sample
                      </span>
                    ) : null}
                  </td>
                  <td title={fmtDateTime(r.fetched_at)}>{fmtDate(r.fetched_at)}</td>
                  <td>
                    <span className="admin-stat-note">v{r.calc_version}</span>
                  </td>
                  <td>
                    {r.is_stale ? <span className="admin-badge admin-badge--warn">Stale</span> : null}
                    {r.teams_stored < 30 ? (
                      <span className="admin-badge admin-badge--warn">Partial season</span>
                    ) : null}
                  </td>
                </tr>
              ))}
        </tbody>
      </table>
    </TableWrap>
  );
}
