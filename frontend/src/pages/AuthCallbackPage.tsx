import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { authAPI } from '../api/client';
import { clearUserState } from '../auth/session';
import { useAppStore } from '../store/appStore';
import '../styles/pages.css';

function consumeNextPath(): string {
  let next: string | null = null;
  try {
    next = sessionStorage.getItem('auth-next');
    sessionStorage.removeItem('auth-next');
  } catch {
    /* ignore */
  }
  if (
    next &&
    next.startsWith('/') &&
    !next.startsWith('//') &&
    !next.startsWith('/login') &&
    !next.startsWith('/auth/')
  ) {
    return next;
  }
  return '/picks';
}

export function AuthCallbackPage() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const finalizeLogin = async () => {
      try {
        clearUserState();
        const me = await authAPI.getMe();
        useAppStore.getState().setUser(me);
        navigate(consumeNextPath(), { replace: true });
      } catch {
        setError('Login failed. Please try again.');
      }
    };

    void finalizeLogin();
  }, [navigate]);

  return (
    <div className="page">
      <div className="predictions-page">
        <h1>Signing you in...</h1>
        {error ? (
          <div className="error">
            {error} <Link to="/login">Back to login</Link>
          </div>
        ) : (
          <div className="loading">Finishing login</div>
        )}
      </div>
    </div>
  );
}
