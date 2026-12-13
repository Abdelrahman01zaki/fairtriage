import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nextProvider } from 'react-i18next'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import { seedRangeSummaryFixture } from '../../test/fixtures/seedRangeSummary'
import { isSeedRangeSummary } from './seedRangeSummary'
import { SeedRangeResults } from './SeedRangeResults'

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: vi.fn().mockResolvedValue(body),
  } as unknown as Response
}

function renderResults() {
  return render(
    <I18nextProvider i18n={i18n}>
      <SeedRangeResults />
    </I18nextProvider>,
  )
}

beforeEach(async () => {
  await i18n.changeLanguage('en')
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('supplemental seed-range results presentation', () => {
  it('announces loading before the summary is available', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>(() => new Promise(() => {})))
    renderResults()

    expect(await screen.findByRole('status')).toHaveTextContent('Loading the verified presentation summary')
  })

  it('presents the actual paired results, missing RED coverage, and provenance separately', async () => {
    expect(isSeedRangeSummary(seedRangeSummaryFixture)).toBe(true)
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(seedRangeSummaryFixture)))
    renderResults()

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Synthetic 120-seed experiment' }))
        .toBeInTheDocument()
    })
    expect(screen.getByText('100–219')).toBeInTheDocument()
    expect(screen.getByText('240')).toBeInTheDocument()
    expect(screen.getByText('greedy')).toBeInTheDocument()
    expect(screen.getByText('greedy_fifo')).toBeInTheDocument()
    expect(screen.getByText('115 / 120')).toBeInTheDocument()
    expect(screen.getByText('5', { selector: 'dd bdi' })).toBeInTheDocument()
    expect(screen.getByText(/remain unavailable, not zero/i)).toBeInTheDocument()
    expect(screen.getByText(/not submitted or executed by the API/i)).toBeInTheDocument()
    expect(screen.getByText('5d426fd399148a946661300711676a5fe8c2c3d01f16fa12c1d199bfdca9719a'))
      .toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /run|execute|submit/i })).not.toBeInTheDocument()
  })

  it('shows a safe error and can retry the read-only summary request', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn<typeof fetch>()
      .mockRejectedValueOnce(new TypeError('private network detail'))
      .mockResolvedValueOnce(jsonResponse(seedRangeSummaryFixture))
    vi.stubGlobal('fetch', fetchMock)
    renderResults()

    expect(await screen.findByRole('alert')).toHaveTextContent('The read-only research summary could not be reached')
    expect(screen.queryByText('private network detail')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry summary loading' }))
    expect(await screen.findByRole('heading', { name: 'Synthetic 120-seed experiment' })).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('shows a distinct invalid-summary state', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({ status: 'complete' })))
    renderResults()

    expect(await screen.findByRole('alert')).toHaveTextContent('Research summary could not be validated')
    expect(screen.getByText(/did not match the expected verified data contract/i)).toBeInTheDocument()
  })
})
