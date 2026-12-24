import { useEffect, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import { API_BASE_URL, authAPI } from '../api/client';
import { useAppStore } from '../store/appStore';
import '../styles/pages.css';

interface Provider {
  name: string;
  enabled: boolean;
}

const LABELS: Record<string, string> = {
  google: 'Google',
  github: 'GitHub',
  discord: 'Discord',
};

function label(name: string) {
  return LABELS[name.toLowerCase()] ?? name;
}

// Fixed codes from the OAuth callback redirect. The URL value itself is never displayed, so a
// crafted link cannot put its own text in this banner. A Map also ignores names like "constructor".
const SIGN_IN_FAILED = 'Sign-in failed. Please try again.';
const AUTH_ERRORS = new Map<string, string>([
  ['email_conflict', 'An account with this email already exists. Sign in with the provider you used originally.'],
  ['email_unverified', 'Please verify your email with this provider, then sign in again.'],
  ['email_missing', 'This provider did not share an email address. Try another sign-in option.'],
  ['account_disabled', 'This account is disabled.'],
  ['oauth_failed', SIGN_IN_FAILED],
]);

function authErrorMessage(code: string | null): string | null {
  if (code === null) return null;
  return AUTH_ERRORS.get(code) ?? SIGN_IN_FAILED;
}

export function LoginPage() {
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const locState = location.state as { from?: string; reason?: string } | null;
  const from = locState?.from;
  const [expired] = useState(locState?.reason === 'expired');
  const urlError = authErrorMessage(searchParams.get('error'));
  const [providers, setProviders] = useState<Provider[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    useAppStore.getState().clearSessionExpired();
  }, []);

  useEffect(() => {
    const fetchProviders = async () => {
      try {
        const data = await authAPI.getProviders();
        setProviders(data.providers || []);
      } catch {
        setError('Unable to load login providers');
      }
    };

    fetchProviders();
  }, []);

  const handleLogin = (provider: string) => {
    try {
      if (from && from.startsWith('/') && !from.startsWith('//')) {
        sessionStorage.setItem('auth-next', from);
      } else {
        sessionStorage.removeItem('auth-next');
      }
    } catch {
      /* ignore */
    }
    window.location.href = `${API_BASE_URL}/auth/login/${provider}`;
  };

  return (
    <div className="page">
      <div className="swiss-state-shell">
        <h1>Sign in</h1>
        <p>Sign in locally to make virtual picks, track ROI and CLV, and manage models.</p>
        {expired && <div className="error">Your session expired, please sign in again</div>}
        {urlError && <div className="error">{urlError}</div>}
        {error && <div className="error">{error}</div>}
        {providers.length === 0 && !error && <div className="loading">Loading providers...</div>}
        <div className="swiss-state-actions">
          {providers.map((provider) => (
            <button
              key={provider.name}
              className="swiss-btn-primary"
              onClick={() => handleLogin(provider.name)}
              disabled={!provider.enabled}
            >
              {provider.enabled ? `Continue with ${label(provider.name)}` : `${label(provider.name)}: Not configured`}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
