import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { adminErrorCode } from '../../api/adminClient';
import type { AdminUser, RoleChange, RoleEntry, RoleName } from '../../api/adminRoles';
import {
  useFindUser,
  useGrantRole,
  useRevokeRole,
  useRolesOverview,
} from '../../hooks/useAdminRoles';
import { ConfirmDialog } from './ConfirmDialog';
import { TableWrap } from './TableWrap';

const LAST_ADMIN_HELPER =
  'Last active admin. Make another user an admin before removing this one.';
const LAST_ADMIN_REFUSAL =
  'Cannot remove the last active admin. Make another user an admin first, then try again.';
const INACTIVE_TEXT = 'This account is inactive. Roles cannot be changed.';
const CHANGE_ERROR = 'Could not change this role. Nothing changed. Try again.';

const ROLE_LABEL: Record<RoleName, string> = { admin: 'Admin', analyst: 'Analyst' };
const CHANGE_LABEL: Record<RoleChange['change'], string> = {
  granted_admin: 'Granted admin',
  removed_admin: 'Removed admin',
  granted_analyst: 'Granted analyst',
  removed_analyst: 'Removed analyst',
};

interface Pending {
  kind: 'grant' | 'revoke';
  role: RoleName;
}

function fmtDate(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function sourceText(r: RoleEntry): string {
  if (r.source === 'bootstrap') return 'Set at startup from ADMIN_EMAILS';
  if (r.source === 'cli') return 'Set by server command';
  if (r.set_by_username) return `Set by ${r.set_by_username} on ${fmtDate(r.set_at)}`;
  return '';
}

function dialogCopy(p: Pending, u: AdminUser) {
  if (p.kind === 'grant') {
    return {
      title: `Grant admin to ${u.username}?`,
      body: 'Admins can manage roles, review IDs and see provider health. Access applies on their next request.',
      primary: 'Grant admin',
      variant: 'primary' as const,
    };
  }
  if (p.role === 'admin') {
    return {
      title: `Remove admin from ${u.username}?`,
      body: u.is_self
        ? 'This is your own account. You will lose access to this page on your next request.'
        : 'They lose access to this page on their next request.',
      primary: 'Remove admin',
      variant: 'danger' as const,
    };
  }
  return {
    title: `Remove analyst from ${u.username}?`,
    body: 'They lose analyst access on their next request.',
    primary: 'Remove analyst',
    variant: 'danger' as const,
  };
}

function ChangesTable({ changes }: { changes: RoleChange[] }) {
  return (
    <>
      <h3>Recent role changes</h3>
      <p className="admin-hint">Showing the latest 50 changes.</p>
      {changes.length === 0 ? (
        <div className="admin-empty">
          <p>No role changes recorded yet.</p>
        </div>
      ) : (
        <TableWrap minWidth={560} caption="Recent role changes">
          <table className="admin-table">
            <thead>
              <tr>
                <th>When</th>
                <th>User</th>
                <th>Change</th>
                <th>By</th>
                <th>Source</th>
              </tr>
            </thead>
            <tbody>
              {changes.map((c, i) => (
                <tr key={`${c.at}-${i}`}>
                  <td title={c.at}>{fmtDate(c.at)}</td>
                  <td>{c.user_username}</td>
                  <td>{CHANGE_LABEL[c.change] ?? c.change}</td>
                  <td>{c.actor_username ?? ''}</td>
                  <td>{c.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableWrap>
      )}
    </>
  );
}

function RoleRow({
  user,
  role,
  busy,
  onAction,
}: {
  user: AdminUser;
  role: RoleName;
  busy: boolean;
  onAction: (p: Pending) => void;
}) {
  const entry = user.roles.find((r) => r.role === role);
  const held = !!entry;
  const adminHeld = user.roles.some((r) => r.role === 'admin');
  const helperId = `last-admin-${user.id}`;
  const lastAdmin = role === 'admin' && held && user.is_last_active_admin;
  const impliedByAdmin = role === 'analyst' && adminHeld;
  const disabled = busy || !user.is_active || lastAdmin || impliedByAdmin;
  const label = `${held ? 'Remove' : 'Grant'} ${role}`;
  return (
    <tr>
      <th scope="row">{ROLE_LABEL[role]}</th>
      <td>
        {held ? sourceText(entry) : ''}
        {impliedByAdmin ? <div className="admin-stat-note">Included with admin</div> : null}
        {lastAdmin ? (
          <div className="admin-stat-note" id={helperId}>
            {LAST_ADMIN_HELPER}
          </div>
        ) : null}
      </td>
      <td>
        <button
          type="button"
          className={held ? 'admin-btn admin-btn--danger' : 'admin-btn'}
          disabled={disabled}
          aria-describedby={lastAdmin ? helperId : undefined}
          onClick={() => onAction({ kind: held ? 'revoke' : 'grant', role })}
        >
          {label}
        </button>
      </td>
    </tr>
  );
}

export function RolesPanel() {
  const overview = useRolesOverview();
  const find = useFindUser();
  const grant = useGrantRole();
  const revoke = useRevokeRole();
  const [query, setQuery] = useState('');
  const [searched, setSearched] = useState<string | null>(null);
  const [user, setUser] = useState<AdminUser | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
  const busy = grant.isPending || revoke.isPending;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    setMessage(null);
    setError(null);
    find.mutate(q, {
      onSuccess: (res) => {
        setSearched(q);
        setUser(res.users[0] ?? null);
      },
      onError: () => {
        setSearched(null);
        setUser(null);
        setError('Could not find that user. Try again.');
      },
    });
  };

  const run = (p: Pending) => {
    if (!user) return;
    setMessage(null);
    setError(null);
    const m = p.kind === 'grant' ? grant : revoke;
    m.mutate(
      { userId: user.id, role: p.role },
      {
        onSuccess: (res) => {
          setUser(res.user);
          const word = p.kind === 'grant' ? 'granted to' : 'removed from';
          setMessage(`${ROLE_LABEL[p.role]} ${word} ${res.user.username}.`);
        },
        onError: (err) => {
          const code = adminErrorCode(err);
          if (code === 'last_admin') setError(LAST_ADMIN_REFUSAL);
          else if (code === 'inactive_user') setError(INACTIVE_TEXT);
          else setError(CHANGE_ERROR);
        },
        onSettled: () => setPending(null),
      },
    );
  };

  const onAction = (p: Pending) => {
    if (p.kind === 'grant' && p.role === 'analyst') {
      run(p);
      return;
    }
    triggerRef.current = document.activeElement as HTMLElement | null;
    setPending(p);
  };

  const copy = pending && user ? dialogCopy(pending, user) : null;

  return (
    <section aria-labelledby="roles-heading">
      <h2 id="roles-heading">Roles</h2>
      <p className="admin-intro">
        Admins can grant and remove the admin and analyst roles. A change applies on the
        user&apos;s next request.
      </p>
      {overview.isLoading ? (
        <div aria-busy="true">
          <span className="admin-sr-only">Loading roles</span>
          <div className="skeleton-block" style={{ height: 44, marginBottom: 8 }} />
          <div className="skeleton-block" style={{ height: 44 }} />
        </div>
      ) : null}
      {overview.isError ? (
        <div className="admin-status admin-status--error" role="alert">
          <p>Could not load roles. Try again.</p>
          <button type="button" className="admin-btn" onClick={() => void overview.refetch()}>
            Try again
          </button>
        </div>
      ) : null}
      {overview.data ? (
        <p className="admin-status">Active admins: {overview.data.active_admin_count}</p>
      ) : null}
      <form className="admin-filters" onSubmit={submit}>
        <div className="admin-field">
          <label htmlFor="roles-query">Email or username</label>
          <input
            id="roles-query"
            className="admin-input"
            value={query}
            maxLength={254}
            aria-describedby="roles-query-help"
            onChange={(e) => setQuery(e.target.value)}
          />
          <span id="roles-query-help" className="admin-stat-note">
            Exact match. Enter the full email address or username.
          </span>
        </div>
        <button type="submit" className="admin-btn" disabled={find.isPending || !query.trim()}>
          {find.isPending ? 'Finding...' : 'Find user'}
        </button>
      </form>
      {searched !== null && !user ? <p className="admin-status">No user matches &quot;{searched}&quot;.</p> : null}
      {message ? <p className="admin-status" role="status">{message}</p> : null}
      {user ? (
        <div className="admin-panel">
          <h3>{user.username}</h3>
          <p className="admin-status">
            {user.email}
            {user.display_name ? ` - ${user.display_name}` : ''}{' '}
            {!user.is_active ? <span className="admin-badge admin-badge--neutral">Inactive</span> : null}
          </p>
          {!user.is_active ? <p className="admin-status">{INACTIVE_TEXT}</p> : null}
          <TableWrap minWidth={480} caption="User roles" hint={false}>
            <table className="admin-table">
              <tbody>
                <RoleRow user={user} role="admin" busy={busy} onAction={onAction} />
                <RoleRow user={user} role="analyst" busy={busy} onAction={onAction} />
              </tbody>
            </table>
          </TableWrap>
          {busy ? <p className="admin-status">Saving...</p> : null}
          {error ? (
            <p className="admin-status admin-status--error" role="alert">
              {error}
            </p>
          ) : null}
        </div>
      ) : error ? (
        <p className="admin-status admin-status--error" role="alert">
          {error}
        </p>
      ) : null}
      {overview.data ? <ChangesTable changes={overview.data.changes} /> : null}
      <ConfirmDialog
        open={!!pending && !!copy}
        title={copy?.title ?? ''}
        body={copy?.body ?? ''}
        primaryLabel={copy?.primary ?? ''}
        variant={copy?.variant ?? 'primary'}
        busy={busy}
        onConfirm={() => pending && run(pending)}
        onCancel={() => setPending(null)}
        returnFocusRef={triggerRef}
      />
    </section>
  );
}
