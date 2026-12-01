import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

export async function chooseMenuItem(user: ReturnType<typeof userEvent.setup>, menu: string, item: string) {
  await user.click(await screen.findByRole('button', { name: menu }))
  await user.click(await screen.findByRole('menuitem', { name: item }))
}
