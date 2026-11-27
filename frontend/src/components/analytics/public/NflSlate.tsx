import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import type { SlateResponse, SlateRow, TeamInfo } from '../../../api/nflAnalytics';
import { gamePath } from '../../../config/sports';
import { useNflTeams, useSlate } from '../../../hooks/useNflAnalytics';
import { TeamLogo } from '../../TeamLogo';
import { AxNumeralStrip, AxNumeralTile } from '../AxNumeralTile';
import { AxError, AxSkeleton } from '../AxStates';
import { SourceTag } from './SourceTag';
import '../../../styles/Analytics.css';

export const KEY_LINE =
  "Win % = model's chance the team wins · Market = odds-implied chance with the bookmaker margin removed · Edge = model minus market";
const BACKTEST_INFO =
  "Brier skill: how much better (positive) or worse (negative) the model's probabilities scored than the market's on the same games.";
const LIVE_EMPTY = 'Live record starts with the first official prediction this season.';
const ERROR_TEXT = 'The slate is unavailable right now. Retry, or choose another week.';

const pctText = (v: number): string => `${Number.isInteger(v) ? v : v.toFixed(1)}%`;
const edgeText = (v: number): string => {
  const r = Number(v.toFixed(1));
  return `${r < 0 ? '-' : '+'}${Math.abs(r).toFixed(1)} pts`;
};

function kickoff(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' });
}

/** Click, tap and keyboard reachable one-line help (hover is not required). */
function InfoTip({ label, text }: { label: string; text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <span className="ax-info">
      <button
        type="button"
        className="ax-info__btn"
        aria-label={label}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') setOpen(false);
        }}
      >
        <span className="ax-info__glyph" aria-hidden="true">
          i
        </span>
      </button>
      {open ? (
        <div role="tooltip" className="ax-info__pop">
          <p>{text}</p>
        </div>
      ) : null}
    </span>
  );
}

function RecordStrip({ data }: { data: SlateResponse }) {
  const rec = data.record;
  if (!rec) return null;
  const live = rec.live;
  const bt = rec.backtest;
  return (
    <>
      <AxNumeralStrip>
        {live.empty ? (
          <div className="ax-numeral">
            <div className="ax-numeral__caption">Live record, {data.season}</div>
            <p className="ax-note ax-slate__empty-live">{LIVE_EMPTY}</p>
          </div>
        ) : (
          <AxNumeralTile
            lead
            value={`${live.won}-${live.lost}${live.accuracy_pct != null ? ` · ${pctText(live.accuracy_pct)}` : ''}`}
            caption={`Live record, ${data.season}`}
            reference={
              <span className="ax-slate__ref">
                <span className="ax-chip">{live.n} graded games</span>
                {live.provisional ? (
                  <>
                    <span className="ax-chip ax-slate__prov">Provisional</span>
                    <InfoTip label="What does provisional mean?" text={data.provisional_help} />
                  </>
                ) : null}
              </span>
            }
          />
        )}
        {bt.accuracy_pct != null ? (
          <AxNumeralTile
            index={1}
            value={pctText(bt.accuracy_pct)}
            caption={`Backtest, ${bt.window.replace('-', ' to ')}`}
            reference={
              <span className="ax-slate__ref">
                <span className="ax-chip">{bt.provisional_label ?? `${bt.n} games`}</span>
                <InfoTip label="About the backtest record" text={BACKTEST_INFO} />
              </span>
            }
          />
        ) : null}
      </AxNumeralStrip>
      {rec.disclosure ? <p className="ax-slate__disclosure">{rec.disclosure}</p> : null}
    </>
  );
}

/** Heading, record strip and key line: the top of the slate. */
export function SlateHeader({ season, week }: { season: number; week: number }) {
  const q = useSlate(season, week);
  const data = q.data && q.data.season === season && q.data.week === week ? q.data : null;
  return (
    <section className="ax-root ax-slate__head" aria-label="Model record">
      <h2 className="ax-slate__heading">This week&rsquo;s model slate</h2>
      {data ? <RecordStrip data={data} /> : null}
      <p className="ax-slate__key">{KEY_LINE}</p>
    </section>
  );
}

function ResultCell({ row }: { row: SlateRow }) {
  if (row.result === 'correct') {
    return (
      <span className="ax-slate__ok" aria-label="Model pick correct">
        ✓ Correct
      </span>
    );
  }
  if (row.result === 'missed') {
    return (
      <span className="ax-slate__miss" aria-label="Model pick missed">
        ✗ Missed
      </span>
    );
  }
  if (row.result === 'no_pick') return <span className="ax-slate__muted">{row.result_text ?? 'Final, no pick'}</span>;
  if (row.status === 'final' && row.source == null) {
    return <span className="ax-slate__muted">{row.result_text ?? 'No prediction was recorded for this game.'}</span>;
  }
  if (row.result_text) return <span className="ax-slate__muted">{row.result_text}</span>;
  return null;
}

const finalText = (r: SlateRow): string => `Final ${r.away_score ?? 0}-${r.home_score ?? 0}`;

function MatchupCell({ row, teams }: { row: SlateRow; teams: Map<string, TeamInfo> }) {
  const logo = (abbr: string | null) => (
    <TeamLogo
      logo={abbr ? teams.get(abbr)?.logo : null}
      logoDark={abbr ? teams.get(abbr)?.logo_dark : null}
      abbreviation={abbr}
      size={20}
    />
  );
  return (
    <span className="ax-slate__matchup">
      <span className="ax-slate__teams">
        {logo(row.away_abbr)}
        {row.away_abbr ?? '?'}
        <span className="ax-slate__muted" aria-label="at">
          @
        </span>
        {logo(row.home_abbr)}
        {row.home_abbr ?? '?'}
      </span>
      <span className="ax-slate__meta">{row.status === 'final' ? finalText(row) : kickoff(row.kickoff_utc)}</span>
    </span>
  );
}

function WinText({ row, focal }: { row: SlateRow; focal: boolean }) {
  if (row.win_pct == null || !row.pick_abbr) {
    return <span className="ax-slate__muted">Preview unavailable for this game.</span>;
  }
  return (
    <span className={`ax-slate__win${focal ? ' ax-slate__win--focal' : ''}`}>
      {row.pick_abbr} {pctText(row.win_pct)}
    </span>
  );
}

const marketText = (row: SlateRow) =>
  row.market_pct != null ? pctText(row.market_pct) : <span className="ax-slate__muted">Market odds unavailable</span>;
// Replayed rows come from the backtest, which stores no inputs, so they have no reason line: show a dash.
const whyText = (row: SlateRow) =>
  row.why ?? (row.source === 'preview' || row.source === 'official' ? 'Not enough input data for a reason.' : '—');
const rowName = (row: SlateRow): string => `${row.away_abbr ?? '?'} at ${row.home_abbr ?? '?'}`;

function SlateTable({ data, teams }: { data: SlateResponse; teams: Map<string, TeamInfo> }) {
  return (
    <div className="ax-table-wrap ax-slate__tablewrap">
      <table className="ax-table ax-slate__table">
        <caption className="ax-sr-only">NFL model slate, week {data.week}</caption>
        <thead>
          <tr>
            {['Matchup', 'Win %', 'Market', 'Edge', 'Why', 'Result', 'Tag'].map((h) => (
              <th key={h} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.rows.map((row, i) => (
            <tr key={row.game_id} className={row.edge_highlight ? 'ax-slate__row--edge' : undefined}>
              <td>
                {row.espn_id ? (
                  <Link
                    className="ax-slate__link"
                    to={gamePath('nfl', row.espn_id)}
                    aria-label={`Open game page, ${rowName(row)}`}
                  >
                    <MatchupCell row={row} teams={teams} />
                  </Link>
                ) : (
                  <MatchupCell row={row} teams={teams} />
                )}
              </td>
              <td>
                <WinText row={row} focal={i === 0} />
              </td>
              <td>{marketText(row)}</td>
              <td className="ax-slate__edge">{row.edge_pts != null ? edgeText(row.edge_pts) : ''}</td>
              <td className="ax-slate__why">{whyText(row)}</td>
              <td>
                <ResultCell row={row} />
              </td>
              <td>{row.source ? <SourceTag kind={row.source} hint={data.preview_hint} /> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CardBody({ row, teams, data }: { row: SlateRow; teams: Map<string, TeamInfo>; data: SlateResponse }) {
  return (
    <>
      <MatchupCell row={row} teams={teams} />
      <span className="ax-slate__pair">
        <span>
          <span className="ax-label">Win %</span>
          <br />
          <WinText row={row} focal={false} />
        </span>
        <span>
          <span className="ax-label">Market</span>
          <br />
          {marketText(row)}
        </span>
      </span>
      {row.edge_pts != null ? (
        <span className="ax-slate__edge">
          <span className="ax-label">Edge</span> {edgeText(row.edge_pts)}
        </span>
      ) : null}
      <span className="ax-slate__why">{whyText(row)}</span>
      <span className="ax-slate__foot">
        {row.source ? <SourceTag kind={row.source} hint={data.preview_hint} /> : null}
        <ResultCell row={row} />
      </span>
    </>
  );
}

function SlateCards({ data, teams }: { data: SlateResponse; teams: Map<string, TeamInfo> }) {
  return (
    <ul className="ax-slate__cards" aria-label={`NFL model slate, week ${data.week}`}>
      {data.rows.map((row) => (
        <li key={row.game_id} className={`ax-slate__card${row.edge_highlight ? ' ax-slate__row--edge' : ''}`}>
          {row.espn_id ? (
            <Link className="ax-slate__cardlink" to={gamePath('nfl', row.espn_id)}>
              <CardBody row={row} teams={teams} data={data} />
            </Link>
          ) : (
            <div className="ax-slate__cardlink">
              <CardBody row={row} teams={teams} data={data} />
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

/** The slate itself: loading, error, empty and the table / phone cards. */
export function SlateBody({ season, week }: { season: number; week: number }) {
  const q = useSlate(season, week);
  const teamsQ = useNflTeams();
  const teams = useMemo(() => new Map((teamsQ.data ?? []).map((t) => [t.abbr, t])), [teamsQ.data]);
  const data = q.data;
  // keepPreviousData rows stay visible, dimmed, until this week loads; they are the other week's rows.
  const stale = !!data && (data.season !== season || data.week !== week);

  if (!data) {
    if (q.isError) return <AxError message={ERROR_TEXT} onRetry={() => void q.refetch()} />;
    return <AxSkeleton label="Loading this week's slate" />;
  }
  if (!stale && (!data.model || data.rows.length === 0)) {
    return (
      <p className="gd-muted" role="status">
        No games found for this week.
      </p>
    );
  }
  return (
    <div className="ax-root ax-slate" aria-busy={stale ? 'true' : undefined}>
      {q.isError ? (
        <div role="alert" className="ax-slate__retry">
          <span>{ERROR_TEXT}</span>{' '}
          <button type="button" className="analytics-step" onClick={() => void q.refetch()}>
            Retry loading slate
          </button>
        </div>
      ) : null}
      <SlateTable data={data} teams={teams} />
      <SlateCards data={data} teams={teams} />
    </div>
  );
}

export function NflSlate({ season, week }: { season: number; week: number }) {
  return (
    <>
      <SlateHeader season={season} week={week} />
      <SlateBody season={season} week={week} />
    </>
  );
}
