import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { SupportNotice } from './SupportNotice'

describe('SupportNotice', () => {
  it('says nothing when the browser can do this', () => {
    const { container } = render(<SupportNotice supported />)
    expect(container).toBeEmptyDOMElement()
  })

  it('names the browsers that work, not just "unsupported"', () => {
    render(<SupportNotice supported={false} />)
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent(/chrome/i)
    expect(alert).toHaveTextContent(/safari/i)
    expect(alert).toHaveTextContent(/firefox/i)
    // And it must say the page is still usable.
    expect(alert).toHaveTextContent(/type instead/i)
  })
})
