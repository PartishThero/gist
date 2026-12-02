import {
  ArrowLeft,
  CalendarRange,
  CheckCircle2,
  KeyRound,
  Loader2,
  Lock,
  ShieldCheck,
  Sparkles,
  UserPlus,
} from 'lucide-react'
import { useState } from 'react'
import type { AuthMeResponse, AuthUser } from '../types'

interface AuthScreenProps {
  authInfo: AuthMeResponse
  onAuthenticated: (user: AuthUser) => void
}

type AuthMode = 'login' | 'register' | 'claim' | 'forgot'
type ForgotStep = 'request' | 'reset'

export function AuthScreen({ authInfo, onAuthenticated }: AuthScreenProps) {
  const defaultMode: AuthMode = authInfo.has_unclaimed_admin ? 'claim' : 'login'
  const [mode, setMode] = useState<AuthMode>(defaultMode)
  const [forgotStep, setForgotStep] = useState<ForgotStep>('request')
  const [identifier, setIdentifier] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [resetCode, setResetCode] = useState('')
  const [resetNote, setResetNote] = useState('')
  const [importEnv, setImportEnv] = useState(Boolean(authInfo.env_import_available))
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  function switchMode(next: AuthMode) {
    setMode(next)
    setError(null)
    setNotice(null)
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setNotice(null)

    if (mode === 'forgot' && forgotStep === 'reset' && password !== confirmPassword) {
      setError('New passwords do not match.')
      return
    }

    setSubmitting(true)
    try {
      if (mode === 'forgot' && forgotStep === 'request') {
        const res = await fetch('/api/auth/forgot-password', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            identifier: identifier.trim(),
            note: resetNote.trim(),
          }),
        })
        const data = await res.json().catch(() => ({}))
        if (!res.ok) {
          throw new Error(data.detail || `Request failed (${res.status})`)
        }
        setNotice(
          data.message ||
            'If an account exists for that identifier, a reset request has been recorded for the workspace administrator.'
        )
        setResetNote('')
        return
      }

      if (mode === 'forgot' && forgotStep === 'reset') {
        const res = await fetch('/api/auth/reset-password', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            identifier: identifier.trim(),
            code: resetCode.trim(),
            new_password: password,
          }),
        })
        const data = await res.json().catch(() => ({}))
        if (!res.ok) {
          throw new Error(data.detail || `Password reset failed (${res.status})`)
        }
        setPassword('')
        setConfirmPassword('')
        setResetCode('')
        setMode('login')
        setNotice(data.message || 'Password updated. Sign in with your new password.')
        return
      }

      const endpoint =
        mode === 'claim'
          ? '/api/auth/claim-admin'
          : mode === 'register'
            ? '/api/auth/register'
            : '/api/auth/login'

      const payload: Record<string, unknown> = {
        identifier: identifier.trim(),
        password,
      }
      if (mode === 'register') {
        payload.display_name = displayName.trim()
      } else if (mode === 'claim') {
        payload.display_name = displayName.trim() || 'Admin'
        payload.import_env = importEnv
      }

      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || `Authentication failed (${res.status})`)
      }
      if (data.user) {
        onAuthenticated(data.user)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="min-h-screen w-full flex items-center justify-center p-4 sm:p-6">
      <div className="w-full max-w-[460px] rounded-[28px] glass-shell p-3 sm:p-4">
        <div className="rounded-[22px] glass-panel p-6 sm:p-7 space-y-5">
          {/* Brand header */}
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="w-11 h-11 rounded-2xl bg-[#111827] text-white flex items-center justify-center shrink-0 shadow-xs">
                <CalendarRange className="w-5 h-5" aria-hidden="true" />
              </div>
              <div>
                <h1 className="text-[20px] font-semibold tracking-tight text-[#111827]">
                  Gist
                </h1>
                <p className="text-[12.5px] text-[#475569]">
                  Calm planner for your Telegram group chats
                </p>
              </div>
            </div>
          </div>

          {/* Claim banner if migrating existing workspace */}
          {authInfo.has_unclaimed_admin && (
            <div className="rounded-xl bg-[#F0F7FF] border border-[#BFDBFE] px-3.5 py-2.5 text-[12.5px] text-[#1E3A8A]">
              <div className="font-semibold flex items-center gap-1.5">
                <Sparkles className="w-3.5 h-3.5" aria-hidden="true" />
                Existing workspace ready ({authInfo.group_title || 'Saved'} ·{' '}
                {authInfo.update_count ?? 0} updates)
              </div>
              <p className="mt-0.5 text-[#1E40AF]">
                Set your admin username &amp; password below to lock and keep your existing data.
              </p>
            </div>
          )}

          {/* Mode tabs */}
          {mode !== 'forgot' ? (
            <div
              role="tablist"
              aria-label="Authentication mode"
              className="grid gap-1 rounded-xl bg-[#EEF2F6] p-1"
              style={{
                gridTemplateColumns: authInfo.has_unclaimed_admin
                  ? 'repeat(3, minmax(0, 1fr))'
                  : 'repeat(2, minmax(0, 1fr))',
              }}
            >
              {authInfo.has_unclaimed_admin && (
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === 'claim'}
                  onClick={() => switchMode('claim')}
                  className={`min-h-[36px] rounded-lg px-2 py-1.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
                    mode === 'claim'
                      ? 'bg-white text-[#111827] shadow-xs font-semibold'
                      : 'text-[#475569] hover:text-[#111827]'
                  }`}
                >
                  Claim workspace
                </button>
              )}
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'login'}
                onClick={() => switchMode('login')}
                className={`min-h-[36px] rounded-lg px-2 py-1.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
                  mode === 'login'
                    ? 'bg-white text-[#111827] shadow-xs font-semibold'
                    : 'text-[#475569] hover:text-[#111827]'
                }`}
              >
                Sign in
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'register'}
                onClick={() => switchMode('register')}
                className={`min-h-[36px] rounded-lg px-2 py-1.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
                  mode === 'register'
                    ? 'bg-white text-[#111827] shadow-xs font-semibold'
                      : 'text-[#475569] hover:text-[#111827]'
                }`}
              >
                Create account
              </button>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  onClick={() => switchMode('login')}
                  className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[#475569] hover:text-[#111827] cursor-pointer"
                >
                  <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
                  Back to sign in
                </button>
                <span className="text-[12px] font-medium text-[#475569]">Account recovery</span>
              </div>

              <div
                role="tablist"
                aria-label="Password recovery step"
                className="grid grid-cols-2 gap-1 rounded-xl bg-[#EEF2F6] p-1"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={forgotStep === 'request'}
                  onClick={() => {
                    setForgotStep('request')
                    setError(null)
                    setNotice(null)
                  }}
                  className={`min-h-[36px] rounded-lg px-2 py-1.5 text-[12px] font-medium transition-colors cursor-pointer ${
                    forgotStep === 'request'
                      ? 'bg-white text-[#111827] shadow-xs font-semibold'
                      : 'text-[#475569] hover:text-[#111827]'
                  }`}
                >
                  Request reset
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={forgotStep === 'reset'}
                  onClick={() => {
                    setForgotStep('reset')
                    setError(null)
                    setNotice(null)
                  }}
                  className={`min-h-[36px] rounded-lg px-2 py-1.5 text-[12px] font-medium transition-colors cursor-pointer ${
                    forgotStep === 'reset'
                      ? 'bg-white text-[#111827] shadow-xs font-semibold'
                      : 'text-[#475569] hover:text-[#111827]'
                  }`}
                >
                  Enter code or key
                </button>
              </div>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-3.5">
            {(mode === 'register' || mode === 'claim') && (
              <div>
                <label
                  htmlFor="auth-display-name"
                  className="block text-[12px] font-medium text-[#334155] mb-1"
                >
                  Display name
                </label>
                <input
                  id="auth-display-name"
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder={mode === 'claim' ? 'Your name (Admin)' : 'Priya Sharma'}
                  className="w-full min-h-[42px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-2 text-[13.5px] text-[#111827] placeholder:text-[#94A3B8] focus:outline-none focus:border-[#111827]"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="auth-identifier"
                className="block text-[12px] font-medium text-[#334155] mb-1"
              >
                Email or username
              </label>
              <input
                id="auth-identifier"
                type="text"
                required
                minLength={3}
                autoComplete="username"
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder="you@college.edu or username"
                className="w-full min-h-[42px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-2 text-[13.5px] text-[#111827] placeholder:text-[#94A3B8] focus:outline-none focus:border-[#111827]"
              />
            </div>

            {mode === 'forgot' && forgotStep === 'request' && (
              <div>
                <label
                  htmlFor="auth-reset-note"
                  className="block text-[12px] font-medium text-[#334155] mb-1"
                >
                  Note for administrator <span className="text-[#94A3B8]">(optional)</span>
                </label>
                <input
                  id="auth-reset-note"
                  type="text"
                  maxLength={240}
                  value={resetNote}
                  onChange={(e) => setResetNote(e.target.value)}
                  placeholder="e.g. Need a one-time code to sign back in"
                  className="w-full min-h-[42px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-2 text-[13.5px] text-[#111827] placeholder:text-[#94A3B8] focus:outline-none focus:border-[#111827]"
                />
              </div>
            )}

            {mode === 'forgot' && forgotStep === 'reset' && (
              <div>
                <label
                  htmlFor="auth-reset-code"
                  className="block text-[12px] font-medium text-[#334155] mb-1"
                >
                  Reset code or personal recovery key
                </label>
                <input
                  id="auth-reset-code"
                  type="text"
                  required
                  minLength={4}
                  autoComplete="one-time-code"
                  value={resetCode}
                  onChange={(e) => setResetCode(e.target.value)}
                  placeholder="Paste admin reset code or XXXX-XXXX-..."
                  className="w-full min-h-[42px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-2 font-mono text-[13px] text-[#111827] placeholder:font-sans placeholder:text-[#94A3B8] focus:outline-none focus:border-[#111827]"
                />
              </div>
            )}

            {(mode !== 'forgot' || forgotStep === 'reset') && (
              <div>
                <div className="flex items-center justify-between gap-2 mb-1">
                  <label
                    htmlFor="auth-password"
                    className="block text-[12px] font-medium text-[#334155]"
                  >
                    {mode === 'forgot' ? 'New password' : 'Password'}
                  </label>
                  {mode === 'login' && (
                    <button
                      type="button"
                      onClick={() => {
                        setPassword('')
                        setConfirmPassword('')
                        setForgotStep('request')
                        switchMode('forgot')
                      }}
                      className="text-[12px] font-medium text-[#475569] hover:text-[#111827] cursor-pointer"
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <input
                  id="auth-password"
                  type="password"
                  required
                  minLength={mode === 'login' ? 1 : 6}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={mode === 'login' ? '••••••••' : 'At least 6 characters'}
                  className="w-full min-h-[42px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-2 text-[13.5px] text-[#111827] placeholder:text-[#94A3B8] focus:outline-none focus:border-[#111827]"
                />
              </div>
            )}

            {mode === 'forgot' && forgotStep === 'reset' && (
              <div>
                <label
                  htmlFor="auth-confirm-password"
                  className="block text-[12px] font-medium text-[#334155] mb-1"
                >
                  Confirm new password
                </label>
                <input
                  id="auth-confirm-password"
                  type="password"
                  required
                  minLength={6}
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter new password"
                  className="w-full min-h-[42px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-2 text-[13.5px] text-[#111827] placeholder:text-[#94A3B8] focus:outline-none focus:border-[#111827]"
                />
              </div>
            )}

            {mode === 'claim' && authInfo.env_import_available && (
              <label className="flex items-start gap-2.5 rounded-xl bg-white/80 border border-[#DCE5EE] px-3 py-2.5 text-[12.5px] text-[#334155] cursor-pointer">
                <input
                  type="checkbox"
                  checked={importEnv}
                  onChange={(e) => setImportEnv(e.target.checked)}
                  className="mt-0.5 w-4 h-4"
                />
                <span>
                  Import existing server <code className="font-mono text-[11.5px]">.env</code>{' '}
                  Telegram session, group ID &amp; Gemini API key into this admin account
                </span>
              </label>
            )}

            {error && (
              <div
                role="alert"
                className="rounded-xl bg-[#FEF2F2] border border-[#FECACA] px-3 py-2 text-[12.5px] text-[#991B1B]"
              >
                {error}
              </div>
            )}

            {notice && (
              <div
                role="status"
                className="rounded-xl bg-[#ECFDF5] border border-[#A7F3D0] px-3 py-2 text-[12.5px] text-[#065F46] space-y-1.5"
              >
                <div className="flex items-start gap-1.5">
                  <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                  <span>{notice}</span>
                </div>
                {mode === 'forgot' && forgotStep === 'request' && (
                  <button
                    type="button"
                    onClick={() => {
                      setForgotStep('reset')
                      setNotice(null)
                    }}
                    className="text-[12px] font-semibold text-[#047857] hover:underline cursor-pointer"
                  >
                    I already have a reset code or recovery key →
                  </button>
                )}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full min-h-[44px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#111827] px-4 py-2.5 text-[13.5px] font-semibold text-white hover:bg-[#1E293B] active:scale-[0.98] disabled:opacity-60 transition-all cursor-pointer"
            >
              {submitting ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : mode === 'register' ? (
                <UserPlus className="w-4 h-4" />
              ) : mode === 'forgot' ? (
                <KeyRound className="w-4 h-4" />
              ) : (
                <Lock className="w-4 h-4" />
              )}
              <span>
                {mode === 'claim'
                  ? 'Claim workspace & continue'
                  : mode === 'register'
                    ? 'Create personal workspace'
                    : mode === 'forgot'
                      ? forgotStep === 'request'
                        ? 'Send reset request'
                        : 'Set new password'
                      : 'Sign in'}
              </span>
            </button>
          </form>

          <div className="pt-2 border-t border-[#E2E8F0] flex items-start gap-2 text-[12px] text-[#475569]">
            <ShieldCheck className="w-4 h-4 text-[#334155] shrink-0 mt-0.5" aria-hidden="true" />
            <span>
              Bring your own Telegram account, group chats &amp; free Gemini API key. Credentials are
              encrypted at rest and never shared across accounts.
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}
