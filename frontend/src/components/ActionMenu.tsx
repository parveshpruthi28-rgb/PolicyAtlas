import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { ChevronDown, type LucideIcon } from 'lucide-react'

export interface ActionMenuItem {
  action: string
  label: string
  icon: LucideIcon
  danger?: boolean
  separator?: boolean
}

export default function ActionMenu({ label, ariaLabel, icon: Icon, items, onSelect }: {
  label: string; ariaLabel: string; icon: LucideIcon; items: ActionMenuItem[]; onSelect: (action: string) => void
}) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const [position, setPosition] = useState({ top: 0, left: 0 })
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const focusLast = useRef(false)
  const search = useRef({ text: '', at: 0 })
  function close(restoreFocus = false) {
    setOpen(false)
    if (restoreFocus) trigger.current?.focus()
  }
  useLayoutEffect(() => {
    if (!open) return
    function place() {
      if (!trigger.current || !menu.current) return
      const anchor = trigger.current.getBoundingClientRect()
      const box = menu.current.getBoundingClientRect()
      setPosition({
        left: Math.max(12, Math.min(anchor.right - box.width, window.innerWidth - box.width - 12)),
        top: anchor.bottom + box.height + 8 <= window.innerHeight - 12 ? anchor.bottom + 8 : Math.max(12, anchor.top - box.height - 8),
      })
    }
    place()
    const buttons = menu.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')
    if (buttons?.length) buttons[focusLast.current ? buttons.length - 1 : 0].focus()
    search.current = { text: '', at: 0 }
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true) }
  }, [open])
  useEffect(() => {
    if (!open) return
    function outside(event: PointerEvent) {
      const target = event.target as Node
      if (!trigger.current?.contains(target) && !menu.current?.contains(target)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  function navigate(event: KeyboardEvent<HTMLDivElement>) {
    const buttons = [...(menu.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])]
    const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'Escape' || event.key === 'Tab') {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation() }
      close(true)
      return
    }
    let next = current
    if (event.key === 'ArrowDown') next = (current + 1) % buttons.length
    else if (event.key === 'ArrowUp') next = (current - 1 + buttons.length) % buttons.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = buttons.length - 1
    else if (event.key.length === 1 && event.key !== ' ' && !event.altKey && !event.ctrlKey && !event.metaKey) {
      const now = Date.now()
      const prefix = now - search.current.at < 700 ? search.current.text + event.key.toLowerCase() : event.key.toLowerCase()
      search.current = { text: prefix, at: now }
      const match = buttons.findIndex((_, offset) => buttons[(current + 1 + offset) % buttons.length].textContent?.toLowerCase().startsWith(prefix))
      if (match >= 0) next = (current + 1 + match) % buttons.length
    } else return
    event.preventDefault()
    buttons[next]?.focus()
  }
  return <>
    <button ref={trigger} id={`${id}-trigger`} type="button" className="workspace-menu-trigger" aria-label={ariaLabel} aria-haspopup="menu" aria-expanded={open} aria-controls={open ? `${id}-menu` : undefined}
      onClick={() => { focusLast.current = false; setOpen(value => !value) }}
      onKeyDown={event => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); focusLast.current = event.key === 'ArrowUp'; setOpen(true) } }}>
      <Icon size={16} aria-hidden="true" /><span>{label}</span><ChevronDown size={14} className="workspace-menu-chevron" aria-hidden="true" />
    </button>
    {open && createPortal(<div ref={menu} id={`${id}-menu`} role="menu" aria-labelledby={`${id}-trigger`} className="workspace-menu" style={position} onKeyDown={navigate}>
      {items.map(({ action, label: itemLabel, icon: ItemIcon, danger, separator }) => <div key={action} role="none">
        {separator && <div role="separator" className="workspace-menu-separator" />}
        <button type="button" role="menuitem" tabIndex={-1} className={`workspace-menu-item${danger ? ' workspace-menu-danger' : ''}`} onClick={() => { close(); onSelect(action) }}>
          <ItemIcon size={16} aria-hidden="true" /><span>{itemLabel}</span>
        </button>
      </div>)}
    </div>, document.body)}
  </>
}
