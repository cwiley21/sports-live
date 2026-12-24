import { useEffect } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import '../styles/pages.css';
import '../styles/AnalyticsPage.css';
import '../styles/AnalyticsHub.css';
import '../styles/AnalyticsSections.css';
import { NbaPublicView } from '../components/analytics/public/NbaPublicView';
import { NflPublicView } from '../components/analytics/public/NflPublicView';
import { AxSkeleton } from '../components/analytics/AxStates';
import { AxSectionTabs, panelId, tabId } from '../components/analytics/AxSectionTabs';
import { NbaLeagueView } from '../components/analytics/league/NbaLeagueView';
import { NflLeagueView } from '../components/analytics/league/NflLeagueView';
import { MatchupView } from '../components/analytics/matchup/MatchupView';
import { MATCHUP_KEYS } from '../components/analytics/matchup/matchupParams';
import { ModelLabView } from '../components/analytics/ModelLabView';
import { LabTab } from '../components/lab/LabTab';
import { useLabAllowed } from '../hooks/useLab';
import { useAppStore } from '../store/appStore';

type PublicSport = 'nfl' | 'nba';

/** Anything other than 'nba' (including a missing parameter) is NFL, so old links keep working. */
const parseSport = (v: string | null): PublicSport => (v === 'nba' ? 'nba' : 'nfl');

type Section = 'league' | 'slate' | 'games' | 'matchup' | 'lab';

/**
 * Whitelist parser. NFL: league | slate | matchup | lab (default slate). NBA: league | games | lab (default league),
 * except that a legacy NBA link carrying season, date or game keeps opening Games.
 */
export const parseSection = (sport: PublicSport, p: URLSearchParams): Section => {
  const v = p.get('section');
  if (v === 'lab') return 'lab';
  if (sport === 'nba') {
    if (v === 'league' || v === 'games') return v;
    return p.has('season') || p.has('date') || p.has('game') ? 'games' : 'league';
  }
  return v === 'league' || v === 'slate' || v === 'matchup' ? v : 'slate';
};

/** NFL league window: season (default) or last5. Unknown values fall back to season. */
const parseWindow = (v: string | null): 'season' | 'last5' => (v === 'last5' ? 'last5' : 'season');

/** URL contract for the Lab: unknown values are ignored. */
const parseTab = (v: string | null): 'lab' | null => (v === 'lab' ? 'lab' : null);
const parseView = (v: string | null): 'exports' | null => (v === 'exports' ? 'exports' : null);
const parseRun = (v: string | null): number | null => {
  if (v === null || !/^\d{1,10}$/.test(v)) return null;
  const n = Number(v);
  return n >= 1 && n <= 2147483647 ? n : null;
};

export function AnalyticsPage() {
  const [params, setParams] = useSearchParams();
  const sport = parseSport(params.get('sport'));
  const tab = parseTab(params.get('tab'));
  const view = parseView(params.get('view'));
  const run = parseRun(params.get('run'));
  const section = parseSection(sport, params);
  const windowParam = parseWindow(params.get('window'));

  const authStatus = useAppStore((s) => s.authStatus);
  const privileged = useLabAllowed();
  const roleKnown = authStatus !== 'unknown';

  // A viewer without the role who follows a Lab link lands on the public view and the URL is cleaned.
  useEffect(() => {
    if (tab === 'lab' && roleKnown && !privileged) {
      setParams(
        (p) => {
          const next = new URLSearchParams(p);
          next.delete('tab');
          next.delete('view');
          next.delete('run');
          return next;
        },
        { replace: true },
      );
    }
  }, [tab, roleKnown, privileged, setParams]);

  // A switch carries only the target sport's parameters, so the other sport's filters are cleared.
  // It pushes history so Back returns to the previous sport and selection.
  const choose = (next: PublicSport) => {
    if (next === sport) return;
    setParams(next === 'nba' ? { sport: 'nba' } : {});
  };

  const showLab = tab === 'lab' && privileged;
  const labPending = tab === 'lab' && !roleKnown;

  // Write the canonical section into the URL on first load (replace, so Back leaves the page).
  const rawSection = params.get('section');
  useEffect(() => {
    if (tab === 'lab' || rawSection === section) return;
    setParams(
      (p) => {
        const next = new URLSearchParams(p);
        next.set('section', section);
        return next;
      },
      { replace: true },
    );
  }, [tab, rawSection, section, setParams]);

  const changeSection = (next: Section) => {
    if (next === section) return;
    setParams(
      (p) => {
        const out = new URLSearchParams(p);
        out.set('section', next);
        if (next !== 'matchup') MATCHUP_KEYS.forEach((k) => out.delete(k));
        if (next === 'league' && sport === 'nfl' && out.get('window') === 'season') out.delete('window');
        return out;
      },
      { replace: true },
    );
  };

  const changeWindow = (w: 'season' | 'l5') => {
    setParams(
      (p) => {
        const out = new URLSearchParams(p);
        if (w === 'l5') out.set('window', 'last5');
        else out.delete('window');
        return out;
      },
      { replace: true },
    );
  };

  const tabs =
    sport === 'nba'
      ? [
          { id: 'league' as Section, label: 'League' },
          { id: 'games' as Section, label: 'Games' },
          { id: 'lab' as Section, label: 'Model Lab' },
        ]
      : [
          { id: 'league' as Section, label: 'League' },
          { id: 'slate' as Section, label: 'Model slate' },
          { id: 'matchup' as Section, label: 'Matchups' },
          { id: 'lab' as Section, label: 'Model Lab' },
        ];
  const idPrefix = `analytics-${sport}`;
  const publicSearch = sport === 'nba' ? '?sport=nba' : '';

  return (
    <div className="page analytics-page">
      <div className="analytics-page__head">
        <h2 className="analytics-page__title">Analytics</h2>
        {!showLab && !labPending ? (
          <div className="analytics-sportswitch" role="group" aria-label="Sport">
            {(['nfl', 'nba'] as const).map((s) => (
              <button
                key={s}
                type="button"
                className="analytics-sportswitch__btn"
                aria-pressed={sport === s}
                onClick={() => choose(s)}
              >
                {s.toUpperCase()}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {privileged ? (
        <nav className="lab-nav" aria-label="Analytics sections">
          <Link
            to={{ pathname: '/analytics', search: publicSearch }}
            className="lab-nav__link"
            aria-current={showLab ? undefined : 'page'}
          >
            Public
          </Link>
          <Link
            to={{ pathname: '/analytics', search: '?tab=lab' }}
            className="lab-nav__link"
            aria-current={showLab ? 'page' : undefined}
          >
            Lab
          </Link>
        </nav>
      ) : null}
      {labPending ? (
        <AxSkeleton label="Loading Analytics" />
      ) : showLab ? (
        <LabTab view={view} runId={run} />
      ) : (
        <>
          <AxSectionTabs tabs={tabs} active={section} onChange={changeSection} idPrefix={idPrefix} />
          <div role="tabpanel" id={panelId(idPrefix, section)} aria-labelledby={tabId(idPrefix, section)}>
            {section === 'lab' ? (
              <ModelLabView sport={sport} />
            ) : section === 'league' ? (
              sport === 'nba' ? (
                <NbaLeagueView />
              ) : (
                <NflLeagueView window={windowParam === 'last5' ? 'l5' : 'season'} onWindow={changeWindow} />
              )
            ) : sport === 'nba' ? (
              <NbaPublicView />
            ) : section === 'matchup' ? (
              <MatchupView />
            ) : (
              <NflPublicView />
            )}
          </div>
        </>
      )}
    </div>
  );
}
