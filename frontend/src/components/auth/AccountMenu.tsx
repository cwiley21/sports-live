import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { authAPI } from '../../api/client';
import { signOut } from '../../auth/session';
import { PUBLIC_DEMO } from '../../config/demo';
import { useAppStore } from '../../store/appStore';
import '../../styles/Account.css';

function AuthedMenu() {
  const user = useAppStore((s) => s.user);
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const name = user?.display_name || 'Account';

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
        setEditing(false);
        setError(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        setEditing(false);
        setError(null);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const trimmed = draft.trim();
  const valid = trimmed.length >= 2 && trimmed.length <= 32;

  const save = async () => {
    if (!valid || saving) return;
    setSaving(true);
    setError(null);
    try {
      const res = await authAPI.updateMe(trimmed);
      useAppStore.getState().setDisplayName(res?.display_name ?? trimmed);
      setEditing(false);
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : 'Could not update name');
    } finally {
      setSaving(false);
    }
  };

  const handleSignOut = async () => {
    setError(null);
    if (!(await signOut())) {
      setError('Could not sign out. You are still signed in. Please try again.');
      return;
    }
    setOpen(false);
    navigate('/scores');
  };

  return (
    <div className="account-menu" ref={rootRef}>
      <button
        type="button"
        ref={triggerRef}
        className="account-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="account-name">{name}</span>
      </button>
      {open && (
        <div className="account-popover" role="menu">
          <div className="account-popover-name">{name}</div>
          {editing ? (
            <form
              className="account-edit"
              onSubmit={(e) => {
                e.preventDefault();
                void save();
              }}
            >
              <input
                type="text"
                value={draft}
                maxLength={32}
                autoFocus
                aria-label="Display name"
                onChange={(e) => setDraft(e.target.value)}
              />
              <div className="account-edit-actions">
                <button type="submit" disabled={!valid || saving}>
                  {saving ? 'Saving...' : 'Save'}
                </button>
                <button type="button" onClick={() => { setEditing(false); setError(null); }}>
                  Cancel
                </button>
              </div>
              {error && <div className="account-error">{error}</div>}
            </form>
          ) : (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setDraft(user?.display_name ?? '');
                setError(null);
                setEditing(true);
              }}
            >
              Edit name
            </button>
          )}
          {user?.roles?.includes('admin') && (
            <Link
              to="/admin"
              role="menuitem"
              className="account-admin-link"
              onClick={() => setOpen(false)}
            >
              Admin
            </Link>
          )}
          {(user?.roles?.includes('analyst') || user?.roles?.includes('admin')) && (
            <Link
              to="/sportradar-preview"
              role="menuitem"
              className="account-sportradar-link account-admin-link"
              onClick={() => setOpen(false)}
            >
              Sportradar preview
            </Link>
          )}
          <button type="button" role="menuitem" onClick={() => void handleSignOut()}>
            Sign out
          </button>
          {error && !editing && <div className="account-error" role="alert">{error}</div>}
        </div>
      )}
    </div>
  );
}

export function AccountMenu() {
  if (PUBLIC_DEMO) return null;
  return <AccountMenuInner />;
}

function AccountMenuInner() {
  const authStatus = useAppStore((s) => s.authStatus);
  if (authStatus === 'unknown') return null;
  if (authStatus === 'guest') {
    return (
      <Link to="/login" className="account-signin">
        Sign in
      </Link>
    );
  }
  return <AuthedMenu />;
}
