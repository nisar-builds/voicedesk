import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { LevelMeter } from './LevelMeter'

const lit = () => screen.getAllByTestId('level-bar').filter((b) => b.dataset.on)

describe('LevelMeter', () => {
  it('is a meter a screen reader can read', () => {
    render(<LevelMeter level={0.5} active />)
    const meter = screen.getByRole('meter')
    expect(meter).toHaveAttribute('aria-valuenow', '50')
  })

  it('lights more bars as it gets louder', () => {
    const { rerender } = render(<LevelMeter level={0.25} active />)
    const quiet = lit().length
    rerender(<LevelMeter level={0.9} active />)
    expect(lit().length).toBeGreaterThan(quiet)
  })

  it('is dark when nothing is being recorded', () => {
    // Otherwise the page looks like it is listening when it is not, which is
    // the one thing a microphone indicator must never do.
    render(<LevelMeter level={0.9} active={false} />)
    expect(lit()).toHaveLength(0)
  })
})
