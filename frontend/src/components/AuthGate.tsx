import React, { useState, useEffect } from 'react';
import { AlertCircle, HelpCircle, Loader2, ShieldCheck, X } from 'lucide-react';
import { 
  loginWithPassword, 
  signupWithEmail,
  verifyAuth, 
  setAuthToken,
  setOnUnauthorized, 
  verifyGoogleCredential
} from '../api';
import { BrandIcon } from './BrandIcon';
import { buttonPrimary, buttonSecondary, field } from './styles';

interface AuthGateProps {
  children: React.ReactNode;
}

export function AuthGate({ children }: AuthGateProps) {
  const [isAuthenticated, setIsAuthenticated] = useState<boolean | null>(null);
  const [authMode, setAuthMode] = useState<'signin' | 'signup'>('signin');
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isShaking, setIsShaking] = useState(false);
  const [showForgotPassword, setShowForgotPassword] = useState(false);
  const [showTerms, setShowTerms] = useState(false);
  const [showPrivacy, setShowPrivacy] = useState(false);
  const [authProviderLoading, setAuthProviderLoading] = useState<string | null>(null);

  const googleClientId = "842489213804-lnvakm6obbd26vj8qsdi8s3ri3fq1aev.apps.googleusercontent.com";

  // Check auth on mount
  useEffect(() => {
    let mounted = true;

    // Handle OAuth callback token in URL query
    const urlParams = new URLSearchParams(window.location.search);
    const oauthToken = urlParams.get('token');
    const oauthError = urlParams.get('error') || urlParams.get('error_description');
    if (oauthError) {
      setError(`Authentication failed: ${decodeURIComponent(oauthError)}`);
      window.history.replaceState({}, '', window.location.pathname);
    }
    if (oauthToken) {
      setAuthToken(oauthToken);
      window.history.replaceState({}, '', window.location.pathname);
      setIsAuthenticated(true);
      return;
    }

    verifyAuth().then((valid) => {
      if (mounted) {
        setIsAuthenticated(valid);
      }
    });

    setOnUnauthorized(() => {
      setIsAuthenticated(false);
      setError('Session expired. Please sign in again.');
    });

    return () => {
      mounted = false;
    };
  }, []);

  // Initialize Google Identity Services (GIS)
  useEffect(() => {
    if (typeof window === 'undefined') return;

    const setupGoogleGsi = () => {
      const g = (window as any).google;
      if (!g || !g.accounts || !g.accounts.id) return;

      try {
        g.accounts.id.initialize({
          client_id: googleClientId,
          callback: async (response: any) => {
            if (response && response.credential) {
              setAuthProviderLoading('google');
              setError(null);
              try {
                await verifyGoogleCredential(response.credential);
                setIsAuthenticated(true);
              } catch (err: any) {
                setError(err.message || 'Google authentication failed');
                triggerShake();
              } finally {
                setAuthProviderLoading(null);
              }
            }
          },
          auto_select: false,
          cancel_on_tap_outside: true,
        });
      } catch (e) {
        console.warn('Google Identity Services setup note:', e);
      }
    };

    setupGoogleGsi();
    const t1 = setTimeout(setupGoogleGsi, 400);
    return () => clearTimeout(t1);
  }, []);

  const triggerShake = () => {
    setIsShaking(true);
    setTimeout(() => setIsShaking(false), 500);
  };

  // Google Sign-In Handler
  const handleGoogleSignIn = () => {
    setError(null);
    setAuthProviderLoading('google');

    const g = (window as any).google;
    if (g && g.accounts && g.accounts.id) {
      try {
        let promptHandled = false;
        g.accounts.id.prompt((notification: any) => {
          promptHandled = true;
          if (notification.isNotDisplayed() || notification.isSkippedMoment()) {
            console.warn('Google One Tap suppressed or dismissed, redirecting directly to OAuth endpoint:', notification);
            window.location.href = `/api/v1/auth/google/login`;
          }
        });
        // Safety timeout: if prompt doesn't trigger a credential within 1.2s, proceed to direct OAuth redirect
        setTimeout(() => {
          if (!promptHandled && !isAuthenticated) {
            window.location.href = `/api/v1/auth/google/login`;
          }
        }, 1200);
        return;
      } catch (err) {
        console.warn('Google prompt exception, falling back to direct redirect:', err);
      }
    }

    // Direct OAuth redirect flow fallback
    window.location.href = `/api/v1/auth/google/login`;
  };

  // GitHub Sign-In Handler (initiates real GitHub OAuth verification flow)
  const handleGitHubSignIn = () => {
    setError(null);
    setAuthProviderLoading('github');
    window.location.href = `/api/v1/auth/github/login`;
  };

  // Email + Password Submit (Sign In or Sign Up)
  const handleEmailPasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedPassword = password.trim();
    if (!trimmedPassword) {
      setError('Please enter a password.');
      triggerShake();
      return;
    }

    setIsSubmitting(true);
    setError(null);
    setInfoMessage(null);

    try {
      if (authMode === 'signup') {
        const trimmedEmail = email.trim();
        if (!trimmedEmail) {
          setError('Please enter an email address.');
          triggerShake();
          setIsSubmitting(false);
          return;
        }
        await signupWithEmail(trimmedEmail, trimmedPassword, fullName.trim() || undefined);
        setIsAuthenticated(true);
      } else {
        // Sign In mode
        await loginWithPassword(trimmedPassword, email.trim() || undefined);
        setIsAuthenticated(true);
      }
    } catch (err: any) {
      setError(err.message || 'Authentication failed. Please verify credentials.');
      triggerShake();
    } finally {
      setIsSubmitting(false);
    }
  };

  // Loading state while verifying existing session
  if (isAuthenticated === null) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-ground p-4 text-ink">
        <BrandIcon size={40} />
        <p role="status" className="text-sm text-muted">Checking your sign-in…</p>
      </div>
    );
  }

  // If authenticated, render children
  if (isAuthenticated) {
    return <>{children}</>;
  }

  const isSignup = authMode === 'signup';
  const switchMode = () => {
    setAuthMode(isSignup ? 'signin' : 'signup');
    setError(null);
  };

  return (
    <div className="flex min-h-screen flex-col bg-surface text-ink lg:flex-row">
      <section aria-label="What IssueToPR does" className="flex flex-col gap-12 bg-nav px-6 py-5 text-white lg:flex-1 lg:justify-between lg:p-14">
        <div className="flex items-center gap-2.5">
          <BrandIcon size={32} showBadge={false} />
          <span className="font-display text-xl font-bold">IssueToPR</span>
        </div>

        <div className="hidden flex-col gap-10 lg:flex">
          <h1 className="max-w-xl font-display text-[44px] font-bold leading-[1.1] xl:text-[52px]">
            Go from an open issue to a merged pull request
          </h1>
          <div className="flex gap-7">
            <svg width="76" height="304" viewBox="0 0 76 304" fill="none" aria-hidden="true" className="shrink-0">
              <path d="M14 8v288" stroke="#56688A" strokeWidth="4" strokeLinecap="round" />
              <path d="M14 34c0 34 48 22 48 58v112c0 36-48 24-48 62" stroke="#7FA8FF" strokeWidth="4" strokeLinecap="round" />
              <circle cx="14" cy="34" r="10" fill="#16202F" stroke="#FFFFFF" strokeWidth="4" />
              <circle cx="62" cy="114" r="10" fill="#7FA8FF" />
              <circle cx="62" cy="190" r="10" fill="#7FA8FF" />
              <circle cx="14" cy="266" r="12" fill="#B998FF" />
            </svg>
            <ol className="grid grid-rows-[68px_80px_76px_80px] text-lg">
              <li className="pt-5">Pick an issue that nobody else has taken</li>
              <li className="pt-8">Write the fix on your own branch</li>
              <li className="pt-7">Tests and a secret scan run first</li>
              <li className="pt-7">Your pull request gets reviewed and merged</li>
            </ol>
          </div>
        </div>

        <p className="hidden text-nav-text lg:block">IssueToPR never merges a pull request for you.</p>
      </section>

      <main className="flex flex-1 items-center justify-center px-6 py-10">
        <div className={`flex w-full max-w-[380px] flex-col gap-4 ${isShaking ? '-translate-x-2' : ''}`}>
          <h2 className="font-display text-[30px] font-bold leading-tight">{isSignup ? 'Create your account' : 'Sign in'}</h2>

          {error && (
            <p role="alert" className="flex items-start gap-2.5 rounded-lg bg-bad-soft px-4 py-3 text-sm text-bad">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </p>
          )}

          <div className="flex flex-col gap-2.5">
            <button
              type="button"
              onClick={handleGitHubSignIn}
              disabled={Boolean(authProviderLoading)}
              className="flex min-h-[50px] items-center justify-center gap-2.5 rounded-lg bg-nav text-sm font-bold text-white hover:bg-nav-active disabled:cursor-wait disabled:opacity-75 dark:border dark:border-nav-line"
            >
              {authProviderLoading === 'github' && <Loader2 className="h-4 w-4 animate-spin" />}
              {authProviderLoading === 'github' ? 'Connecting to GitHub…' : 'Continue with GitHub'}
            </button>
            <button
              type="button"
              onClick={handleGoogleSignIn}
              disabled={Boolean(authProviderLoading)}
              className={`${buttonSecondary} min-h-[50px] font-bold`}
            >
              {authProviderLoading === 'google' && <Loader2 className="h-4 w-4 animate-spin" />}
              {authProviderLoading === 'google' ? 'Connecting to Google…' : 'Continue with Google'}
            </button>
          </div>

          <div className="flex items-center gap-3 text-sm text-muted">
            <span className="h-px flex-1 bg-line" />
            <span>or use your email</span>
            <span className="h-px flex-1 bg-line" />
          </div>

          <form onSubmit={handleEmailPasswordSubmit} className="flex flex-col gap-4">
            {isSignup && (
              <label className="flex flex-col gap-1.5 text-sm font-semibold">
                Your name
                <input type="text" name="name" autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} className={`${field} min-h-[48px] font-normal`} />
              </label>
            )}
            <label className="flex flex-col gap-1.5 text-sm font-semibold">
              Email
              <input type="email" name="email" autoComplete="email" required={isSignup} value={email} onChange={(e) => setEmail(e.target.value)} className={`${field} min-h-[48px] font-normal`} />
            </label>
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between gap-3">
                <label htmlFor="password" className="text-sm font-semibold">Password</label>
                {!isSignup && (
                  <button type="button" onClick={() => setShowForgotPassword(true)} className="text-sm text-link underline-offset-4 hover:underline">
                    Forgot your password?
                  </button>
                )}
              </div>
              <div className="flex gap-2">
                <input
                  id="password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete={isSignup ? 'new-password' : 'current-password'}
                  required
                  minLength={isSignup ? 6 : undefined}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className={`${field} min-h-[48px] min-w-0 flex-1`}
                />
                <button type="button" onClick={() => setShowPassword(!showPassword)} aria-pressed={showPassword} className={`${buttonSecondary} min-h-[48px] w-[76px]`}>
                  {showPassword ? 'Hide' : 'Show'}
                </button>
              </div>
              {isSignup && <span className="text-sm text-muted">Use at least 6 characters.</span>}
            </div>

            <button type="submit" disabled={isSubmitting || !password.trim()} className={`${buttonPrimary} min-h-[50px] text-base font-bold`}>
              {isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
              {isSubmitting ? (isSignup ? 'Creating account…' : 'Signing in…') : isSignup ? 'Create account' : 'Sign in'}
            </button>
          </form>

          <div className="flex flex-wrap items-center gap-x-2 text-sm">
            <span className="text-muted">{isSignup ? 'Already have an account?' : 'New to IssueToPR?'}</span>
            <button type="button" onClick={switchMode} className="min-h-[44px] font-bold text-link underline underline-offset-4">
              {isSignup ? 'Sign in' : 'Create an account'}
            </button>
          </div>

          <div className="flex gap-5 text-sm text-muted">
            <button type="button" onClick={() => setShowTerms(true)} className="min-h-[36px] hover:underline">Terms of Service</button>
            <button type="button" onClick={() => setShowPrivacy(true)} className="min-h-[36px] hover:underline">Privacy Policy</button>
          </div>
        </div>
      </main>

      {/* Forgot Password / Recovery Modal */}
      {showForgotPassword && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-fade-in">
          <div className="w-full max-w-sm p-6 rounded-2xl bg-white dark:bg-[#111111] border border-slate-200 dark:border-neutral-800 shadow-2xl space-y-4 animate-scale-up text-slate-900 dark:text-white">
            <div className="flex items-center justify-between pb-2 border-b border-slate-100 dark:border-neutral-800">
              <div className="flex items-center gap-2">
                <HelpCircle className="w-4 h-4 text-indigo-500" />
                <h3 className="font-bold text-sm">Account Recovery</h3>
              </div>
              <button 
                type="button"
                onClick={() => setShowForgotPassword(false)}
                className="text-slate-400 hover:text-slate-600 dark:hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            
            <p className="text-xs text-slate-600 dark:text-neutral-300 leading-relaxed">
              If you signed up with <strong className="text-slate-900 dark:text-white">Google</strong> or <strong className="text-slate-900 dark:text-white">GitHub</strong>, you don't need a password — simply click the Google or GitHub button to sign in directly.
            </p>

            <div className="p-3 rounded-xl bg-slate-50 dark:bg-neutral-900 border border-slate-200 dark:border-neutral-800 text-xs text-slate-600 dark:text-neutral-400 space-y-2">
              <div className="flex items-center gap-2 text-indigo-600 dark:text-indigo-400 font-semibold">
                <ShieldCheck className="w-4 h-4" />
                <span>Password Reset</span>
              </div>
              <p className="text-[11px] leading-relaxed">
                To reset an email password, enter your account email and contact support at <span className="font-mono text-slate-800 dark:text-neutral-200">support@issuetopr.dev</span> or ask your organization administrator.
              </p>
            </div>

            <button
              type="button"
              onClick={() => setShowForgotPassword(false)}
              className="w-full py-2 rounded-xl bg-slate-900 dark:bg-white text-white dark:text-black text-xs font-semibold hover:opacity-90 transition"
            >
              Got it
            </button>
          </div>
        </div>
      )}

      {/* Terms of Service Modal */}
      {showTerms && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-fade-in">
          <div className="w-full max-w-lg max-h-[80vh] overflow-y-auto p-6 rounded-2xl bg-white dark:bg-[#111111] border border-slate-200 dark:border-neutral-800 shadow-2xl space-y-4 animate-scale-up text-slate-900 dark:text-white">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-neutral-800">
              <h3 className="font-bold text-base">Terms of Service</h3>
              <button 
                type="button"
                onClick={() => setShowTerms(false)}
                className="text-slate-400 hover:text-slate-600 dark:hover:text-white"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="text-xs text-slate-600 dark:text-neutral-300 space-y-3 leading-relaxed">
              <p><strong>Last Updated:</strong> March 2026</p>
              <p>By accessing or using IssueToPR (&quot;the Platform&quot;), you agree to be bound by these Terms of Service. If you do not agree to these terms, you may not use the Platform.</p>
              <h4 className="font-semibold text-slate-900 dark:text-white">1. Service Description</h4>
              <p>IssueToPR provides autonomous AI software engineering tools to help developers and organizations transform issue tickets into pull requests. You retain full ownership of all code generated and merged into your repositories.</p>
              <h4 className="font-semibold text-slate-900 dark:text-white">2. Repository Access and Security</h4>
              <p>You grant the Platform permission to interact with your authorized repositories solely for the purpose of analyzing issues, running tests, and preparing pull requests as configured in your platform settings.</p>
              <h4 className="font-semibold text-slate-900 dark:text-white">3. Acceptable Use</h4>
              <p>You agree not to use the Platform to generate malicious software, exploit security vulnerabilities, or violate any third-party intellectual property rights.</p>
            </div>
            <button
              type="button"
              onClick={() => setShowTerms(false)}
              className="w-full py-2.5 rounded-xl bg-slate-900 dark:bg-white text-white dark:text-black text-xs font-semibold hover:opacity-90 transition"
            >
              Close
            </button>
          </div>
        </div>
      )}

      {/* Privacy Policy Modal */}
      {showPrivacy && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-fade-in">
          <div className="w-full max-w-lg max-h-[80vh] overflow-y-auto p-6 rounded-2xl bg-white dark:bg-[#111111] border border-slate-200 dark:border-neutral-800 shadow-2xl space-y-4 animate-scale-up text-slate-900 dark:text-white">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-neutral-800">
              <h3 className="font-bold text-base">Privacy Policy</h3>
              <button 
                type="button"
                onClick={() => setShowPrivacy(false)}
                className="text-slate-400 hover:text-slate-600 dark:hover:text-white"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="text-xs text-slate-600 dark:text-neutral-300 space-y-3 leading-relaxed">
              <p><strong>Last Updated:</strong> March 2026</p>
              <p>Your privacy is paramount. IssueToPR complies with standard developer privacy guidelines and data protection regulations.</p>
              <h4 className="font-semibold text-slate-900 dark:text-white">1. Information We Collect</h4>
              <p>We collect account information (such as your email address, name, and GitHub/Google username) when you authenticate. We access repository metadata and code files strictly on an as-needed basis to generate pull requests.</p>
              <h4 className="font-semibold text-slate-900 dark:text-white">2. Code Privacy & Isolation</h4>
              <p>Your proprietary codebase is never used to train public foundation models without your explicit consent. All repository clones run in temporary, isolated sandbox environments.</p>
              <h4 className="font-semibold text-slate-900 dark:text-white">3. Data Deletion</h4>
              <p>You may disconnect your GitHub or Google account and request complete deletion of your workspace data at any time from your platform Settings.</p>
            </div>
            <button
              type="button"
              onClick={() => setShowPrivacy(false)}
              className="w-full py-2.5 rounded-xl bg-slate-900 dark:bg-white text-white dark:text-black text-xs font-semibold hover:opacity-90 transition"
            >
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
