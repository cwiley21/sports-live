import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  analystAPI,
  type AskAnalysis,
  type ConfidenceLevel,
  type GameAnalysis,
  type PropsAnalysis,
} from '../../api/analyst';
import { PUBLIC_DEMO } from '../../config/demo';
import type { SportId } from '../../config/sports';
import { useAppStore } from '../../store/appStore';
import { apiErrorMessage } from '../../utils/apiError';
import '../../styles/Swiss.css';

type AnalystTab = 'game' | 'props';

const QUICK_PROMPTS = [
  'Best prop value?',
  'Spread vs Model Lab?',
  'Weather/injury impact?',
] as const;

const STAT_LABELS: Record<string, string> = {
  player_pass_yds: 'Pass Yds',
  player_pass_tds: 'Pass TDs',
  player_rush_yds: 'Rush Yds',
  player_rush_tds: 'Rush TDs',
  player_receptions: 'Receptions',
  player_reception_yds: 'Rec Yds',
  player_tds_over: 'Anytime TD',
  player_points: 'Points',
  player_rebounds: 'Rebounds',
  player_assists: 'Assists',
  player_threes: '3PM',
  batter_hits: 'Hits',
  pitcher_strikeouts: 'Strikeouts',
};

function formatStat(statType: string): string {
  return STAT_LABELS[statType] ?? statType.replace(/^player_/, '').replace(/_/g, ' ');
}

function confTagClass(c: ConfidenceLevel): string {
  if (c === 'high') return 'sw-tag pos';
  if (c === 'medium') return 'sw-tag warn';
  return 'sw-tag';
}

function dirTagClass(dir: string): string {
  if (dir === 'OVER') return 'sw-tag pos';
  if (dir === 'UNDER') return 'sw-tag neg';
  return 'sw-tag';
}

interface AnalystPanelProps {
  sport: SportId;
  gameId: string;
}

export function AnalystPanel({ sport, gameId }: AnalystPanelProps) {
  const queryClient = useQueryClient();
  const isAuthenticated = useAppStore((s) => s.isAuthenticated);
  const [tab, setTab] = useState<AnalystTab>('game');
  const [question, setQuestion] = useState('');
  const [liveGame, setLiveGame] = useState<GameAnalysis | null>(null);
  const [liveProps, setLiveProps] = useState<PropsAnalysis | null>(null);
  const [askResult, setAskResult] = useState<AskAnalysis | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const cachedQ = useQuery({
    queryKey: ['analyst-cached', sport, gameId],
    queryFn: () => analystAPI.getCached(sport, gameId),
    staleTime: 30_000,
    retry: false,
  });

  const gameMut = useMutation({
    mutationFn: () => analystAPI.analyzeGame(sport, gameId),
    onMutate: () => setActionError(null),
    onSuccess: (data) => {
      setLiveGame(data);
      void queryClient.invalidateQueries({ queryKey: ['analyst-cached', sport, gameId] });
    },
    onError: (err) => setActionError(apiErrorMessage(err, 'Could not generate game analysis.')),
  });

  const propsMut = useMutation({
    mutationFn: () => analystAPI.analyzeProps(sport, gameId),
    onMutate: () => setActionError(null),
    onSuccess: (data) => {
      setLiveProps(data);
      void queryClient.invalidateQueries({ queryKey: ['analyst-cached', sport, gameId] });
    },
    onError: (err) => setActionError(apiErrorMessage(err, 'Could not evaluate player props.')),
  });

  const askMut = useMutation({
    mutationFn: (q: string) => analystAPI.ask(sport, gameId, q),
    onMutate: () => setActionError(null),
    onSuccess: (data) => {
      setAskResult(data);
      setQuestion('');
    },
    onError: (err) => setActionError(apiErrorMessage(err, 'Could not answer question.')),
  });

  const gameCard = liveGame ?? cachedQ.data?.game ?? null;
  const propsCard = liveProps ?? cachedQ.data?.props ?? null;
  const missingFields =
    (tab === 'game' ? gameCard?.data_status?.missing_fields : propsCard?.data_status?.missing_fields) ??
    cachedQ.data?.data_status?.missing_fields ??
    [];

  const submitAsk = (promptText: string) => {
    const trimmed = promptText.trim();
    if (!trimmed || askMut.isPending || !isAuthenticated) return;
    askMut.mutate(trimmed);
  };

  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    submitAsk(question);
  };

  return (
    <section
      className="sw-card"
      aria-label="AI Matchup Analyst"
      style={{ marginTop: 'var(--space-md)', marginBottom: 'var(--space-md)' }}
    >
      <div className="sw-card-head" style={{ flexWrap: 'wrap' }}>
        <div>
          <h3 className="sw-card-title">AI Matchup Analyst</h3>
          <span className="sw-card-sub">
            DB-grounded read
            {gameCard?.provider || propsCard?.provider
              ? ` · ${gameCard?.provider ?? propsCard?.provider}`
              : ''}
            {(tab === 'game' ? gameCard?.cached : propsCard?.cached) ? ' · Cached' : ''}
          </span>
        </div>

        <div className="sw-pills" role="tablist" aria-label="Analyst view">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'game'}
            className={`sw-pill ${tab === 'game' ? 'active' : ''}`}
            onClick={() => setTab('game')}
          >
            Game Card
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'props'}
            className={`sw-pill ${tab === 'props' ? 'active' : ''}`}
            onClick={() => setTab('props')}
          >
            Top Prop Picks
          </button>
        </div>
      </div>

      {missingFields.length > 0 && (
        <div
          className="sw-card-sub"
          style={{ marginBottom: '10px', display: 'flex', flexWrap: 'wrap', gap: '6px', alignItems: 'center' }}
        >
          <span>Unavailable inputs:</span>
          {missingFields.map((f) => (
            <span key={f} className="sw-tag">
              {f.replace(/_/g, ' ')}
            </span>
          ))}
        </div>
      )}

      {actionError && (
        <div
          role="alert"
          style={{
            padding: '8px 10px',
            marginBottom: '10px',
            borderRadius: 'var(--radius-sm)',
            border: '1px solid var(--accent-red-border)',
            background: 'var(--accent-red-tint)',
            color: 'var(--accent-red)',
            fontSize: '12px',
          }}
        >
          {actionError}
        </div>
      )}

      {tab === 'game' && (
        <div>
          {gameCard ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', alignItems: 'center' }}>
                <span className="sw-tag mono-solid">Lean: {gameCard.lean_side}</span>
                <span className={confTagClass(gameCard.confidence)}>
                  {gameCard.confidence.toUpperCase()} CONFIDENCE
                </span>
              </div>

              <div className="sw-grid-2-eq" style={{ gap: '10px' }}>
                <div
                  style={{
                    padding: '10px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg-elevated)',
                    border: '1px solid var(--border-subtle)',
                  }}
                >
                  <div className="sw-kpi-label">Spread View</div>
                  <div style={{ fontSize: '13px', color: 'var(--text-bright)', marginTop: '3px' }}>
                    {gameCard.spread_view}
                  </div>
                </div>
                <div
                  style={{
                    padding: '10px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg-elevated)',
                    border: '1px solid var(--border-subtle)',
                  }}
                >
                  <div className="sw-kpi-label">Total View</div>
                  <div style={{ fontSize: '13px', color: 'var(--text-bright)', marginTop: '3px' }}>
                    {gameCard.total_view}
                  </div>
                </div>
              </div>

              <p style={{ margin: 0, fontSize: '13px', lineHeight: 1.5, color: 'var(--text-primary)' }}>
                {gameCard.summary}
              </p>

              {(gameCard.key_edges.length > 0 || gameCard.risk_flags.length > 0) && (
                <div className="sw-grid-2-eq" style={{ gap: '12px' }}>
                  <div>
                    <div className="sw-kpi-label" style={{ marginBottom: '4px' }}>
                      Key Edges
                    </div>
                    {gameCard.key_edges.length > 0 ? (
                      <ul style={{ margin: 0, paddingLeft: '16px', fontSize: '12.5px', color: 'var(--text-primary)' }}>
                        {gameCard.key_edges.map((edge, idx) => (
                          <li key={idx}>{edge}</li>
                        ))}
                      </ul>
                    ) : (
                      <span className="sw-dim" style={{ fontSize: '12px' }}>
                        None cited
                      </span>
                    )}
                  </div>
                  <div>
                    <div className="sw-kpi-label" style={{ marginBottom: '4px' }}>
                      Risk Flags
                    </div>
                    {gameCard.risk_flags.length > 0 ? (
                      <ul style={{ margin: 0, paddingLeft: '16px', fontSize: '12.5px', color: 'var(--text-secondary)' }}>
                        {gameCard.risk_flags.map((flag, idx) => (
                          <li key={idx}>{flag}</li>
                        ))}
                      </ul>
                    ) : (
                      <span className="sw-dim" style={{ fontSize: '12px' }}>
                        None flagged
                      </span>
                    )}
                  </div>
                </div>
              )}
            </div>
          ) : cachedQ.isLoading ? (
            <p className="sw-card-sub" style={{ margin: 0 }}>
              Checking cached analysis...
            </p>
          ) : PUBLIC_DEMO ? (
            <p className="sw-card-sub" style={{ margin: 0 }}>
              Cached AI analysis is not available for this matchup yet.
            </p>
          ) : (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', flexWrap: 'wrap' }}>
              <span className="sw-card-sub">
                {isAuthenticated
                  ? 'Generate a structured prediction card from stored odds, Model Lab, weather, and injuries.'
                  : 'Sign in to generate a live AI prediction card for this matchup.'}
              </span>
              {isAuthenticated && (
                <button
                  type="button"
                  className="sw-pill active"
                  disabled={gameMut.isPending}
                  onClick={() => gameMut.mutate()}
                >
                  {gameMut.isPending ? 'Analyzing...' : 'Generate Game Card'}
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {tab === 'props' && (
        <div>
          {propsCard ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              <p style={{ margin: 0, fontSize: '13px', color: 'var(--text-primary)' }}>
                {propsCard.summary}
              </p>
              {propsCard.picks.length > 0 ? (
                <div style={{ overflowX: 'auto' }}>
                  <table className="sw-table">
                    <thead>
                      <tr>
                        <th>Player</th>
                        <th>Market</th>
                        <th className="r">Line</th>
                        <th>Lean</th>
                        <th>Conf</th>
                        <th>Note</th>
                      </tr>
                    </thead>
                    <tbody>
                      {propsCard.picks.map((p) => (
                        <tr key={p.prop_id}>
                          <td className="sw-strong">
                            {p.player_name}
                            {p.team ? <span className="sw-dim"> ({p.team})</span> : null}
                          </td>
                          <td>{formatStat(p.stat_type)}</td>
                          <td className="r">{p.line}</td>
                          <td>
                            <span className={dirTagClass(p.direction)}>{p.direction}</span>
                          </td>
                          <td>
                            <span className={confTagClass(p.confidence)}>{p.confidence}</span>
                          </td>
                          <td style={{ fontSize: '12px', color: 'var(--text-secondary)' }}>{p.rationale}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="sw-card-sub" style={{ margin: 0 }}>
                  No stored player props were available to evaluate.
                </p>
              )}
            </div>
          ) : cachedQ.isLoading ? (
            <p className="sw-card-sub" style={{ margin: 0 }}>
              Checking cached prop analysis...
            </p>
          ) : PUBLIC_DEMO ? (
            <p className="sw-card-sub" style={{ margin: 0 }}>
              Cached prop evaluation is not available for this matchup yet.
            </p>
          ) : (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px', flexWrap: 'wrap' }}>
              <span className="sw-card-sub">
                {isAuthenticated
                  ? 'Evaluate stored player props against L5/season hit rates and line movement.'
                  : 'Sign in to evaluate stored player props.'}
              </span>
              {isAuthenticated && (
                <button
                  type="button"
                  className="sw-pill active"
                  disabled={propsMut.isPending}
                  onClick={() => propsMut.mutate()}
                >
                  {propsMut.isPending ? 'Evaluating...' : 'Evaluate Top Props'}
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {!PUBLIC_DEMO && (
        <div
          style={{
            marginTop: '14px',
            paddingTop: '12px',
            borderTop: '1px solid var(--border-subtle)',
            display: 'flex',
            flexDirection: 'column',
            gap: '8px',
          }}
        >
          <div className="sw-pills" aria-label="Quick analyst prompts">
            {QUICK_PROMPTS.map((chip) => (
              <button
                key={chip}
                type="button"
                className="sw-pill"
                disabled={!isAuthenticated || askMut.isPending}
                onClick={() => submitAsk(chip)}
                style={{ fontSize: '12px', padding: '4px 10px' }}
              >
                {chip}
              </button>
            ))}
          </div>

          <form onSubmit={handleFormSubmit} style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            <input
              type="text"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              maxLength={300}
              disabled={!isAuthenticated || askMut.isPending}
              placeholder={
                isAuthenticated
                  ? 'Ask a focused question about lines, Model Lab, props, or injuries...'
                  : 'Sign in to ask the AI analyst'
              }
              aria-label="Ask the AI analyst"
              style={{
                flex: 1,
                minWidth: 0,
                padding: '7px 10px',
                borderRadius: 'var(--radius-sm)',
                border: '1px solid var(--border-light)',
                background: 'var(--bg-elevated)',
                color: 'var(--text-bright)',
                fontSize: '13px',
              }}
            />
            <button
              type="submit"
              className="sw-pill active"
              disabled={!isAuthenticated || askMut.isPending || !question.trim()}
            >
              {askMut.isPending ? 'Asking...' : 'Ask'}
            </button>
          </form>

          {askResult && (
            <div
              style={{
                padding: '10px',
                borderRadius: 'var(--radius-sm)',
                background: 'var(--bg-elevated)',
                border: '1px solid var(--border-subtle)',
                fontSize: '13px',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px', marginBottom: '4px' }}>
                <span className="sw-strong">{askResult.question}</span>
                <span className={confTagClass(askResult.confidence)}>{askResult.confidence}</span>
              </div>
              <p style={{ margin: 0, color: 'var(--text-primary)', lineHeight: 1.45 }}>{askResult.answer}</p>
              {askResult.cited_metrics.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px', marginTop: '6px' }}>
                  {askResult.cited_metrics.map((m, idx) => (
                    <span key={idx} className="sw-tag">
                      {m}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
