import { useEffect } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import '../styles/pages.css';
import '../styles/AnalyticsPage.css';
import { NbaPublicView } from '../components/analytics/public/NbaPublicView';
import { NflPublicView } from '../components/analytics/public/NflPublicView';
import { AxSkeleton } from '../components/analytics/AxStates';
import { LabTab } from '../components/lab/LabTab';
import { useLabAllowed } from '../hooks/useLab';
import { useAppStore } from '../store/appStore';

type PublicSport = 'nfl' | 'nba';

/** Anything other than 'nba' (including a missing parameter) is NFL, so old links keep working. */
const parseSport = (v: string | null): PublicSport => (v === 'nba' ? 'nba' : 'nfl');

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
      ) : sport === 'nba' ? (
        <NbaPublicView />
      ) : (
        <NflPublicView />
      )}
    </div>
  );
}
