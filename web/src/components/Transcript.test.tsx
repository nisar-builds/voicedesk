import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { TranscriptLine, TurnCost } from '../api/types'
import { Transcript } from './Transcript'

const cost: TurnCost = {
  input_tokens: 1200,
  output_tokens: 40,
  cache_read_tokens: 1100,
  cache_write_tokens: 0,
  usd: 0.00028,
  stt_ms: 0,
  llm_ms: 740,
  tts_ms: 0,
  total_ms: 762,
}

describe('Transcript', () => {
  it('invites the caller to start when there is nothing yet', () => {
    render(<Transcript lines={[]} showCost={false} />)
    expect(screen.getByText(/hold the button/i)).toBeInTheDocument()
  })

  it('shows both sides of the conversation', () => {
    const lines: TranscriptLine[] = [
      { id: '1', role: 'caller', text: 'Anything tomorrow evening?' },
      { id: '2', role: 'assistant', text: 'Five o’clock is free.' },
    ]
    render(<Transcript lines={lines} showCost={false} />)
    expect(screen.getByText('Anything tomorrow evening?')).toBeInTheDocument()
    expect(screen.getByText('Five o’clock is free.')).toBeInTheDocument()
    expect(screen.getByTestId('line-caller')).toBeInTheDocument()
    expect(screen.getByTestId('line-assistant')).toBeInTheDocument()
  })

  it('says plainly that nothing is booked while a confirmation is pending', () => {
    // The caller is being asked "shall I confirm?" — they must be able to see
    // that the answer has not already been assumed.
    const lines: TranscriptLine[] = [
      {
        id: '1',
        role: 'assistant',
        text: 'A consultation at five. Shall I confirm?',
        awaitingConfirmation: true,
      },
    ]
    render(<Transcript lines={lines} showCost={false} />)
    expect(screen.getByText(/nothing has been booked yet/i)).toBeInTheDocument()
  })

  it('hides cost until it is asked for', () => {
    const lines: TranscriptLine[] = [{ id: '1', role: 'assistant', text: 'Done.', cost }]
    const { rerender } = render(<Transcript lines={lines} showCost={false} />)
    expect(screen.queryByTestId('cost-badge')).not.toBeInTheDocument()
    rerender(<Transcript lines={lines} showCost />)
    expect(screen.getByTestId('cost-badge')).toBeInTheDocument()
  })

  it('marks text still being recognised', () => {
    const lines: TranscriptLine[] = [
      { id: '1', role: 'caller', text: 'anything tomo', interim: true },
    ]
    render(<Transcript lines={lines} showCost={false} />)
    expect(screen.getByText('anything tomo')).toHaveClass('italic')
  })

  it('announces replies to a screen reader', () => {
    const lines: TranscriptLine[] = [{ id: '1', role: 'assistant', text: 'Hello.' }]
    const { container } = render(<Transcript lines={lines} showCost={false} />)
    expect(container.querySelector('[aria-live="polite"]')).toBeInTheDocument()
  })
})
