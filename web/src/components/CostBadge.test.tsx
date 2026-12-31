import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { TurnCost } from '../api/types'
import { CostBadge } from './CostBadge'

const base: TurnCost = {
  input_tokens: 1200,
  output_tokens: 40,
  cache_read_tokens: 0,
  cache_write_tokens: 0,
  usd: 0.00028,
  stt_ms: 0,
  llm_ms: 740,
  tts_ms: 0,
  total_ms: 762,
}

describe('CostBadge', () => {
  it('shows a fraction of a cent as cents, not as $0.000280', () => {
    // Shown in dollars this rounds to zero on screen, which reads as free.
    render(<CostBadge cost={base} />)
    expect(screen.getByText('0.028¢')).toBeInTheDocument()
  })

  it('shows the total time and the stages that took any', () => {
    render(<CostBadge cost={base} />)
    expect(screen.getByText('762 ms')).toBeInTheDocument()
    expect(screen.getByText('model')).toBeInTheDocument()
    // Nothing was spent on speech or voice on the browser path, so neither is
    // listed — a row of zeroes suggests a measurement that did not happen.
    expect(screen.queryByText('speech')).not.toBeInTheDocument()
    expect(screen.queryByText('voice')).not.toBeInTheDocument()
  })

  it('names the server-side stages when they did run', () => {
    render(<CostBadge cost={{ ...base, stt_ms: 310, tts_ms: 120 }} />)
    expect(screen.getByText('speech')).toBeInTheDocument()
    expect(screen.getByText('voice')).toBeInTheDocument()
  })

  it('shows cache reads only when the cache was used', () => {
    const { rerender } = render(<CostBadge cost={base} />)
    expect(screen.queryByText('cached')).not.toBeInTheDocument()
    rerender(<CostBadge cost={{ ...base, cache_read_tokens: 1100 }} />)
    expect(screen.getByText('cached')).toBeInTheDocument()
    expect(screen.getByText('1100')).toBeInTheDocument()
  })
})
