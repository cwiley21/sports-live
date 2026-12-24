import type { Team } from '../../api/client';
import type { GameModel, GameModelsResponse } from '../../api/nflAnalytics';
import type { SportId } from '../../config/sports';
import { useNbaGameModels } from '../../hooks/useNbaPublic';
import { useGameModels } from '../../hooks/useNflAnalytics';
import { AxChip } from '../analytics/AxChip';
import { AxNumeralStrip, AxNumeralTile } from '../analytics/AxNumeralTile';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { SourceTag } from '../analytics/public/SourceTag';
import { humanModelName } from '../../utils/modelNames';
import '../../styles/Analytics.css';
import '../../styles/GameDetail.css';
import '../../styles/AnalyticsPage.css';

// Hover definitions (ANALYTICS-UI-DIRECTION principle 5).
const DEFS = {
  market: 'Market: the sportsbook win probability with the vig (the bookmaker margin) removed.',
  edge: 'Edge: the model win probability minus the market probability, in percentage points.',
  skill:
    'Brier skill: how much better (positive) or worse (negative) the model scored than the market on the same graded games.',
} as const;

const VARIANT_LABEL: Record<string, string> = {
  performance: 'Performance',
  blended: 'Blended (uses the opening line)',
};
const variantLabel = (v: string): string => VARIANT_LABEL[v] ?? v;

/** Performance first, then blended, then anything else by name; stable for equal variants. */
const variantRank = (v: string): number => (v === 'performance' ? 0 : v === 'blended' ? 1 : 2);
const ordered = (models: GameModel[]): GameModel[] =>
  [...models].sort((a, b) => variantRank(a.variant) - variantRank(b.variant) || a.model_key.localeCompare(b.model_key));

const pct0 = (p: number): string => `${Math.round(p * 100)}%`;
/** Signed one-decimal text; a value that rounds to zero carries no minus sign. */
const signed1 = (v: number): string => {
  const r = Number(v.toFixed(1));
  return `${r < 0 ? '-' : '+'}${Math.abs(r).toFixed(1)}`;
};

/** True unless the live record shows the model ahead of the market with an interval that excludes zero. */
const notShownToBeatMarket = (m: GameModel): boolean =>
  m.track.skill_ci_includes_zero !== false || m.track.brier_skill == null || m.track.brier_skill <= 0;

function Footer({ models }: { models: GameModel[] }) {
  const usesWeather = models.some((m) => m.uses_weather);
  return (
    <footer className="ax-footer analytics-footer">
      <p>Model predictions are information only and never change your picks or how they are settled.</p>
      {usesWeather ? (
        <p>
          Weather data by{' '}
          <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">
            Open-Meteo.com
          </a>{' '}
          (CC BY 4.0)
        </p>
      ) : null}
    </footer>
  );
}

/** Signed three-decimal text; a value that rounds to zero carries no minus sign. */
const signed3 = (v: number): string => {
  const r = Number(v.toFixed(3));
  return `${r < 0 ? '-' : '+'}${Math.abs(r).toFixed(3)}`;
};

const isNum = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v);

function ProvisionalBlock({ model }: { model: GameModel }) {
  const rec = model.record;
  const b = rec.backtest;
  const accCi = b?.accuracy_ci ?? [];
  const skillCi = b?.skill_ci ?? [];
  const beatsMarket =
    b != null && isNum(b.skill_vs_market) && b.skill_vs_market > 0 && isNum(skillCi[0]) && skillCi[0] > 0;

  let accuracyText = '';
  if (b && isNum(b.accuracy)) {
    accuracyText = `, accuracy ${pct0(b.accuracy)}`;
    if (isNum(accCi[0]) && isNum(accCi[1])) {
      accuracyText += ` (95% interval ${pct0(accCi[0])} to ${pct0(accCi[1])})`;
    }
  }

  let skillText = 'Comparison unavailable';
  if (b && b.market_compared && isNum(b.skill_vs_market)) {
    skillText = `Brier skill vs the market ${signed3(b.skill_vs_market)}`;
    if (isNum(skillCi[0]) && isNum(skillCi[1])) {
      skillText += ` (95% interval ${signed3(skillCi[0])} to ${signed3(skillCi[1])})`;
    }
    skillText += ` on ${b.n_common ?? 0} priced games`;
  }

  return (
    <div className="analytics-track analytics-track--provisional">
      <span className="ax-label analytics-provisional">{rec.label ?? 'Provisional, backtest record only'}</span>
      {rec.disclosure ? <p className="analytics-track__text">{rec.disclosure}</p> : null}
      {b ? (
        <p className="analytics-track__text">
          {`Backtest${
            typeof b.first_season === 'number' && typeof b.last_season === 'number'
              ? ` ${b.first_season} to ${b.last_season}`
              : ''
          }: ${typeof b.n_predictions === 'number' ? `${b.n_predictions} games` : 'game count unavailable'}${accuracyText}.`}
        </p>
      ) : null}
      <p className="analytics-track__text" title={DEFS.skill}>
        {skillText}
      </p>
      <p className="gd-muted analytics-track__sample">
        Live record: {rec.n_graded} of {rec.threshold} graded games before the live record replaces this one
      </p>
      {!beatsMarket ? (
        <p className="gd-muted analytics-track__caution" title={DEFS.skill}>
          This model has not been shown to beat the market.
        </p>
      ) : null}
    </div>
  );
}

function TrackBlock({ model }: { model: GameModel }) {
  const t = model.track;
  // An older server omits `record`; fall back to the live record so the panel never crashes.
  if (model.record?.mode === 'provisional') {
    return <ProvisionalBlock model={model} />;
  }
  return (
    <div className="analytics-track">
      <p className="analytics-track__text">{t.text}</p>
      <p className="gd-muted analytics-track__sample">
        Live record: {t.n} graded {t.n === 1 ? 'game' : 'games'}
      </p>
      {notShownToBeatMarket(model) ? (
        <p className="gd-muted analytics-track__caution" title={DEFS.skill}>
          This model has not been shown to beat the market.
        </p>
      ) : null}
    </div>
  );
}

function ModelCard({
  model,
  homeAbbr,
  awayAbbr,
  sport,
}: {
  model: GameModel;
  homeAbbr: string;
  awayAbbr: string;
  sport: SportId;
}) {
  const hasPrediction = model.p_home != null;
  // NBA only: an unofficial, never-graded preview shown until the official prediction exists.
  const preview = sport === 'nba' && !hasPrediction ? (model.preview ?? null) : null;
  const hasMarket = model.market_prob != null;
  const margin = model.pred_margin;
  const grade = model.grade;

  let marginText: string | null = null;
  if (margin != null) {
    marginText =
      Math.abs(margin) < 0.05
        ? "Projected margin: pick'em"
        : `Projected margin: ${margin > 0 ? homeAbbr : awayAbbr} by ${Math.abs(margin).toFixed(1)}`;
  }

  let resultText: string | null = null;
  if (grade && model.p_home != null) {
    const homeWon = grade.home_won === 1;
    const winner = homeWon ? homeAbbr : awayAbbr;
    const given = homeWon ? model.p_home : 1 - model.p_home;
    resultText = `Final: ${winner} won; the model gave ${winner} ${pct0(given)}.`;
  }

  const friendlyTitle = humanModelName(model.model_key, model.display_name, sport);
  const labelSuffix = model.label.includes(' - ') ? ` · ${model.label.split(' - ').slice(1).join(' - ')}` : '';
  const headingText = `${friendlyTitle}${labelSuffix}`;

  return (
    <section className="gd-card analytics-card" aria-label={headingText}>
      <span className="ax-label analytics-variant">{variantLabel(model.variant)}</span>
      <h3 className="gd-card-title analytics-card__title">{headingText}</h3>

      {hasPrediction ? (
        <h4 className="ax-label analytics-part__heading">
          Pregame prediction {sport === 'nba' ? <SourceTag kind="official" /> : null}
        </h4>
      ) : null}
      {preview ? (
        <>
          <h4 className="ax-label analytics-part__heading">
            Pregame preview <SourceTag kind="preview" hint={preview.hint} />
          </h4>
          <AxNumeralStrip>
            <AxNumeralTile
              lead
              value={pct0(preview.p_home)}
              caption={`Model: ${homeAbbr} win chance`}
              reference={<span className="ax-chip">Preview, not graded</span>}
            />
          </AxNumeralStrip>
        </>
      ) : null}
      {hasPrediction ? (
        <AxNumeralStrip>
          <AxNumeralTile
            lead
            value={pct0(model.p_home as number)}
            caption={`Model: ${homeAbbr} win chance`}
            reference={
              hasMarket && model.edge_pp != null ? (
                <span title={DEFS.edge}>
                  <AxChip delta={`${signed1(model.edge_pp)} pts`} versus="market" />
                </span>
              ) : (
                <span className="ax-chip">Market odds unavailable</span>
              )
            }
          />
          {hasMarket ? (
            <AxNumeralTile
              index={1}
              value={pct0(model.market_prob as number)}
              caption={`Market: ${homeAbbr} win chance`}
              reference={
                <span title={DEFS.market}>
                  <AxChip
                    delta={`${signed1(-1 * (model.edge_pp ?? 0))} pts`}
                    versus="model"
                  />
                </span>
              }
            />
          ) : null}
        </AxNumeralStrip>
      ) : null}

      {marginText ? <p className="ax-note analytics-line">{marginText}</p> : null}
      {resultText ? (
        <div className="analytics-part">
          <h4 className="ax-label analytics-part__heading">Outcome (archived)</h4>
          <p className="ax-note analytics-line analytics-result">{resultText}</p>
        </div>
      ) : null}

      <div className="analytics-part">
        <h4 className="ax-label analytics-part__heading">Evaluation record</h4>
        <TrackBlock model={model} />
      </div>
    </section>
  );
}

function Body({ data, game, sport }: { data: GameModelsResponse; game: PanelGame; sport: SportId }) {
  const homeAbbr = game.homeTeam?.abbreviation ?? 'Home';
  const awayAbbr = game.awayTeam?.abbreviation ?? 'Away';
  const models = ordered(data.models);
  const startWord = sport === 'nba' ? 'tip-off' : 'kickoff';

  if (data.state === 'no_model_yet' || models.length === 0) {
    return (
      <section className="gd-card analytics-empty" aria-label="Model predictions">
        <h3 className="gd-card-title">No model yet.</h3>
        <p className="ax-note">
          Models appear here once they pass a backtest and a live track record.
        </p>
        <p className="ax-footer analytics-footer">
          Model predictions are information only and never change your picks or how they are settled.
        </p>
      </section>
    );
  }

  // NBA: a labelled preview replaces the plain pending note while no official prediction exists.
  const hasPreview = sport === 'nba' && models.some((m) => m.preview != null);
  if (data.state === 'pending' && !hasPreview) {
    const heading = game.predictionWindowClosed ? 'No prediction was recorded' : 'Predictions pending';
    return (
      <>
        <section className="gd-card analytics-pending" aria-label={heading}>
          <h3 className="gd-card-title">{heading}</h3>
          <p className="ax-note">
            {game.predictionWindowClosed
              ? 'No prediction was recorded for this game.'
              : `Predictions post between about an hour and 20 minutes before ${startWord}.`}
          </p>
          <ul className="analytics-pending__list">
            {models.map((m) => (
              <li key={m.model_key}>
                {/* The D-17 label already starts with the display name, so it is not repeated. */}
                <strong>{m.label}</strong>
                <span className="gd-muted"> ({variantLabel(m.variant)})</span>
              </li>
            ))}
          </ul>
        </section>
        <Footer models={models} />
      </>
    );
  }

  return (
    <>
      <div className="analytics-grid">
        {models.map((m) => (
          <ModelCard key={m.model_key} model={m} homeAbbr={homeAbbr} awayAbbr={awayAbbr} sport={sport} />
        ))}
      </div>
      <Footer models={models} />
    </>
  );
}

/** The few game fields the panel needs; both the scoreboard `Game` and `GameDetailData` satisfy it. */
export interface PanelGame {
  id: string;
  homeTeam: Team | null;
  awayTeam: Team | null;
  predictionWindowClosed?: boolean;
}

/** Public model predictions for one game: loading, error, no_model_yet, pending and ok states. */
export function GameModelsPanel({ game, sport }: { game: PanelGame; sport: SportId }) {
  // Both hooks run every render; `enabled` (sport) decides which one fetches.
  const nflQ = useGameModels(sport, game.id);
  const nbaQ = useNbaGameModels(sport, game.id);
  const { data, isError, isPlaceholderData, refetch } = sport === 'nba' ? nbaQ : nflQ;

  let content;
  // keepPreviousData would otherwise show the previous game's predictions under this game's teams.
  if (data && !isPlaceholderData) {
    content = <Body data={data} game={game} sport={sport} />;
  } else if (isError) {
    content = <AxError message="Analytics are unavailable right now." onRetry={() => void refetch()} />;
  } else {
    content = <AxSkeleton label="Loading analytics" />;
  }

  return <div className="ax-root analytics-tab">{content}</div>;
}
