import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from '../../app/App'
import i18n from '../../i18n'
import { localizeEvidenceText } from './localizeEvidenceText'
import { evidenceFixture } from '../../test/fixtures/evidence'
import { seedRangeSummaryFixture } from '../../test/fixtures/seedRangeSummary'

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: vi.fn().mockResolvedValue(body),
  } as unknown as Response
}

function renderApp(initialPath = '/') {
  return render(
    <I18nextProvider i18n={i18n}>
      <MemoryRouter initialEntries={[initialPath]}>
        <App />
      </MemoryRouter>
    </I18nextProvider>,
  )
}

function stubApi({
  evidenceStatus = 200,
  evidenceBody = evidenceFixture,
}: {
  evidenceStatus?: number
  evidenceBody?: unknown
} = {}) {
  const fetchMock = vi.fn<typeof fetch>().mockImplementation((input) => {
    const url = String(input)
    if (url.endsWith('/health')) return Promise.resolve(jsonResponse({ status: 'ok' }))
    if (url.endsWith('/api/evidence/defense-defense-2026')) {
      return Promise.resolve(jsonResponse(evidenceBody, evidenceStatus))
    }
    if (url.endsWith('/research-results/experiment-seeds-100-219.json')) {
      return Promise.resolve(jsonResponse(seedRangeSummaryFixture))
    }
    return Promise.resolve(jsonResponse({
      error: { code: 'unknown_artifact', message: 'The requested artifact was not found.' },
    }, 404))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

beforeEach(async () => {
  document.documentElement.lang = 'en'
  document.documentElement.dir = 'ltr'
  localStorage.clear()
  await i18n.changeLanguage('en')
  stubApi()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('research evidence pages', () => {
  it('preserves unknown server prose when no Arabic mapping exists', () => {
    const unknownText = 'A future API note that has no translation yet.'
    expect(localizeEvidenceText(unknownText, 'ar', (key) => key)).toBe(unknownText)
  })

  it('renders the dashboard from the validated API response', async () => {
    renderApp()

    expect(await screen.findByRole('heading', { name: 'Research Dashboard' })).toBeInTheDocument()
    expect(await screen.findByText('b1_a2_w0')).toBeInTheDocument()
    expect(screen.getByText('base_grid')).toBeInTheDocument()
    const specificationHash = screen.getByText('f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111')
    expect(specificationHash).toBeInTheDocument()
    expect(specificationHash.closest('.definition-item')).toHaveClass('definition-wide')
    expect(screen.getByRole('link', { name: 'View experiment results' })).toBeInTheDocument()
    expect(screen.getByText(/not a clean-checkout run/i)).toBeInTheDocument()
    expect(screen.getByText(/does not represent the full FairTriage research program/i)).toBeInTheDocument()
  })

  it('shares one evidence request when navigating from Dashboard to Results', async () => {
    const fetchMock = stubApi()
    const user = userEvent.setup()
    renderApp()

    await screen.findByRole('heading', { name: 'Research Dashboard' })
    await user.click(screen.getByRole('link', { name: 'View experiment results' }))
    expect(await screen.findByRole('heading', { name: 'Evidence review' })).toBeInTheDocument()

    const evidenceCalls = fetchMock.mock.calls.filter(([input]) =>
      String(input).endsWith('/api/evidence/defense-defense-2026'),
    )
    expect(evidenceCalls).toHaveLength(1)
  })

  it.each([
    {
      page: 'Dashboard',
      path: '/',
      heading: 'Research Dashboard',
      successMarker: 'Completed experiment',
    },
    {
      page: 'Results',
      path: '/experiments/defense-defense-2026',
      heading: 'Evidence review',
      successMarker: 'RED served',
    },
  ])('returns focus to the persistent $page heading after retry succeeds', async ({
    path,
    heading,
    successMarker,
  }) => {
    let evidenceRequests = 0
    const fetchMock = vi.fn<typeof fetch>().mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/health')) return Promise.resolve(jsonResponse({ status: 'ok' }))
      if (url.endsWith('/research-results/experiment-seeds-100-219.json')) {
        return Promise.resolve(jsonResponse(seedRangeSummaryFixture))
      }
      evidenceRequests += 1
      return Promise.resolve(evidenceRequests === 1
        ? jsonResponse({
          evidence_id: 'defense-defense-2026',
          status: 'unavailable',
          code: 'evidence_unavailable',
          message: 'The completed evidence is unavailable.',
        }, 503)
        : jsonResponse(evidenceFixture))
    })
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()
    renderApp(path)

    await screen.findByRole('heading', { name: 'Evidence unavailable' })
    const retry = screen.getByRole('button', { name: 'Try again' })
    retry.focus()
    expect(retry).toHaveFocus()
    await user.keyboard('{Enter}')

    expect(await screen.findByText(successMarker)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: heading, level: 1 })).toHaveFocus()
    expect(evidenceRequests).toBe(2)
  })

  it('preserves navigation focus when a retry completes after a route change', async () => {
    let evidenceRequests = 0
    let resolveRetry: ((response: Response) => void) | undefined
    const fetchMock = vi.fn<typeof fetch>().mockImplementation((input, init) => {
      const url = String(input)
      if (url.endsWith('/health')) return Promise.resolve(jsonResponse({ status: 'ok' }))
      if (url.endsWith('/research-results/experiment-seeds-100-219.json')) {
        return Promise.resolve(jsonResponse(seedRangeSummaryFixture))
      }
      evidenceRequests += 1
      if (evidenceRequests === 1) {
        return Promise.resolve(jsonResponse({
          evidence_id: 'defense-defense-2026',
          status: 'unavailable',
          code: 'evidence_unavailable',
          message: 'The completed evidence is unavailable.',
        }, 503))
      }
      return new Promise<Response>((resolve, reject) => {
        resolveRetry = resolve
        init?.signal?.addEventListener(
          'abort',
          () => reject(new DOMException('Aborted', 'AbortError')),
          { once: true },
        )
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()
    renderApp()

    await screen.findByRole('heading', { name: 'Evidence unavailable' })
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await screen.findByRole('heading', { name: 'Loading evidence' })
    const resultsLink = screen.getByRole('link', { name: 'Experiment results' })
    await user.click(resultsLink)
    expect(await screen.findByRole('heading', { name: 'Evidence review' })).toBeInTheDocument()
    expect(resultsLink).toHaveFocus()

    if (resolveRetry === undefined) throw new Error('Retry request was not started')
    resolveRetry(jsonResponse(evidenceFixture))
    expect(await screen.findByRole('heading', { name: 'RED served' })).toBeInTheDocument()
    expect(resultsLink).toHaveFocus()
    expect(evidenceRequests).toBe(2)
  })

  it('does not move focus during normal initial loading', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockImplementation((input, init) => {
      if (String(input).endsWith('/health')) return Promise.resolve(jsonResponse({ status: 'ok' }))
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener(
          'abort',
          () => reject(new DOMException('Aborted', 'AbortError')),
          { once: true },
        )
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    const { unmount } = renderApp()

    const loadingHeading = await screen.findByRole('heading', { name: 'Loading evidence' })
    expect(loadingHeading).not.toHaveFocus()
    expect(screen.getByRole('heading', { name: 'Research Dashboard', level: 1 })).not.toHaveFocus()
    unmount()
  })

  it('shows RED as unavailable without rendering a numeric zero', async () => {
    renderApp('/experiments/defense-defense-2026')

    const redPanel = await screen.findByRole('region', { name: 'RED served' })
    expect(redPanel).toHaveTextContent('96 / 100')
    expect(redPanel).toHaveTextContent('100')
    expect(within(redPanel).getAllByText('Unavailable')).toHaveLength(2)
    expect(redPanel).not.toHaveTextContent(/\b0\b/)
    expect(redPanel).toHaveTextContent('absent in four generated scenarios')
  })

  it('presents the returned total-wait strings and exploratory warning unchanged', async () => {
    renderApp('/experiments/defense-defense-2026')

    const totalPanel = await screen.findByRole('region', { name: 'Total wait' })
    expect(totalPanel).toHaveTextContent('0.000')
    expect(totalPanel).toHaveTextContent('-0.000')
    expect(totalPanel).toHaveTextContent('0.070')
    expect(totalPanel).toHaveTextContent('greedy - greedy_fifo')
    expect(totalPanel).toHaveTextContent('percentile bootstrap of the mean paired difference')
    expect(within(totalPanel).getByText('percentile bootstrap of the mean paired difference'))
      .toHaveAttribute('dir', 'ltr')
    expect(totalPanel).toHaveTextContent('Exploratory, not confirmatory')
    expect(totalPanel).toHaveTextContent('2000')
  })

  it('shows provenance and the server-provided scope limitations', async () => {
    renderApp('/experiments/defense-defense-2026')

    expect(await screen.findByText('de731b41688eb9c34ab1d82fc06a4d12ca1c80d4')).toBeInTheDocument()
    expect(screen.getByText('f406aa2b959e8747e5a6f4901c41f14ec00b92932997bfff0dab9857ef31f151')).toBeInTheDocument()
    expect(screen.getByText('311c5b8a8dc847887f6b502c82436955c4845a9c79c67953dde79756b0946a54')).toBeInTheDocument()
    expect(screen.getByText(/not a clean-checkout run/i)).toBeInTheDocument()
    expect(screen.getByText('No clinical validation.')).toBeInTheDocument()
    expect(screen.getByText('No real-world effectiveness claim.')).toBeInTheDocument()
    expect(screen.getByText('No policy-superiority conclusion.')).toBeInTheDocument()
  })

  it('switches translated evidence pages and document direction to Arabic', async () => {
    const user = userEvent.setup()
    renderApp()

    await screen.findByRole('heading', { name: 'Research Dashboard' })
    await user.selectOptions(screen.getByRole('combobox', { name: 'Language' }), 'ar')
    expect(await screen.findByRole('heading', { name: 'لوحة البحث' })).toBeInTheDocument()
    expect(document.documentElement.lang).toBe('ar')
    expect(document.documentElement.dir).toBe('rtl')
    expect(screen.getByText(/كانت لدى مدقّق البيان تغييرات غير ملتزمة/)).toBeInTheDocument()
    expect(screen.queryByText(evidenceFixture.provenance.worktree_qualification_note)).not.toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'نتائج التجربة' }))
    expect(await screen.findByRole('heading', { name: 'مراجعة الأدلة' })).toBeInTheDocument()
    expect(screen.getByText(/غابت فئة RED في أربع حالات مقترنة/)).toBeInTheDocument()
    expect(screen.getByText('Bootstrap المئيني لمتوسط الفروق المقترنة'))
      .toHaveAttribute('dir', 'rtl')
    expect(screen.queryByText(evidenceFixture.total_wait.method.method)).not.toBeInTheDocument()
    expect(screen.getByText('لا يوجد تحقق سريري.')).toBeInTheDocument()
    expect(screen.getAllByText('greedy').every((node) => node.getAttribute('dir') === 'ltr')).toBe(true)
  })

  it('keeps Retry outside the error announcement and focuses loading on retry', async () => {
    let evidenceRequests = 0
    const fetchMock = vi.fn<typeof fetch>().mockImplementation((input, init) => {
      const url = String(input)
      if (url.endsWith('/health')) return Promise.resolve(jsonResponse({ status: 'ok' }))
      if (url.endsWith('/research-results/experiment-seeds-100-219.json')) {
        return Promise.resolve(jsonResponse(seedRangeSummaryFixture))
      }
      evidenceRequests += 1
      if (evidenceRequests === 1) {
        return Promise.resolve(jsonResponse({
          evidence_id: 'defense-defense-2026',
          status: 'unavailable',
          code: 'evidence_unavailable',
          message: 'The completed evidence is unavailable.',
        }, 503))
      }
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener(
          'abort',
          () => reject(new DOMException('Aborted', 'AbortError')),
          { once: true },
        )
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()
    const { unmount } = renderApp()

    const alert = await screen.findByRole('alert')
    const retry = screen.getByRole('button', { name: 'Try again' })
    expect(alert).toHaveAttribute('aria-live', 'assertive')
    expect(within(alert).queryByRole('button')).not.toBeInTheDocument()

    await user.click(retry)
    const loadingHeading = await screen.findByRole('heading', { name: 'Loading evidence' })
    expect(loadingHeading).toHaveFocus()
    expect(evidenceRequests).toBe(2)
    unmount()
  })

  it('renders controlled unavailable and not-found states without server internals', async () => {
    stubApi({
      evidenceStatus: 503,
      evidenceBody: {
        evidence_id: 'defense-defense-2026',
        status: 'unavailable',
        code: 'evidence_unavailable',
        message: 'The completed evidence is unavailable.',
      },
    })
    const user = userEvent.setup()
    renderApp()

    expect(await screen.findByRole('heading', { name: 'Evidence unavailable' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(screen.queryByText(/C:\\|exception|stack trace/i)).not.toBeInTheDocument()

    stubApi({
      evidenceStatus: 404,
      evidenceBody: {
        error: { code: 'unknown_artifact', message: 'The requested artifact was not found.' },
      },
    })
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { name: 'Evidence not found' })).toHaveFocus()

    stubApi({ evidenceStatus: 503, evidenceBody: {
      evidence_id: 'defense-defense-2026',
      status: 'unavailable',
      code: 'evidence_unavailable',
      message: 'The completed evidence is unavailable.',
    } })
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { name: 'Evidence unavailable' })).toHaveFocus()
  })

  it('renders network failures in the shared page state', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation((input) => {
      if (String(input).endsWith('/health')) return Promise.resolve(jsonResponse({ status: 'ok' }))
      return Promise.reject(new TypeError('network detail'))
    }))
    renderApp()
    expect(await screen.findByRole('heading', { name: 'API connection failed' })).toBeInTheDocument()
    expect(screen.queryByText('network detail')).not.toBeInTheDocument()
  })
})
