import type { ProviderRow } from '../../api/adminProviders';
import { RestrictedNotice } from '../sportradar/RestrictedNotice';
import { fmtDate, fmtDay } from './adminFormat';

function PurgeDue({ trial }: { trial: NonNullable<ProviderRow['trial']> }) {
  const due = fmtDay(trial.purge_due_on);
  const days = trial.days_to_purge;
  const dueText = `Due ${due} (${days ?? 0} days)`;
  switch (trial.purge_state) {
    case 'none':
      return <span className="admin-badge admin-badge--neutral">Nothing stored</span>;
    case 'neutral':
      return <span className="admin-badge admin-badge--neutral">{dueText}</span>;
    case 'warn':
      return <span className="admin-badge admin-badge--warn">{dueText}</span>;
    case 'overdue':
      return <span className="admin-badge admin-badge--error">Overdue since {due}</span>;
    default:
      return <>Not set</>;
  }
}

export function SportradarTrialBlock({ provider }: { provider?: ProviderRow }) {
  if (!provider) return null;
  const trial = provider.trial;
  const stored = trial?.stored_count ?? 0;
  if (!provider.enabled && stored === 0) return null;

  const b = provider.budget;
  const daily =
    b && b.used !== null && b.cap !== null ? `${b.used} of ${b.cap} used today` : 'Not available';

  return (
    <section aria-labelledby="sportradar-trial-heading">
      <h3 id="sportradar-trial-heading">Sportradar trial data</h3>
      <RestrictedNotice />
      <dl className="admin-trial-clock">
        <dt>Trial ends</dt>
        <dd>
          {trial?.trial_ends_on ? (
            fmtDay(trial.trial_ends_on)
          ) : (
            <>
              Not set
              <div className="admin-stat-note">
                Set SPORTRADAR_TRIAL_ENDS_ON in .env to show the purge date.
              </div>
            </>
          )}
        </dd>
        <dt>Purge due</dt>
        <dd>{trial ? <PurgeDue trial={trial} /> : 'Not set'}</dd>
        <dt>Stored values</dt>
        <dd>
          {trial && stored > 0
            ? `${stored} values, oldest ${fmtDate(trial.oldest_fetched_at)}`
            : 'None stored. Nothing to purge.'}
        </dd>
        <dt>Daily calls</dt>
        <dd>
          {daily}
          <div className="admin-stat-note">Rolling 30-day trial quota: 1,000 calls.</div>
        </dd>
      </dl>
      {trial && stored > 0 ? (
        <>
          <p>Purge all Sportradar data from the server shell. This cannot be undone.</p>
          <pre className="admin-code">{trial.purge_command}</pre>
          <p className="admin-stat-note">
            Set SPORTRADAR_ENABLED=false and remove SPORTRADAR_API_KEY first, then restart the app.
            The purge refuses to run while Sportradar is on, because the next daily check would
            import everything again.
          </p>
        </>
      ) : null}
      <p className="admin-stat-note">
        Purge removes Sportradar values only. ESPN data, predictions and payouts are not changed.
      </p>
    </section>
  );
}
