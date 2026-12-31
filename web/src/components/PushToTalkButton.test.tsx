/**
 * The test for the component you are writing.
 *
 *   cd web && npm test -- PushToTalkButton
 *
 * Read a failing test before you change anything — each one is a sentence
 * about how the button should behave, and the sentence is the requirement.
 *
 * These test behaviour, not implementation: they press, release and tab, and
 * then look at what the caller would see. So you are free to structure the
 * component however you like, as long as it behaves.
 */

import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { PushToTalkButton } from './PushToTalkButton'

function setup(overrides: Partial<Parameters<typeof PushToTalkButton>[0]> = {}) {
  const onStart = vi.fn()
  const onStop = vi.fn()
  const props = { onStart, onStop, listening: false, ...overrides }
  const view = render(<PushToTalkButton {...props} />)
  return { onStart, onStop, view, props }
}

describe('PushToTalkButton', () => {
  it('renders a button the caller can find by its role', () => {
    setup()
    expect(screen.getByRole('button')).toBeInTheDocument()
  })

  it('invites the caller to hold it when idle', () => {
    setup()
    // Case-insensitive, so "Hold to speak" or "HOLD TO SPEAK" both pass.
    expect(screen.getByRole('button')).toHaveTextContent(/hold to speak/i)
  })

  it('calls onStart when pressed', async () => {
    const user = userEvent.setup()
    const { onStart } = setup()
    await user.pointer({ keys: '[MouseLeft>]', target: screen.getByRole('button') })
    expect(onStart).toHaveBeenCalledTimes(1)
  })

  it('calls onStop when released', async () => {
    const user = userEvent.setup()
    const { onStop } = setup()
    const button = screen.getByRole('button')
    await user.pointer({ keys: '[MouseLeft>]', target: button })
    expect(onStop).not.toHaveBeenCalled()
    await user.pointer({ keys: '[/MouseLeft]', target: button })
    expect(onStop).toHaveBeenCalledTimes(1)
  })

  it('says it is listening while the browser is listening', () => {
    setup({ listening: true })
    expect(screen.getByRole('button')).toHaveTextContent(/listening/i)
  })

  it('reports whether it is held, for screen readers', async () => {
    const user = userEvent.setup()
    setup()
    const button = screen.getByRole('button')
    expect(button).toHaveAttribute('aria-pressed', 'false')
    await user.pointer({ keys: '[MouseLeft>]', target: button })
    expect(button).toHaveAttribute('aria-pressed', 'true')
  })

  it('releases when the pointer slides off the button', async () => {
    const user = userEvent.setup()
    const { onStop } = setup()
    const button = screen.getByRole('button')
    await user.pointer([
      { keys: '[MouseLeft>]', target: button },
      // Moving to another element fires pointerleave on the button. Without
      // handling it, a caller who drags off is left recording for ever.
      { target: document.body },
    ])
    expect(onStop).toHaveBeenCalledTimes(1)
  })

  it('can be held with the keyboard', async () => {
    const user = userEvent.setup()
    const { onStart, onStop } = setup()
    screen.getByRole('button').focus()
    // Square brackets, not curly: `[Space]` sends the physical key, so your
    // handler sees `event.key === ' '` exactly as a real browser sends it.
    // (`{Space}` would send the literal string "Space", which no browser does.)
    await user.keyboard('[Space>]')
    expect(onStart).toHaveBeenCalledTimes(1)
    await user.keyboard('[/Space]')
    expect(onStop).toHaveBeenCalledTimes(1)
  })

  it('does not fire again when the held key auto-repeats', () => {
    const { onStart } = setup()
    const button = screen.getByRole('button')
    button.focus()
    // A key held down sends keydown over and over with no keyup in between.
    // fireEvent rather than userEvent here, because a second
    // `user.keyboard('[Space>]')` releases the key first — that is a second
    // press, not a repeat, and it should fire again.
    fireEvent.keyDown(button, { key: ' ', code: 'Space' })
    fireEvent.keyDown(button, { key: ' ', code: 'Space', repeat: true })
    expect(onStart).toHaveBeenCalledTimes(1)
  })

  it('is disabled and silent when recognition is unavailable', async () => {
    const user = userEvent.setup()
    const { onStart } = setup({ disabled: true })
    const button = screen.getByRole('button')
    expect(button).toBeDisabled()
    await user.pointer({ keys: '[MouseLeft>]', target: button })
    expect(onStart).not.toHaveBeenCalled()
  })

  it('will not start a new turn while one is still in flight', async () => {
    const user = userEvent.setup()
    const { onStart } = setup({ busy: true })
    await user.pointer({ keys: '[MouseLeft>]', target: screen.getByRole('button') })
    expect(onStart).not.toHaveBeenCalled()
  })
})
