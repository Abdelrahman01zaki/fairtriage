import { useEffect, useState } from 'react'
import { Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import i18n from '../i18n'
import { Dashboard } from '../features/dashboard/Dashboard'
import { EvidenceProvider } from '../features/evidence/EvidenceContext'
import { ExperimentResults } from '../features/experiments/ExperimentResults'
import { ScenarioBuilder } from '../features/scenario-builder/ScenarioBuilder'
import { fetchHealth, MalformedHealthResponse, type HealthState } from '../lib/api/health'

export function App() {
  const { t } = useTranslation()
  const location = useLocation()
  const [language, setLanguage] = useState<'en' | 'ar'>('en')
  const [health, setHealth] = useState<HealthState>({ status: 'loading' })

  useEffect(() => {
    const direction = language === 'ar' ? 'rtl' : 'ltr'
    document.documentElement.lang = language
    document.documentElement.dir = direction
    void i18n.changeLanguage(language)
  }, [language])

  useEffect(() => {
    let active = true
    fetchHealth()
      .then(() => {
        if (active) setHealth({ status: 'connected' })
      })
      .catch((error: unknown) => {
        if (!active) return
        setHealth(error instanceof MalformedHealthResponse
          ? { status: 'malformed', message: 'Malformed health response' }
          : { status: 'unavailable', message: 'Health request failed' })
      })
    return () => { active = false }
  }, [location.key])

  const healthLabel = {
    loading: t('checking'),
    connected: t('connected'),
    unavailable: t('unavailable'),
    malformed: t('malformed'),
  }[health.status]

  return (
    <>
      <a className="skip-link" href="#main-content">{t('skip')}</a>
      <header className="site-header">
        <div className="brand-mark" aria-hidden="true">FT</div>
        <div className="brand-block">
          <span className="brand-name">{t('appName')}</span>
          <span className="brand-subtitle">{t('researchSubtitle')}</span>
        </div>
        <label className="language-control">
          <span>{t('language')}</span>
          <select
            aria-label={t('language')}
            value={language}
            onChange={(event) => setLanguage(event.target.value as 'en' | 'ar')}
          >
            <option value="en">{t('english')}</option>
            <option value="ar">{t('arabic')}</option>
          </select>
        </label>
      </header>

      <nav className="primary-nav" aria-label={t('primaryNavigation')}>
        <NavLink to="/">{t('dashboard')}</NavLink>
        <NavLink to="/experiments/defense-defense-2026">{t('experimentResults')}</NavLink>
        <NavLink to="/scenario-builder">{t('scenarioBuilder')}</NavLink>
      </nav>

      <div className="health-row">
        <span>{t('apiHealth')}</span>
        <strong className={`health-status health-${health.status}`} role="status">
          {healthLabel}
        </strong>
      </div>

      <main id="main-content" tabIndex={-1}>
        <Routes>
          <Route element={<EvidenceProvider><Outlet /></EvidenceProvider>}>
            <Route path="/" element={<Dashboard />} />
            <Route
              path="/experiments/defense-defense-2026"
              element={<ExperimentResults />}
            />
          </Route>
          <Route path="/scenario-builder" element={<ScenarioBuilder />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </>
  )
}
