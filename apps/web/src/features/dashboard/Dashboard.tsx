import { useLayoutEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { useEvidence } from '../evidence/EvidenceContext'
import { localizeEvidenceText } from '../evidence/localizeEvidenceText'
import {
  DefinitionList,
  EvidencePageHeader,
  EvidenceStatePanel,
  StatusBadge,
  TechnicalValue,
} from '../evidence/EvidenceComponents'

const resultsPath = '/experiments/defense-defense-2026'

export function Dashboard() {
  const { t, i18n } = useTranslation()
  const { state, hasPendingRetryFocus, consumeRetryFocus } = useEvidence()
  const pageHeadingRef = useRef<HTMLHeadingElement>(null)

  useLayoutEffect(() => {
    if (state.status !== 'complete' || !hasPendingRetryFocus()) return

    const activeElement = document.activeElement
    const focusDestinationWasRemoved = activeElement === null
      || activeElement === document.body
      || !activeElement.isConnected
      || activeElement.classList.contains('state-heading')
    consumeRetryFocus()
    if (focusDestinationWasRemoved) pageHeadingRef.current?.focus()
  }, [state.status, hasPendingRetryFocus, consumeRetryFocus])

  if (state.status !== 'complete') {
    return (
      <section className="page-content">
        <EvidencePageHeader
          eyebrow={t('researchWorkspace')}
          title={t('dashboardTitle')}
          description={t('dashboardIntro')}
          headingRef={pageHeadingRef}
        />
        <EvidenceStatePanel status={state.status} />
      </section>
    )
  }

  const { experiment, provenance, scope, red_served: red } = state.data

  return (
    <section className="page-content">
      <EvidencePageHeader
        eyebrow={t('researchWorkspace')}
        title={t('dashboardTitle')}
        description={t('dashboardIntro')}
        headingRef={pageHeadingRef}
      />

      <div className="qualification-banner" role="note">
        <span className="qualification-icon" aria-hidden="true">i</span>
        <p>{t('singleStudyQualification')}</p>
      </div>

      <div className="dashboard-overview-grid">
        <article className="surface-card experiment-card">
          <div className="card-heading-row">
            <div>
              <p className="section-kicker">{t('completedExperiment')}</p>
              <h2>{t('experimentIdentity')}</h2>
            </div>
            <StatusBadge tone="positive">{t('complete')}</StatusBadge>
          </div>

          <DefinitionList items={[
            { label: t('workflow'), value: <TechnicalValue>{experiment.workflow}</TechnicalValue> },
            { label: t('specification'), value: <TechnicalValue>{experiment.specification_name}</TechnicalValue> },
            {
              label: t('specificationHash'),
              value: <TechnicalValue className="hash-value">{experiment.specification_sha256}</TechnicalValue>,
              className: 'definition-wide',
            },
            { label: t('seedCount'), value: <TechnicalValue>{experiment.seed_count}</TechnicalValue> },
            { label: t('recordCount'), value: <TechnicalValue>{experiment.completed_record_count}</TechnicalValue> },
            {
              label: t('selectedPolicies'),
              value: <span className="policy-list">{experiment.selected_policies.map((policy) => (
                <TechnicalValue key={policy} className="policy-token">{policy}</TechnicalValue>
              ))}</span>,
              className: 'definition-wide',
            },
          ]} />

          <Link className="button-link results-link" to={resultsPath}>
            {t('viewExperimentResults')}
            <span aria-hidden="true">↗</span>
          </Link>
        </article>

        <aside className="dashboard-side-stack">
          <article className="surface-card evidence-state-card">
            <p className="section-kicker">{t('metricAvailability')}</p>
            <div className="metric-status-line">
              <StatusBadge tone="caution">{t('insufficientPairs')}</StatusBadge>
              <TechnicalValue className="pair-count">
                {red.valid_pair_count} / {red.expected_pair_count}
              </TechnicalValue>
            </div>
            <p>{localizeEvidenceText(
              red.explanation,
              i18n.resolvedLanguage ?? i18n.language,
              (key) => t(key),
            )}</p>
            <Link className="text-link" to={resultsPath}>{t('reviewMetricDetails')}</Link>
          </article>

          <article className="surface-card scope-card">
            <p className="section-kicker">{t('studyQualification')}</p>
            <h2>{scope.synthetic ? t('syntheticEvidence') : t('nonSyntheticEvidence')}</h2>
            <p>{t('syntheticScopeDescription')}</p>
            <div className="scope-tags">
              <StatusBadge><TechnicalValue>{scope.scenario_type}</TechnicalValue></StatusBadge>
              <StatusBadge>{t('singleSpecification', { count: scope.specification_count })}</StatusBadge>
            </div>
          </article>
        </aside>
      </div>

      <section className="surface-card provenance-summary" aria-labelledby="dashboard-provenance-heading">
        <div className="card-heading-row">
          <div>
            <p className="section-kicker">{t('reproducibility')}</p>
            <h2 id="dashboard-provenance-heading">{t('provenance')}</h2>
          </div>
          <StatusBadge tone="caution">
            {provenance.worktree_qualification === 'modified_worktree'
              ? t('modifiedWorktree')
              : provenance.worktree_qualification}
          </StatusBadge>
        </div>
        <p className="provenance-note">{localizeEvidenceText(
          provenance.worktree_qualification_note,
          i18n.resolvedLanguage ?? i18n.language,
          (key) => t(key),
        )}</p>
        <DefinitionList className="provenance-grid" items={[
          {
            label: t('repositoryRevision'),
            value: <TechnicalValue className="hash-value">{provenance.repository_revision}</TechnicalValue>,
          },
          { label: t('manifestSha256'), value: <TechnicalValue className="hash-value">{provenance.manifest_sha256}</TechnicalValue> },
          { label: t('recordsSha256'), value: <TechnicalValue className="hash-value">{provenance.records_sha256}</TechnicalValue> },
          { label: t('validatorSha256'), value: <TechnicalValue className="hash-value">{provenance.experiment_time_validator_sha256}</TechnicalValue> },
        ]} />
      </section>

      <p className="scope-footnote">{t('dashboardScopeFootnote')}</p>
    </section>
  )
}
