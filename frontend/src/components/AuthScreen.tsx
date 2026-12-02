import {
  ArrowLeft,
  CalendarRange,
  CheckCircle2,
  KeyRound,
  Loader2,
  Lock,
  Mail,
  ShieldCheck,
  UserPlus,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { getSupabaseClient, isSupabaseConfigured } from '../lib/supabase'

export type AuthScreenMode = 'signin' | 'signup' | 'forgot' | 'reset'

interface AuthScreenProps {
  initialMode?: AuthScreenMode
  initialNotice?: string | null
  initialError?: string | null
  onAuthenticated: () => void
  onPasswordResetComplete?: () => void
}

function validateEmail(raw: string): string | null {
  const email = raw.trim()
  if (!email) return 'Please enter your email address.'
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return 'Please enter a valid email address.'
  }
  return null
}

export function AuthScreen({
  initialMode = 'signin',
  initialNotice = null,
  initialError = null,
  onAuthenticated,
  onPasswordResetComplete,
}: AuthScreenProps) {
  const [mode, setMode] = useState<AuthScreenMode>(initialMode)
  const [email, setEmail] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [confirmPendingEmail, setConfirmPendingEmail] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(initialError)
  const [notice, setNotice] = useState<string | null>(initialNotice)

  useEffect(() => {
    setMode(initialMode)
  }, [initialMode])

  useEffect(() => {
    if (initialError) setError(initialError)
  }, [initialError])

  useEffect(() => {
    if (initialNotice) setNotice(initialNotice)
  }, [initialNotice])

  function switchMode(next: AuthScreenMode) {
    setMode(next)
    setConfirmPendingEmail(null)
    setError(null)
    setNotice(null)
  }

  async function handleGoogleSignIn() {
    setError(null)
    setNotice(null)
    const client = getSupabaseClient()
    if (!client) {
      setError('Authentication service is not configured.')
      return
    }
    setSubmitting(true)
    try {
      const { error: oauthErr } = await client.auth.signInWithOAuth({
        provider: 'google',
        options: {
          redirectTo: `${window.location.origin}/auth/callback`,
        },
      })
      if (oauthErr) {
        throw new Error(oauthErr.message || 'Could not start Google sign-in.')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Google sign-in failed.')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleResendConfirmation() {
    if (!confirmPendingEmail) return
    const client = getSupabaseClient()
    if (!client?.auth.resend) return
    setSubmitting(true)
    setError(null)
    try {
      const { error: resendErr } = await client.auth.resend({
        type: 'signup',
        email: confirmPendingEmail,
        options: {
          emailRedirectTo: `${window.location.origin}/auth/confirm`,
        },
      })
      if (resendErr) throw new Error(resendErr.message || 'Could not resend verification email.')
      setNotice(`Verification email resent to ${confirmPendingEmail}. Check your inbox or spam folder.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not resend verification email.')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setNotice(null)

    const client = getSupabaseClient()
    if (!client) {
      setError('Authentication service is not configured.')
      return
    }

    if (mode === 'reset') {
      if (!password.trim() || password.trim().length < 8) {
        setError('Password must be at least 8 non-space characters.')
        return
      }
      if (!confirmPassword.trim() || password !== confirmPassword) {
        setError('New passwords do not match.')
        return
      }
      setSubmitting(true)
      try {
        const { error: updErr } = await client.auth.updateUser({ password })
        if (updErr) throw new Error(updErr.message || 'Could not update password.')
        setPassword('')
        setConfirmPassword('')
        onPasswordResetComplete?.()
        onAuthenticated()
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not update password.')
      } finally {
        setSubmitting(false)
      }
      return
    }

    const cleanedEmail = email.trim()
    const emailErr = validateEmail(cleanedEmail)
    if (emailErr) {
      setError(emailErr)
      return
    }

    if (mode === 'forgot') {
      setSubmitting(true)
      try {
        const { error: resetErr } = await client.auth.resetPasswordForEmail(cleanedEmail, {
          redirectTo: `${window.location.origin}/reset-password`,
        })
        if (resetErr) throw new Error(resetErr.message || 'Could not send reset email.')
        setNotice(
          `If an account exists for ${cleanedEmail}, a password reset link has been sent. Open it to choose a new password.`
        )
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Password reset request failed.')
      } finally {
        setSubmitting(false)
      }
      return
    }

    if (mode === 'signup') {
      if (!password.trim() || password.trim().length < 8) {
        setError('Password must be at least 8 non-space characters.')
        return
      }
      if (!confirmPassword.trim() || password !== confirmPassword) {
        setError('Passwords do not match.')
        return
      }
      setSubmitting(true)
      try {
        const { data, error: signUpErr } = await client.auth.signUp({
          email: cleanedEmail,
          password,
          options: {
            emailRedirectTo: `${window.location.origin}/auth/confirm`,
            data: displayName.trim() ? { display_name: displayName.trim() } : undefined,
          },
        })
        if (signUpErr) throw new Error(signUpErr.message || 'Sign-up failed.')
        if (data?.session) {
          onAuthenticated()
        } else {
          setConfirmPendingEmail(cleanedEmail)
          setPassword('')
          setConfirmPassword('')
          setNotice(
            `Check ${cleanedEmail} and click the verification link to activate your Gist workspace.`
          )
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Sign-up failed.')
      } finally {
        setSubmitting(false)
      }
      return
    }

    if (!password) {
      setError('Please enter your password.')
      return
    }

    setSubmitting(true)
    try {
      const { error: signInErr } = await client.auth.signInWithPassword({
        email: cleanedEmail,
        password,
      })
      if (signInErr) throw new Error(signInErr.message || 'Sign-in failed.')
      onAuthenticated()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.')
    } finally {
      setSubmitting(false)
    }
  }

  const configured = isSupabaseConfigured()

  return (
    <div className="min-h-screen w-full flex items-center justify-center p-4 sm:p-6">
      <div className="w-full max-w-md glass-panel rounded-3xl p-6 sm:p-8 shadow-xl">
        <div className="flex items-center gap-2.5 text-[#111827] mb-5">
          <div className="w-9 h-9 rounded-xl bg-[#111827] text-white flex items-center justify-center">
            <CalendarRange className="w-4.5 h-4.5" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-[20px] font-semibold tracking-tight leading-tight">Gist</h1>
            <p className="text-[12.5px] text-[#475569]">
              Your private Telegram → Planner workspace
            </p>
          </div>
        </div>

        {!configured && (
          <div className="mb-4 rounded-xl border border-[#FCD34D] bg-[#FFFBEB] px-3.5 py-2.5 text-[12.5px] text-[#92400E]">
            Supabase environment variables (`VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`) are not configured.
          </div>
        )}

        {mode === 'forgot' ? (
          <div className="mb-4 flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => switchMode('signin')}
              className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[#334155] hover:text-[#111827] cursor-pointer"
            >
              <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
              Back to sign in
            </button>
            <span className="inline-flex items-center gap-1 text-[12px] font-medium text-[#475569]">
              <KeyRound className="w-3.5 h-3.5" aria-hidden="true" />
              Reset password
            </span>
          </div>
        ) : mode === 'reset' ? (
          <div className="mb-4 rounded-xl border border-[#C7D2FE] bg-[#EEF2FF]/80 px-3.5 py-2.5 text-[12.5px] text-[#1E1B4B] flex items-center gap-2">
            <KeyRound className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>Choose a new password for your Gist account.</span>
          </div>
        ) : (
          <div
            className="grid grid-cols-2 rounded-xl bg-[#EEF2F6] p-1 mb-5 text-[13px] font-medium"
            role="tablist"
            aria-label="Authentication mode"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'signin'}
              onClick={() => switchMode('signin')}
              className={`min-h-[38px] rounded-lg flex items-center justify-center gap-1.5 transition cursor-pointer ${
                mode === 'signin' ? 'bg-white text-[#111827] shadow-xs' : 'text-[#475569]'
              }`}
            >
              <Lock className="w-3.5 h-3.5" aria-hidden="true" />
              Sign in
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'signup'}
              onClick={() => switchMode('signup')}
              className={`min-h-[38px] rounded-lg flex items-center justify-center gap-1.5 transition cursor-pointer ${
                mode === 'signup' ? 'bg-white text-[#111827] shadow-xs' : 'text-[#475569]'
              }`}
            >
              <UserPlus className="w-3.5 h-3.5" aria-hidden="true" />
              Create account
            </button>
          </div>
        )}

        {(mode === 'signin' || mode === 'signup') && (
          <div className="mb-4">
            <button
              type="button"
              disabled={submitting}
              onClick={handleGoogleSignIn}
              className="w-full min-h-[42px] rounded-xl border border-[#CBD5E1] bg-white px-4 py-2 text-[13.5px] font-medium text-[#111827] hover:bg-[#F8FAFC] flex items-center justify-center gap-2.5 disabled:opacity-60 cursor-pointer"
            >
              <svg className="w-4 h-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  fill="#4285F4"
                  d="M23.745 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-8.97Z"
                />
                <path
                  fill="#34A853"
                  d="M12 24c3.3 0 6.08-1.09 8.1-2.96l-3.88-3.05c-1.09.73-2.49 1.16-4.22 1.16-3.24 0-5.99-2.19-6.97-5.13H1.03v3.14C3.04 21.15 7.21 24 12 24Z"
                />
                <path
                  fill="#FBBC05"
                  d="M5.03 14.02c-.25-.73-.39-1.52-.39-2.32s.14-1.59.39-2.32V6.24H1.03C.37 7.56 0 9.04 0 11.7s.37 4.14 1.03 5.46l4-3.14Z"
                />
                <path
                  fill="#EA4335"
                  d="M12 4.75c1.8 0 3.41.62 4.68 1.84l3.51-3.51C18.07 1.19 15.3 0 12 0 7.21 0 3.04 2.85 1.03 6.24l4 3.14C6.01 6.94 8.76 4.75 12 4.75Z"
                />
              </svg>
              Continue with Google
            </button>

            <div className="relative my-4 flex items-center">
              <div className="grow border-t border-[#DCE5EE]" />
              <span className="mx-3 text-[11.5px] uppercase tracking-wider text-[#64748B]">or email</span>
              <div className="grow border-t border-[#DCE5EE]" />
            </div>
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate className="space-y-3.5">
          {mode !== 'reset' && (
            <div>
              <label htmlFor="auth-email" className="block text-[12.5px] font-medium text-[#334155] mb-1">
                Email address
              </label>
              <input
                id="auth-email"
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@university.edu"
                className="w-full min-h-[42px] rounded-xl border border-[#CBD5E1] bg-white px-3.5 text-[14px] text-[#111827] placeholder:text-[#64748B]/70"
              />
            </div>
          )}

          {mode === 'signup' && (
            <div>
              <label htmlFor="auth-display" className="block text-[12.5px] font-medium text-[#334155] mb-1">
                Display name <span className="text-[#64748B] font-normal">(optional)</span>
              </label>
              <input
                id="auth-display"
                type="text"
                autoComplete="name"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="Pri"
                className="w-full min-h-[42px] rounded-xl border border-[#CBD5E1] bg-white px-3.5 text-[14px] text-[#111827] placeholder:text-[#64748B]/70"
              />
            </div>
          )}

          {mode !== 'forgot' && (
            <div>
              <div className="flex items-center justify-between mb-1">
                <label htmlFor="auth-password" className="block text-[12.5px] font-medium text-[#334155]">
                  {mode === 'reset' ? 'New password' : 'Password'}
                </label>
                {mode === 'signin' && (
                  <button
                    type="button"
                    onClick={() => switchMode('forgot')}
                    className="text-[12px] font-medium text-[#2563EB] hover:underline cursor-pointer"
                  >
                    Forgot password?
                  </button>
                )}
              </div>
              <input
                id="auth-password"
                type="password"
                required
                minLength={8}
                autoComplete={mode === 'signin' ? 'current-password' : 'new-password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 8 characters"
                className="w-full min-h-[42px] rounded-xl border border-[#CBD5E1] bg-white px-3.5 text-[14px] text-[#111827] placeholder:text-[#64748B]/70"
              />
            </div>
          )}

          {(mode === 'signup' || mode === 'reset') && (
            <div>
              <label htmlFor="auth-confirm-password" className="block text-[12.5px] font-medium text-[#334155] mb-1">
                Confirm password
              </label>
              <input
                id="auth-confirm-password"
                type="password"
                required
                minLength={8}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Re-enter password"
                className="w-full min-h-[42px] rounded-xl border border-[#CBD5E1] bg-white px-3.5 text-[14px] text-[#111827] placeholder:text-[#64748B]/70"
              />
            </div>
          )}

          {notice && (
            <div className="rounded-xl border border-[#BBF7D0] bg-[#F0FDF4] px-3 py-2.5 text-[12.5px] text-[#166534] space-y-2">
              <div className="flex items-start gap-2">
                <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                <span>{notice}</span>
              </div>
              {confirmPendingEmail && (
                <button
                  type="button"
                  disabled={submitting}
                  onClick={handleResendConfirmation}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#86EFAC] bg-white px-2.5 py-1 text-[12px] font-medium text-[#166534] hover:bg-[#ECFDF5] cursor-pointer"
                >
                  <Mail className="w-3.5 h-3.5" aria-hidden="true" />
                  Resend verification email
                </button>
              )}
            </div>
          )}

          {error && (
            <div className="rounded-xl border border-[#FECACA] bg-[#FEF2F2] px-3 py-2 text-[12.5px] text-[#B91C1C]">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full min-h-[44px] rounded-xl bg-[#111827] text-white text-[14px] font-medium hover:bg-[#1E293B] flex items-center justify-center gap-2 disabled:opacity-60 cursor-pointer"
          >
            {submitting && <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />}
            {mode === 'signin'
              ? 'Sign in'
              : mode === 'signup'
                ? 'Create account'
                : mode === 'forgot'
                  ? 'Send password reset link'
                  : 'Update password'}
          </button>
        </form>

        <div className="mt-5 pt-4 border-t border-[#E2E8F0] flex items-start gap-2 text-[12px] text-[#475569]">
          <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5 text-[#0F766E]" aria-hidden="true" />
          <p>
            Each user connects their own Telegram session and Gemini API key. Credentials are encrypted with Fernet at rest and isolated per account via Row Level Security.
          </p>
        </div>
      </div>
    </div>
  )
}
