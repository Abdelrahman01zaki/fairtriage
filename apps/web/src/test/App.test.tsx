import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { I18nextProvider } from 'react-i18next'
import i18n from '../i18n'
import { App } from '../app/App'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

beforeEach(() => {
  document.documentElement.lang = 'en'
  document.documentElement.dir = 'ltr'
  localStorage.clear()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ status: 'ok' }),
  }))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderApp(initialPath = '/') {
  return render(
    <I18nextProvider i18n={i18n}>
      <MemoryRouter initialEntries={[initialPath]}>
        <App />
      </MemoryRouter>
    </I18nextProvider>,
  )
}

describe('FairTriage frontend', () => {
  it('renders the application shell and dashboard', async () => {
    renderApp()
    expect(await screen.findByRole('heading', { name: 'Research Dashboard' })).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Primary navigation' })).toBeInTheDocument()
  })

  it('navigates between dashboard and scenario builder', async () => {
    const user = userEvent.setup()
    renderApp()
    await user.click(screen.getByRole('link', { name: 'Scenario Builder' }))
    expect(await screen.findByRole('heading', { name: 'Scenario Builder' })).toBeInTheDocument()
  })

  it('switches document language and direction for Arabic', async () => {
    const user = userEvent.setup()
    renderApp()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Language' }), 'ar')
    expect(document.documentElement.lang).toBe('ar')
    expect(document.documentElement.dir).toBe('rtl')
  })

  it('localizes scenario validation while keeping the page RTL', async () => {
    const user = userEvent.setup()
    renderApp('/scenario-builder')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Language' }), 'ar')

    fireEvent.change(screen.getByRole('spinbutton', { name: 'الأفق بالدقائق' }), {
      target: { value: '0' },
    })
    await user.click(screen.getByRole('button', { name: 'احفظ المسودة محليًا' }))

    expect(document.documentElement.lang).toBe('ar')
    expect(document.documentElement.dir).toBe('rtl')
    expect(await screen.findByRole('alert')).toHaveTextContent('يجب أن يكون الأفق عددًا موجبًا ومنتهيًا.')
  })

  it('shows a connected health state', async () => {
    renderApp()
    expect(await screen.findByRole('status')).toHaveTextContent('Connected')
  })

  it('shows an unavailable health state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('network')))
    renderApp()
    expect(await screen.findByRole('status')).toHaveTextContent('Unavailable')
  })

  it('shows a malformed health state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ status: 'busy' }) }))
    renderApp()
    expect(await screen.findByRole('status')).toHaveTextContent('Invalid health response')
  })

  it('rejects negative, fractional, and unsafe seeds without saving', async () => {
    const user = userEvent.setup()
    renderApp('/scenario-builder')
    const seed = screen.getByRole('spinbutton', { name: 'Seed' })

    await user.clear(seed)
    fireEvent.change(seed, { target: { value: '-1' } })
    await user.click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Seed must be a non-negative safe integer')

    await user.clear(seed)
    await user.type(seed, '1.5')
    await user.click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Seed must be a non-negative safe integer')

    await user.clear(seed)
    await user.type(seed, '9007199254740992')
    await user.click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Seed must be a non-negative safe integer')
    expect(localStorage.getItem('fairtriage-scenario-draft')).toBeNull()
  })

  it('preserves unknown generation as unknown and prevents saving', async () => {
    localStorage.setItem('fairtriage-scenario-draft', JSON.stringify({
      workflow: 'base_grid', seed: 7, horizon: 1500, stayMinutes: null, generation: 'mystery-mode',
    }))
    renderApp('/scenario-builder')

    expect(await screen.findByText(/stored generation value is unknown/i)).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'Probabilistic' })).not.toBeChecked()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(screen.getByText(/Unknown-generation drafts cannot be saved/i)).toBeInTheDocument()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Reset draft' }))
    expect(screen.getByText('Draft reset.')).toBeInTheDocument()
    expect(localStorage.getItem('fairtriage-scenario-draft')).toBeNull()
  })

  it('keeps valid probabilistic drafts usable', () => {
    localStorage.setItem('fairtriage-scenario-draft', JSON.stringify({
      workflow: 'base_grid', seed: 7, horizon: 1500, stayMinutes: null, generation: 'probabilistic',
    }))
    renderApp('/scenario-builder')

    expect(screen.getByRole('radio', { name: 'Probabilistic' })).toBeChecked()
  })

  it('disables fixed generation and preserves legacy fixed drafts', async () => {
    localStorage.setItem('fairtriage-scenario-draft', JSON.stringify({
      workflow: 'base_grid', seed: 7, horizon: 1500, stayMinutes: null, generation: 'fixed',
    }))
    renderApp('/scenario-builder')

    const fixed = screen.getByRole('radio', { name: /Fixed — Fixed-generation drafts cannot be saved/i })
    expect(fixed).toBeDisabled()
    expect(fixed).toBeChecked()
    expect(await screen.findByText(/legacy fixed-generation draft/i)).toBeInTheDocument()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(screen.getByText('Fixed-generation drafts cannot be saved until quota configuration is implemented.', { selector: 'p[role="status"]' })).toBeInTheDocument()
  })

  it('handles malformed and wrong-typed stored drafts safely', () => {
    localStorage.setItem('fairtriage-scenario-draft', '{bad json')
    renderApp('/scenario-builder')
    expect(screen.getByText(/could not be read and was reset safely/i)).toBeInTheDocument()
  })

  it('rejects empty, NaN, and Infinity seed paths', async () => {
    renderApp('/scenario-builder')
    const seed = screen.getByRole('spinbutton', { name: 'Seed' })

    await userEvent.setup().clear(seed)
    expect(await screen.findByRole('alert')).toHaveTextContent('Seed must be a non-negative safe integer')

    fireEvent.change(seed, { target: { value: 'NaN' } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Seed must be a non-negative safe integer')

    fireEvent.change(seed, { target: { value: 'Infinity' } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Seed must be a non-negative safe integer')
  })

  it('handles valid JSON objects with missing or wrong-typed fields safely', () => {
    localStorage.setItem('fairtriage-scenario-draft', JSON.stringify({
      workflow: 42, seed: 'not-a-number', horizon: 'fast', stayMinutes: false, generation: 'probabilistic',
    }))
    renderApp('/scenario-builder')

    expect(screen.getByRole('spinbutton', { name: 'Seed' })).toHaveValue(0)
    expect(screen.getByText(/Saved draft contained invalid fields/i)).toBeInTheDocument()
  })

  it('stores and resets a scenario draft without execution controls', async () => {
    const user = userEvent.setup()
    renderApp('/scenario-builder')
    expect(screen.getByRole('heading', { name: 'Scenario Builder' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /submit|run|execute|dispatch/i })).not.toBeInTheDocument()

    await user.selectOptions(screen.getByRole('combobox', { name: 'Workflow' }), 'specialty_grid')
    await user.click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(await screen.findByText('Draft saved in this browser.')).toBeInTheDocument()
    expect(JSON.parse(localStorage.getItem('fairtriage-scenario-draft') ?? '{}')).toMatchObject({ workflow: 'specialty_grid' })

    await user.click(screen.getByRole('button', { name: 'Reset draft' }))
    expect(await screen.findByText('Draft reset.')).toBeInTheDocument()
  })

  it('defaults malformed stored horizon and stay values with a warning', () => {
    localStorage.setItem('fairtriage-scenario-draft', JSON.stringify({
      workflow: 'base_grid', seed: 7, horizon: 'fast', stayMinutes: 0, generation: 'probabilistic',
    }))
    renderApp('/scenario-builder')

    expect(screen.getByText(/Saved draft contained invalid fields/i)).toBeInTheDocument()
    expect(screen.getByRole('spinbutton', { name: 'Horizon (minutes)' })).toHaveValue(1500)
    expect(screen.getByRole('spinbutton', { name: 'Stay time (minutes)' })).toHaveValue(null)
  })

  it('rejects invalid horizon and stay values before saving', async () => {
    const user = userEvent.setup()
    renderApp('/scenario-builder')
    const horizon = screen.getByRole('spinbutton', { name: 'Horizon (minutes)' })
    const stay = screen.getByRole('spinbutton', { name: 'Stay time (minutes)' })

    fireEvent.change(horizon, { target: { value: '0' } })
    await user.click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Horizon must be a positive finite number.')
    expect(localStorage.getItem('fairtriage-scenario-draft')).toBeNull()

    fireEvent.change(horizon, { target: { value: '1500' } })
    fireEvent.change(stay, { target: { value: '0' } })
    await user.click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Stay time must be a positive finite number or left blank.')
    expect(localStorage.getItem('fairtriage-scenario-draft')).toBeNull()
  })

  it('reports browser-storage failures instead of throwing from draft actions', async () => {
    const user = userEvent.setup()
    renderApp('/scenario-builder')
    const setItem = vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => {
      throw new DOMException('storage denied', 'SecurityError')
    })

    await user.click(screen.getByRole('button', { name: 'Save draft locally' }))
    expect(await screen.findByText(/Could not save this draft in browser storage/i)).toBeInTheDocument()
    setItem.mockRestore()

    const removeItem = vi.spyOn(window.localStorage, 'removeItem').mockImplementation(() => {
      throw new DOMException('storage denied', 'SecurityError')
    })
    await user.click(screen.getByRole('button', { name: 'Reset draft' }))
    expect(await screen.findByText(/saved browser copy could not be removed/i)).toBeInTheDocument()
    removeItem.mockRestore()
  })
})
