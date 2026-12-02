import { Check, Copy, KeyRound, Loader2, RefreshCw, ShieldAlert, ShieldCheck, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { AdminUserSummary, AuthUser, PasswordResetRequestItem } from '../types'

interface PasswordManagementPanelProps {
  open: boolean
  user?: AuthUser
  onUpdated: () => void
}

interface IssuedCodeState {
  identifier: string
  token: string
  ttlMinutes: number
}

export function PasswordManagementPanel({
  open,
  user,
  onUpdated,
}: PasswordManagementPanelProps) {
  const isAdmin = Boolean(user?.is_admin)

  // Self-service password change
  const [changeOpen, setChangeOpen] = useState(false)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [changingPwd, setChangingPwd] = useState(false)
  const [pwdError, setPwdError] = useState<string | null>(null)
  const [pwdSuccess, setPwdSuccess] = useState<string | null>(null)

  // Personal recovery key
  const [rotatingKey, setRotatingKey] = useState(false)
  const [generatedKey, setGeneratedKey] = useState<string | null>(null)
  const [copiedKey, setCopiedKey] = useState(false)

  // Admin password management
  const [adminLoading, setAdminLoading] = useState(false)
  const [adminError, setAdminError] = useState<string | null>(null)
  const [adminUsers, setAdminUsers] = useState<AdminUserSummary[]>([])
  const [resetRequests, setResetRequests] = useState<PasswordResetRequestItem[]>([])
  const [userSearch, setUserSearch] = useState('')
  const [busyUserId, setBusyUserId] = useState<number | null>(null)
  const [issuedCode, setIssuedCode] = useState<IssuedCodeState | null>(null)
  const [copiedIssuedCode, setCopiedIssuedCode] = useState(false)

  const loadAdminResets = useCallback(async () => {
    if (!isAdmin) return
    setAdminLoading(true)
    setAdminError(null)
    try {
      const res = await fetch('/api/admin/password-resets')
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || `Failed to load password requests (${res.status})`)
      }
      setAdminUsers(data.users || [])
      setResetRequests(data.requests || [])
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : 'Failed to load admin reset queue')
    } finally {
      setAdminLoading(false)
    }
  }, [isAdmin])

  useEffect(() => {
    if (open && isAdmin) {
      loadAdminResets()
    }
    if (!open) {
      setPwdError(null)
      setPwdSuccess(null)
      setGeneratedKey(null)
      setIssuedCode(null)
    }
  }, [open, isAdmin, loadAdminResets])

  const filteredUsers = useMemo(() => {
    const q = userSearch.trim().toLowerCase()
    if (!q) return adminUsers
    return adminUsers.filter(
      (u) =>
        u.identifier.toLowerCase().includes(q) ||
        u.display_name.toLowerCase().includes(q)
    )
  }, [adminUsers, userSearch])

  async function copyText(value: string, setCopied: (v: boolean) => void) {
    try {
      await navigator.clipboard?.writeText(value)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      // Clipboard API may be unavailable in non-HTTPS or test environments
    }
  }

  async function handleChangePassword(e: React.FormEvent) {
    e.preventDefault()
    setPwdError(null)
    setPwdSuccess(null)
    if (newPassword !== confirmPassword) {
      setPwdError('New passwords do not match.')
      return
    }
    setChangingPwd(true)
    try {
      const res = await fetch('/api/auth/change-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || `Failed to change password (${res.status})`)
      }
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setChangeOpen(false)
      setPwdSuccess('Password updated and other sessions signed out.')
    } catch (err) {
      setPwdError(err instanceof Error ? err.message : 'Failed to change password')
    } finally {
      setChangingPwd(false)
    }
  }

  async function handleGenerateRecoveryKey() {
    setRotatingKey(true)
    setPwdError(null)
    try {
      const res = await fetch('/api/auth/recovery-key', { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || `Failed to generate recovery key (${res.status})`)
      }
      setGeneratedKey(data.recovery_key || null)
      onUpdated()
    } catch (err) {
      setPwdError(err instanceof Error ? err.message : 'Failed to generate recovery key')
    } finally {
      setRotatingKey(false)
    }
  }

  async function handleIssueResetCode(userId: number) {
    setBusyUserId(userId)
    setAdminError(null)
    try {
      const res = await fetch(`/api/admin/users/${userId}/reset-token`, { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || `Failed to issue reset code (${res.status})`)
      }
      setIssuedCode({
        identifier: data.identifier,
        token: data.reset_token,
        ttlMinutes: data.ttl_minutes || 30,
      })
      await loadAdminResets()
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : 'Could not issue reset code')
    } finally {
      setBusyUserId(null)
    }
  }

  async function handleDismissRequest(requestId: number) {
    setAdminError(null)
    try {
      const res = await fetch(`/api/admin/password-resets/${requestId}/dismiss`, { method: 'POST' })
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        throw new Error(data.detail || `Failed to dismiss request (${res.status})`)
      }
      await loadAdminResets()
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : 'Could not dismiss request')
    }
  }

  async function handleRevokeSessions(userId: number) {
    setBusyUserId(userId)
    setAdminError(null)
    try {
      const res = await fetch(`/api/admin/users/${userId}/revoke-sessions`, { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || `Failed to revoke sessions (${res.status})`)
      }
      onUpdated()
    } catch (err) {
      setAdminError(err instanceof Error ? err.message : 'Could not revoke sessions')
    } finally {
      setBusyUserId(null)
    }
  }

  return (
    <div className="mt-3 space-y-3">
      {/* Self-service Password & Recovery */}
      <div className="rounded-xl border border-[#DCE5EE] bg-[#FAFBFD] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <KeyRound className="w-4 h-4 text-[#475569]" aria-hidden="true" />
            <div>
              <div className="text-[13px] font-semibold text-[#111827]">Password &amp; Recovery</div>
              <div className="text-[11.5px] text-[#475569]">
                Recovery key: {user?.has_recovery_key ? 'Saved' : 'Not set'}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              setChangeOpen((v) => !v)
              setPwdError(null)
              setPwdSuccess(null)
            }}
            className="rounded-lg border border-[#CBD5E1] bg-white px-2.5 py-1 text-[12px] font-medium text-[#334155] hover:bg-[#F1F5F9] cursor-pointer"
          >
            {changeOpen ? 'Cancel' : 'Change password'}
          </button>
        </div>

        {pwdError && (
          <div role="alert" className="rounded-lg bg-[#FEF2F2] border border-[#FECACA] px-2.5 py-1.5 text-[12px] text-[#991B1B]">
            {pwdError}
          </div>
        )}
        {pwdSuccess && (
          <div role="status" className="rounded-lg bg-[#ECFDF5] border border-[#A7F3D0] px-2.5 py-1.5 text-[12px] text-[#065F46]">
            {pwdSuccess}
          </div>
        )}

        {changeOpen && (
          <form onSubmit={handleChangePassword} className="space-y-2 pt-1 border-t border-[#E2E8F0]">
            <input
              type="password"
              required
              autoComplete="current-password"
              aria-label="Current password"
              placeholder="Current password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              className="w-full min-h-[38px] rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1.5 text-[12.5px] text-[#111827] placeholder:text-[#94A3B8]"
            />
            <input
              type="password"
              required
              minLength={6}
              autoComplete="new-password"
              aria-label="New password"
              placeholder="New password (min 6 chars)"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="w-full min-h-[38px] rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1.5 text-[12.5px] text-[#111827] placeholder:text-[#94A3B8]"
            />
            <input
              type="password"
              required
              minLength={6}
              autoComplete="new-password"
              aria-label="Confirm new password"
              placeholder="Confirm new password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              className="w-full min-h-[38px] rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1.5 text-[12.5px] text-[#111827] placeholder:text-[#94A3B8]"
            />
            <button
              type="submit"
              disabled={changingPwd}
              className="w-full min-h-[36px] inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#111827] px-3 py-1.5 text-[12px] font-medium text-white hover:bg-[#1E293B] disabled:opacity-60 cursor-pointer"
            >
              {changingPwd && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              Update password
            </button>
          </form>
        )}

        <div className="pt-1 border-t border-[#E2E8F0] space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[12px] text-[#475569]">
              Single-use backup key for self-service recovery
            </span>
            <button
              type="button"
              disabled={rotatingKey}
              onClick={handleGenerateRecoveryKey}
              className="shrink-0 rounded-lg border border-[#CBD5E1] bg-white px-2.5 py-1 text-[12px] font-medium text-[#111827] hover:bg-[#F1F5F9] disabled:opacity-60 cursor-pointer"
            >
              {rotatingKey
                ? 'Generating...'
                : user?.has_recovery_key
                  ? 'Regenerate key'
                  : 'Generate key'}
            </button>
          </div>

          {generatedKey && (
            <div className="rounded-lg bg-[#FFFBEB] border border-[#FCD34D] p-2.5 space-y-1.5">
              <div className="text-[11.5px] font-medium text-[#92400E]">
                Save this recovery key now — it is single-use and shown only once:
              </div>
              <div className="flex items-center justify-between gap-2 rounded-md bg-white border border-[#FDE68A] px-2 py-1.5">
                <code className="font-mono text-[12px] font-semibold text-[#111827] select-all break-all">
                  {generatedKey}
                </code>
                <button
                  type="button"
                  onClick={() => copyText(generatedKey, setCopiedKey)}
                  className="shrink-0 inline-flex items-center gap-1 rounded px-2 py-1 text-[11.5px] font-medium text-[#334155] hover:bg-[#F1F5F9] cursor-pointer"
                >
                  {copiedKey ? <Check className="w-3.5 h-3.5 text-[#047857]" /> : <Copy className="w-3.5 h-3.5" />}
                  {copiedKey ? 'Copied' : 'Copy'}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Admin Password Management */}
      {isAdmin && (
        <div className="rounded-xl border border-[#CBD5E1] bg-white p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-[#111827]" aria-hidden="true" />
              <div>
                <div className="text-[13px] font-semibold text-[#111827]">
                  Admin · Password Management
                </div>
                <div className="text-[11.5px] text-[#475569]">
                  {resetRequests.length} open reset request{resetRequests.length === 1 ? '' : 's'}
                </div>
              </div>
            </div>
            <button
              type="button"
              aria-label="Refresh password reset requests"
              onClick={loadAdminResets}
              disabled={adminLoading}
              className="w-8 h-8 rounded-lg border border-[#DCE5EE] flex items-center justify-center text-[#475569] hover:text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${adminLoading ? 'animate-spin' : ''}`} />
            </button>
          </div>

          {adminError && (
            <div role="alert" className="rounded-lg bg-[#FEF2F2] border border-[#FECACA] px-2.5 py-1.5 text-[12px] text-[#991B1B]">
              {adminError}
            </div>
          )}

          {issuedCode && (
            <div className="rounded-lg bg-[#EFF6FF] border border-[#BFDBFE] p-2.5 space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-semibold text-[#1E3A8A]">
                  One-time reset code for {issuedCode.identifier}
                </span>
                <button
                  type="button"
                  aria-label="Close issued reset code"
                  onClick={() => setIssuedCode(null)}
                  className="text-[#475569] hover:text-[#111827] cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
              <div className="flex items-center justify-between gap-2 rounded-md bg-white border border-[#BFDBFE] px-2 py-1.5">
                <code className="font-mono text-[12px] font-semibold text-[#111827] select-all break-all">
                  {issuedCode.token}
                </code>
                <button
                  type="button"
                  onClick={() => copyText(issuedCode.token, setCopiedIssuedCode)}
                  className="shrink-0 inline-flex items-center gap-1 rounded px-2 py-1 text-[11.5px] font-medium text-[#334155] hover:bg-[#F1F5F9] cursor-pointer"
                >
                  {copiedIssuedCode ? <Check className="w-3.5 h-3.5 text-[#047857]" /> : <Copy className="w-3.5 h-3.5" />}
                  {copiedIssuedCode ? 'Copied' : 'Copy'}
                </button>
              </div>
              <div className="text-[11px] text-[#1E40AF]">
                Single-use · expires in {issuedCode.ttlMinutes} minutes. Share privately with the user to enter under Forgot password.
              </div>
            </div>
          )}

          {/* Pending / Issued Reset Requests */}
          {resetRequests.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-[11.5px] font-semibold uppercase tracking-wide text-[#475569]">
                Reset Requests
              </div>
              <div className="space-y-1.5">
                {resetRequests.map((req) => (
                  <div
                    key={req.id}
                    className="rounded-lg border border-[#E2E8F0] bg-[#FAFBFD] p-2.5 space-y-1.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-[12.5px] font-medium text-[#111827] truncate">
                          {req.display_name}
                        </div>
                        <div className="text-[11.5px] font-mono text-[#475569] truncate">
                          {req.identifier}
                        </div>
                      </div>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          req.status === 'issued'
                            ? 'bg-[#EFF6FF] text-[#1D4ED8]'
                            : 'bg-[#FFFBEB] text-[#B45309]'
                        }`}
                      >
                        {req.status === 'issued' ? 'Code issued' : 'Pending'}
                      </span>
                    </div>
                    {req.note && (
                      <p className="text-[11.5px] text-[#334155] bg-white border border-[#E2E8F0] rounded px-2 py-1">
                        {req.note}
                      </p>
                    )}
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={busyUserId === req.user_id}
                        onClick={() => handleIssueResetCode(req.user_id)}
                        className="rounded-md bg-[#111827] px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-[#1E293B] disabled:opacity-60 cursor-pointer"
                      >
                        {req.status === 'issued' ? 'Reissue code' : 'Issue reset code'}
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDismissRequest(req.id)}
                        className="rounded-md border border-[#CBD5E1] bg-white px-2.5 py-1 text-[11.5px] font-medium text-[#475569] hover:bg-[#F1F5F9] cursor-pointer"
                      >
                        Dismiss
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* All Workspace Accounts */}
          <div className="space-y-1.5 pt-1 border-t border-[#E2E8F0]">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11.5px] font-semibold uppercase tracking-wide text-[#475569]">
                Accounts ({adminUsers.length})
              </span>
              {adminUsers.length > 4 && (
                <input
                  type="search"
                  aria-label="Filter accounts"
                  placeholder="Filter accounts..."
                  value={userSearch}
                  onChange={(e) => setUserSearch(e.target.value)}
                  className="w-36 rounded-lg border border-[#CBD5E1] bg-white px-2 py-1 text-[11.5px] text-[#111827] placeholder:text-[#94A3B8]"
                />
              )}
            </div>

            <div className="max-h-52 overflow-y-auto space-y-1.5 pr-0.5">
              {filteredUsers.map((u) => (
                <div
                  key={u.id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-[#E2E8F0] bg-[#FAFBFD] px-2.5 py-2"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="text-[12.5px] font-medium text-[#111827] truncate">
                        {u.display_name}
                      </span>
                      {u.is_admin && (
                        <span className="rounded bg-[#111827] px-1.5 py-0.5 text-[10px] font-semibold text-white">
                          Admin
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] font-mono text-[#475569] truncate">
                      {u.identifier}
                    </div>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      disabled={busyUserId === u.id}
                      onClick={() => handleIssueResetCode(u.id)}
                      className="rounded-md border border-[#CBD5E1] bg-white px-2 py-1 text-[11px] font-medium text-[#111827] hover:bg-[#F1F5F9] disabled:opacity-60 cursor-pointer"
                    >
                      Reset code
                    </button>
                    <button
                      type="button"
                      title="Revoke active sessions"
                      aria-label={`Revoke sessions for ${u.identifier}`}
                      disabled={busyUserId === u.id}
                      onClick={() => handleRevokeSessions(u.id)}
                      className="rounded-md border border-[#FECACA] bg-white p-1 text-[#991B1B] hover:bg-[#FEF2F2] disabled:opacity-60 cursor-pointer"
                    >
                      <ShieldAlert className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
