import * as Dialog from '@radix-ui/react-dialog'
import { AlertCircle, ChevronLeft, ChevronRight, LoaderCircle, X } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { policyStatusLabels } from '../types'

export function Modal({ title, description, open = true, onClose, children, wide = false, fixedActions = false, dismissible = true }: {
  title: string; description: string; open?: boolean; onClose: () => void; children: ReactNode; wide?: boolean; fixedActions?: boolean; dismissible?: boolean
}) {
  return <Dialog.Root open={open} onOpenChange={value => { if (!value && dismissible) onClose() }}>
    <Dialog.Portal><Dialog.Overlay className="modal-overlay" /><Dialog.Content className={`modal ${wide ? 'modal-wide' : ''} ${fixedActions ? 'modal-fixed-actions' : ''}`} onInteractOutside={e => e.preventDefault()} onEscapeKeyDown={e => { if (!dismissible) e.preventDefault() }}>
      <div className="modal-heading"><div><Dialog.Title>{title}</Dialog.Title><Dialog.Description>{description}</Dialog.Description></div>
        {dismissible && <Dialog.Close className="icon-button" aria-label="Close dialog"><X size={20} /></Dialog.Close>}</div>
      {children}
    </Dialog.Content></Dialog.Portal>
  </Dialog.Root>
}
export function ErrorNotice({ error, retry }: { error: unknown; retry?: () => void }) {
  return <div className="error-notice" role="alert"><AlertCircle size={18} /><span>{error instanceof Error ? error.message : 'Something went wrong. Please try again.'}</span>{retry && <button type="button" className="text-button" onClick={retry}>Try again</button>}</div>
}
export function Loading({ label = 'Loading your workspace…' }: { label?: string }) {
  const [slow, setSlow] = useState(false)
  useEffect(() => { const timer = setTimeout(() => setSlow(true), 6000); return () => clearTimeout(timer) }, [])
  return <div className="loading-state" role="status"><LoaderCircle className="spin" size={24} /><p>{slow ? 'Still loading—please wait…' : label}</p>{slow && <span>This request is taking longer than usual. We’re still waiting for the server.</span>}</div>
}
export function Empty({ icon, title, description, action }: { icon: ReactNode; title: string; description: string; action?: ReactNode }) {
  return <div className="empty-state"><div className="empty-icon">{icon}</div><h3>{title}</h3><p>{description}</p>{action}</div>
}
export function Badge({ value }: { value: string }) {
  return <span className={`badge badge-${value}`}><span />{({ processed: 'Ready to review', committed: 'Saved', discarded: 'Discarded', skipped: 'Skipped', duplicate: 'Duplicate', failed: 'Failed', new: 'New', update: 'Changes', unchanged: 'Unchanged', archived: 'Archived', conflict: 'Conflict', invalid: 'Invalid', pending: 'Pending', ...policyStatusLabels } as Record<string, string>)[value] ?? value}</span>
}
export function Pagination({ offset, limit, total, onChange }: { offset: number; limit: number; total: number; onChange: (offset: number) => void }) {
  return <div className="pagination"><span>{total ? `${offset + 1}–${Math.min(offset + limit, total)} of ${total.toLocaleString('en-IN')}` : '0 results'}</span>
    <div><button className="button button-small" aria-label="Previous page" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}><ChevronLeft size={16} />Previous</button>
      <button className="button button-small" aria-label="Next page" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next<ChevronRight size={16} /></button></div></div>
}


export function UpdatingResults({ previous = false }: { previous?: boolean }) {
  return <p className="results-updating" role="status" aria-label="Updating results"><LoaderCircle size={14} className="spin" aria-hidden="true" /><strong>Updating…</strong>{previous && <span>Showing previous results until the new results are ready.</span>}</p>
}
