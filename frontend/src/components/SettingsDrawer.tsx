import { Clock, Link2, LogOut, X } from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import type { StatusInfo } from '../types'
import { PasswordManagementPanel } from './PasswordManagementPanel'

interface SettingsDrawerProps {
  open: boolean
  statusInfo: StatusInfo | null
  showAnalogClock: boolean
  onToggleAnalogClock: (next: boolean) => void
  onOpenConnections: () => void
  onUpdated: () => void
  onLogout: () => void
  onClose: () => void
}

export function SettingsDrawer({
  open,
  statusInfo,
  showAnalogClock,
  onToggleAnalogClock,
  onOpenConnections,
  onUpdated,
  onLogout,
  onClose,
}: SettingsDrawerProps) {
  const reduced = useReducedMotion()

  return (
    <AnimatePresence>
      {open && (
        <div
          className="fixed inset-0 z-50 flex justify-end"
          role="dialog"
          aria-modal="true"
          aria-label="Settings"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.2 }}
            onClick={onClose}
            className="fixed inset-0 bg-[#0F172A]/20 backdrop-blur-[2px]"
          />

          <motion.aside
            initial={reduced ? { opacity: 0 } : { x: '100%' }}
            animate={{ x: 0, opacity: 1 }}
            exit={reduced ? { opacity: 0 } : { x: '100%' }}
            transition={{
              duration: reduced ? 0.01 : 0.28,
              ease: [0.32, 0.72, 0, 1],
            }}
            className="relative z-10 w-full max-w-md bg-white border-l border-[#DCE5EE] shadow-2xl p-5 flex flex-col h-full overflow-y-auto"
          >
            <div className="flex items-center justify-between pb-3 border-b border-[#E8EFF6]">
              <div>
                <h2 className="text-[16px] font-semibold text-[#111827]">Settings</h2>
                <p className="text-[12.5px] text-[#475569]">Account, connections &amp; display preferences</p>
              </div>
              <button
                type="button"
                aria-label="Close settings"
                onClick={onClose}
                className="w-10 h-10 rounded-lg flex items-center justify-center text-[#475569] hover:text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Account & BYOK Connections */}
            <div className="mt-4 rounded-xl border border-[#DCE5EE] bg-[#FAFBFD] p-3.5 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-[13px] font-semibold text-[#111827] truncate">
                    {statusInfo?.user?.display_name || 'Your Workspace'}
                  </div>
                  <div className="text-[11.5px] font-mono text-[#475569] truncate">
                    {statusInfo?.user?.identifier || ''}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    onClose()
                    onLogout()
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white px-2.5 py-1 text-[12px] font-medium text-[#334155] hover:bg-[#F1F5F9] cursor-pointer shrink-0"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  Sign out
                </button>
              </div>

              <button
                type="button"
                onClick={() => {
                  onClose()
                  onOpenConnections()
                }}
                className="w-full min-h-[38px] inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#111827] px-3 py-2 text-[12.5px] font-medium text-white hover:bg-[#1E293B] cursor-pointer"
              >
                <Link2 className="w-3.5 h-3.5" />
                Manage Telegram, Gemini Key &amp; Groups ({statusInfo?.monitored_groups_count ?? 0})
              </button>
            </div>

            <PasswordManagementPanel
              open={open}
              user={statusInfo?.user}
              onUpdated={onUpdated}
            />

            {/* Display Preferences */}
            <div className="mt-3 space-y-2.5">
              <label className="flex items-center justify-between rounded-xl border border-[#DCE5EE] bg-[#FAFBFD] px-3.5 py-3 cursor-pointer">
                <span className="flex items-center gap-2.5">
                  <Clock className="w-4 h-4 text-[#475569]" />
                  <span>
                    <span className="block text-[13.5px] font-medium text-[#111827]">
                      Show analog clock
                    </span>
                    <span className="block text-[12px] text-[#475569]">
                      Show live analog clock face in Planner sidebar
                    </span>
                  </span>
                </span>
                <input
                  type="checkbox"
                  checked={showAnalogClock}
                  onChange={(e) => onToggleAnalogClock(e.target.checked)}
                  className="w-4 h-4"
                />
              </label>
            </div>

            {/* Keyboard shortcuts cheat sheet */}
            <div className="mt-4 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0] p-3.5 text-[12.5px] text-[#334155] space-y-1.5">
              <div className="font-semibold text-[#111827]">Keyboard shortcuts</div>
              <div className="flex justify-between">
                <span>Quick search &amp; commands</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">⌘K</kbd>
              </div>
              <div className="flex justify-between">
                <span>Focus filter search</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">/</kbd>
              </div>
              <div className="flex justify-between">
                <span>Move between rows</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">j / k</kbd>
              </div>
              <div className="flex justify-between">
                <span>Expand / collapse row</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">Enter</kbd>
              </div>
              <div className="flex justify-between">
                <span>Complete / Got it</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">x</kbd>
              </div>
              <div className="flex justify-between">
                <span>Edit focused row</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">e</kbd>
              </div>
            </div>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  )
}
