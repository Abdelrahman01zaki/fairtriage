import { useState } from 'react'
import { useTranslation } from 'react-i18next'

interface ScenarioDraft {
  workflow: 'base_grid' | 'specialty_grid' | 'repositioning_grid'
  seed: number
  horizon: number
  stayMinutes: number | null
  generation: 'probabilistic' | 'fixed' | 'unknown'
}


interface StoredScenarioDraft {
  workflow?: unknown
  seed?: unknown
  horizon?: unknown
  stayMinutes?: unknown
  generation?: unknown
}

const workflows: ScenarioDraft['workflow'][] = [
  'base_grid',
  'specialty_grid',
  'repositioning_grid',
]

function isValidSeed(value: unknown): value is number {
  return typeof value === 'number'
    && Number.isFinite(value)
    && Number.isSafeInteger(value)
    && value >= 0
}

function isValidPositiveNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0
}

function readStoredDraft(): { draft: ScenarioDraft; warningKey: '' | 'malformedDraft' | 'couldNotReadDraft' | 'invalidDraftFields' | 'legacyFixed' | 'unknownGeneration' } {
  const fallback = { draft: initialDraft, warningKey: '' as const }
  try {
    const raw = window.localStorage.getItem('fairtriage-scenario-draft')
    if (!raw) return fallback
    const parsed: unknown = JSON.parse(raw)
    if (typeof parsed !== 'object' || parsed === null) {
      window.localStorage.removeItem('fairtriage-scenario-draft')
      return { draft: initialDraft, warningKey: 'malformedDraft' as const }
    }

    const stored = parsed as StoredScenarioDraft
    const storedWorkflow = workflows.includes(stored.workflow as ScenarioDraft['workflow'])
      ? stored.workflow as ScenarioDraft['workflow']
      : initialDraft.workflow
    const storedGeneration: ScenarioDraft['generation'] = stored.generation === 'probabilistic'
      ? 'probabilistic'
      : stored.generation === 'fixed'
        ? 'fixed'
        : stored.generation === undefined
          ? 'probabilistic'
          : 'unknown'
    const storedHorizon = stored.horizon
    const validHorizon = isValidPositiveNumber(storedHorizon)
    const validStayMinutes = stored.stayMinutes === null
      || stored.stayMinutes === undefined
      || isValidPositiveNumber(stored.stayMinutes)

    const draft: ScenarioDraft = {
      ...initialDraft,
      workflow: storedWorkflow,
      seed: isValidSeed(stored.seed) ? stored.seed : initialDraft.seed,
      horizon: validHorizon ? storedHorizon : initialDraft.horizon,
      stayMinutes: isValidPositiveNumber(stored.stayMinutes)
        ? stored.stayMinutes
        : null,
      generation: storedGeneration,
    }

    if (!isValidSeed(stored.seed)
      || !validHorizon
      || !validStayMinutes
      || storedGeneration === 'fixed'
      || storedGeneration === 'unknown'
      || stored.workflow !== storedWorkflow) {
      return {
        draft,
        warningKey: storedGeneration === 'fixed'
          ? 'legacyFixed' as const
          : storedGeneration === 'unknown'
            ? 'unknownGeneration' as const
            : 'invalidDraftFields' as const,
      }
    }
    return { draft, warningKey: '' as const }
  } catch {
    try {
      window.localStorage.removeItem('fairtriage-scenario-draft')
    } catch {
      // Storage may be unavailable; the in-memory draft still resets safely.
    }
    return { draft: initialDraft, warningKey: 'couldNotReadDraft' as const }
  }
}

const initialDraft: ScenarioDraft = {
  workflow: 'base_grid',
  seed: 0,
  horizon: 1500,
  stayMinutes: null,
  generation: 'probabilistic',
}

export function ScenarioBuilder() {
  const { t } = useTranslation()
  const [initial] = useState(() => readStoredDraft())
  const [draft, setDraft] = useState<ScenarioDraft>(initial.draft)
  const [status, setStatus] = useState(initial.warningKey === '' ? '' : t(initial.warningKey))

  const [seedError, setSeedError] = useState('')
  const [horizonError, setHorizonError] = useState('')
  const [stayError, setStayError] = useState('')

  const saveDraft = () => {
    if (!isValidSeed(draft.seed)) {
      setSeedError(t('seedInvalid'))
      setStatus(t('seedInvalid'))
      return
    }
    if (!isValidPositiveNumber(draft.horizon)) {
      setHorizonError(t('horizonInvalid'))
      setStatus(t('horizonInvalid'))
      return
    }
    if (draft.stayMinutes !== null && !isValidPositiveNumber(draft.stayMinutes)) {
      setStayError(t('stayInvalid'))
      setStatus(t('stayInvalid'))
      return
    }
    if (draft.generation === 'fixed') {
      setStatus(t('fixedIncomplete'))
      return
    }
    if (draft.generation === 'unknown') {
      setStatus(t('unknownGenerationSave'))
      return
    }
    setSeedError('')
    setHorizonError('')
    setStayError('')
    try {
      window.localStorage.setItem('fairtriage-scenario-draft', JSON.stringify(draft))
      setStatus(t('draftSaved'))
    } catch {
      setStatus(t('draftSaveFailed'))
    }
  }

  const resetDraft = () => {
    setDraft(initialDraft)
    setSeedError('')
    setHorizonError('')
    setStayError('')
    try {
      window.localStorage.removeItem('fairtriage-scenario-draft')
      setStatus(t('draftReset'))
    } catch {
      setStatus(t('draftResetStorageFailed'))
    }
  }

  return (
    <section aria-labelledby="scenario-heading" className="page-content">
      <p className="eyebrow">{t('draftNotice')}</p>
      <h1 id="scenario-heading">{t('scenarioTitle')}</h1>
      <p className="lede">{t('scenarioIntro')}</p>
      <p className="notice" role="note">{t('noExecution')}</p>

      <form className="draft-form" onSubmit={(event) => event.preventDefault()}>
        <label>
          <span>{t('workflow')}</span>
          <select
            value={draft.workflow}
            onChange={(event) => setDraft({ ...draft, workflow: event.target.value as ScenarioDraft['workflow'] })}
          >
            <option value="base_grid">base_grid</option>
            <option value="specialty_grid">specialty_grid</option>
            <option value="repositioning_grid">repositioning_grid</option>
          </select>
        </label>

        <label>
          <span>{t('seed')}</span>
          <input
            type="number"
            min="0"
            value={draft.seed}
            onChange={(event) => {
              const raw = event.target.value
              if (raw === '') {
                setDraft({ ...draft, seed: Number.NaN })
                setSeedError(t('seedInvalid'))
                return
              }
              const seed = Number(raw)
              setDraft({ ...draft, seed })
              setSeedError(isValidSeed(seed) ? '' : t('seedInvalid'))
            }}
            aria-invalid={seedError !== ''}
            aria-describedby={seedError !== '' ? 'seed-error' : undefined}
          />
          {seedError !== '' ? <span id="seed-error" role="alert">{seedError}</span> : null}
        </label>

        <label>
          <span>{t('horizon')}</span>
          <input
            type="number"
            min="1"
            value={Number.isFinite(draft.horizon) ? draft.horizon : ''}
            aria-invalid={horizonError !== ''}
            aria-describedby={horizonError !== '' ? 'horizon-error' : undefined}
            onChange={(event) => {
              const horizon = event.target.value === '' ? Number.NaN : Number(event.target.value)
              setDraft({ ...draft, horizon })
              setHorizonError(isValidPositiveNumber(horizon) ? '' : t('horizonInvalid'))
            }}
          />
          {horizonError !== '' ? <span id="horizon-error" role="alert">{horizonError}</span> : null}
        </label>

        <label>
          <span>{t('stay')}</span>
          <input
            type="number"
            min="1"
            value={draft.stayMinutes ?? ''}
            aria-invalid={stayError !== ''}
            aria-describedby={stayError !== '' ? 'stay-error' : undefined}
            onChange={(event) => {
              const stayMinutes = event.target.value === '' ? null : Number(event.target.value)
              setDraft({ ...draft, stayMinutes })
              setStayError(
                stayMinutes === null || isValidPositiveNumber(stayMinutes)
                  ? ''
                  : t('stayInvalid'),
              )
            }}
          />
          {stayError !== '' ? <span id="stay-error" role="alert">{stayError}</span> : null}
        </label>

        <fieldset>
          <legend>{t('generation')}</legend>
          <label className="radio-label">
            <input
              type="radio"
              name="generation"
              value="probabilistic"
              checked={draft.generation === 'probabilistic'}
              onChange={() => setDraft({ ...draft, generation: 'probabilistic' })}
            />
            {t('probabilistic')}
          </label>
          <label className="radio-label">
            <input
              type="radio"
              name="generation"
              value="fixed"
              checked={draft.generation === 'fixed'}
              disabled
              onChange={() => setDraft({ ...draft, generation: 'fixed' })}
            />
            {t('fixed')} — {t('fixedIncomplete')}
          </label>
        </fieldset>

        <div className="form-actions">
          <button type="button" onClick={saveDraft}>{t('saveDraft')}</button>
          <button type="button" className="secondary-button" onClick={resetDraft}>{t('resetDraft')}</button>
        </div>
        {status !== '' ? <p role="status">{status}</p> : null}
      </form>
    </section>
  )
}
