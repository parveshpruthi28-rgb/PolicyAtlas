import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MoreHorizontal, FileText, Trash2 } from 'lucide-react'
import { expect, it, vi } from 'vitest'
import ActionMenu from '../components/ActionMenu'

function renderMenu() {
  const onSelect = vi.fn()
  render(<ActionMenu label="Actions" ariaLabel="Workspace actions" icon={MoreHorizontal} onSelect={onSelect} items={[
    { action: 'first', label: 'Policy deposit', icon: FileText },
    { action: 'second', label: 'Transfer FC Code', icon: FileText },
    { action: 'delete', label: 'Delete Policies', icon: Trash2, separator: true, danger: true },
  ]} />)
  return onSelect
}

it('supports keyboard navigation, selection, and closes before opening an action', async () => {
  const onSelect = renderMenu()
  const user = userEvent.setup()
  const trigger = screen.getByRole('button', { name: 'Workspace actions' })
  trigger.focus()
  await user.keyboard('{ArrowDown}')
  expect(trigger).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByRole('menuitem', { name: 'Policy deposit' })).toHaveFocus()
  await user.keyboard('{ArrowDown}{Enter}')
  expect(onSelect).toHaveBeenCalledExactlyOnceWith('second')
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
})

it('supports end navigation and Escape without invoking a deletion', async () => {
  const onSelect = renderMenu()
  const user = userEvent.setup()
  const trigger = screen.getByRole('button', { name: 'Workspace actions' })
  trigger.focus()
  await user.keyboard('{ArrowUp}')
  expect(screen.getByRole('menuitem', { name: 'Delete Policies' })).toHaveFocus()
  expect(screen.getByRole('separator')).toBeVisible()
  await user.keyboard('{Home}')
  expect(screen.getByRole('menuitem', { name: 'Policy deposit' })).toHaveFocus()
  await user.keyboard('{End}{Escape}')
  expect(trigger).toHaveFocus()
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  expect(onSelect).not.toHaveBeenCalled()
})

it('dismisses on an outside click without selecting an action', async () => {
  const onSelect = renderMenu()
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: 'Workspace actions' }))
  expect(screen.getByRole('menu')).toBeVisible()
  await user.click(document.body)
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  expect(onSelect).not.toHaveBeenCalled()
})
