import { useLayoutEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useEvidence } from '../evidence/EvidenceContext'
import {
  DefinitionList,
  EvidencePageHeader,
  EvidenceStatePanel,
  StatusBadge,
  TechnicalValue,
} from '../evidence/EvidenceComponents'
import { localizeEvidenceText } from '../evidence/localizeEvidenceText'
import { SeedRangeResults } from './SeedRangeResults'

export function ExperimentResults() {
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
          eyebrow={t('experimentResults')}
          title={t('resultsTitle')}
          description={t('resultsIntro')}
          headingRef={pageHeadingRef}
        />
        <EvidenceStatePanel status={state.status} />
        <SeedRangeResults />
      </section>
    )
  }

  const { experiment, provenance, red_served: red, total_wait: total, scope } = state.data
  const translateServerText = (value: string) => localizeEvidenceText(
    value,
    i18n.resolvedLanguage ?? i18n.language,
    (key) => t(key),
  )

  return (
    <section className="page-content results-page">
      <EvidencePageHeader
        eyebrow={t('experimentResults')}
        title={t('resultsTitle')}
        description={t('resultsIntro')}
        headingRef={pageHeadingRef}
      />

      <section className="surface-card overview-panel" aria-labelledby="overview-heading">
        <div className="card-heading-row">
          <div>
            <p className="section-kicker">{t('experimentOverview')}</p>
            <h2 id="overview-heading">
              <TechnicalValue>{experiment.specification_name}</TechnicalValue>
            </h2>
          </div>
          <StatusBadge tone="positive">
            {experiment.completion_status === 'complete' ? t('complete') : experiment.completion_status}
          </StatusBadge>
        </div>
        <DefinitionList items={[
          { label: t('workflow'), value: <TechnicalValue>{experiment.workflow}</TechnicalValue> },
          {
            label: t('specificationHash'),
            value: <TechnicalValue className="hash-value">{experiment.specification_sha256}</TechnicalValue>,
            className: 'definition-wide',
          },
          { label: t('policyOrder'), value: <PolicyOrder policies={experiment.selected_policies} /> },
          { label: t('seedCount'), value: <TechnicalValue>{experiment.seed_count}</TechnicalValue> },
          { label: t('recordCount'), value: <TechnicalValue>{experiment.completed_record_count}</TechnicalValue> },
          { label: t('completionState'), value: t('complete') },
        ]} />
      </section>

      <div className="results-metric-grid">
        <section className="metric-panel metric-panel-warning" aria-labelledby="red-heading">
          <div className="card-heading-row">
            <div>
              <p className="section-kicker">{t('categoryFairness')}</p>
              <h2 id="red-heading">{t('redServed')}</h2>
            </div>
            <StatusBadge tone="caution">{t('insufficientPairs')}</StatusBadge>
          </div>
          <p className="metric-lede">{t('redMetricLead')}</p>
          <p className="pair-stat">
            <TechnicalValue>{red.valid_pair_count} / {red.expected_pair_count}</TechnicalValue>
            <span>{t('validPairs')}</span>
          </p>
          <DefinitionList className="metric-definition-grid" items={[
            { label: t('minimumRequired'), value: <TechnicalValue>{red.minimum_valid_pair_count}</TechnicalValue> },
            { label: t('estimate'), value: <span className="unavailable-value">{t('notAvailable')}</span> },
            { label: t('confidenceInterval'), value: <span className="unavailable-value">{t('notAvailable')}</span> },
          ]} />
          <p className="metric-explanation" role="note">
            {translateServerText(red.explanation)}
          </p>
        </section>

        <section className="metric-panel" aria-labelledby="total-wait-heading">
          <div className="card-heading-row">
            <div>
              <p className="section-kicker">{t('pairedComparison')}</p>
              <h2 id="total-wait-heading">{t('totalWait')}</h2>
            </div>
            <StatusBadge tone="caution">{t('exploratory')}</StatusBadge>
          </div>
          <p className="metric-lede">{t('totalWaitLead')}</p>
          <DefinitionList className="metric-definition-grid" items={[
            { label: t('meanPairedDifference'), value: <TechnicalValue>{total.mean_difference}</TechnicalValue> },
            {
              label: t('confidenceInterval'),
              value: <TechnicalValue>{total.interval_lower} – {total.interval_upper}</TechnicalValue>,
              className: 'definition-wide',
            },
            { label: t('positiveDifferenceShare'), value: <TechnicalValue>{total.positive_difference_share}</TechnicalValue> },
            { label: t('negativeDifferenceShare'), value: <TechnicalValue>{total.negative_difference_share}</TechnicalValue> },
            { label: t('validPairs'), value: <TechnicalValue>{total.valid_pair_count} / {total.expected_pair_count}</TechnicalValue> },
            { label: t('minimumRequired'), value: <TechnicalValue>{total.minimum_valid_pair_count}</TechnicalValue> },
            { label: t('policyOrder'), value: <PolicyOrder policies={total.policy_order} /> },
            { label: t('signConvention'), value: <TechnicalValue>{total.sign_convention}</TechnicalValue> },
          ]} />
          <div className="method-block">
            <h3>{t('bootstrapMethodAndSettings')}</h3>
            <p className="method-name" dir={i18n.dir()}>
              {translateServerText(total.method.method)}
            </p>
            <DefinitionList className="method-settings" items={[
              { label: t('confidenceLevel'), value: <TechnicalValue>{String(total.method.confidence_level)}</TechnicalValue> },
              { label: t('resampleCount'), value: <TechnicalValue>{total.method.resample_count}</TechnicalValue> },
              { label: t('deterministicSeed'), value: <TechnicalValue>{total.method.deterministic_seed}</TechnicalValue> },
            ]} />
          </div>
          <p className="metric-explanation" role="note">
            {translateServerText(total.warning)}
          </p>
        </section>
      </div>

      <section className="surface-card provenance-panel" aria-labelledby="provenance-heading">
        <div className="card-heading-row">
          <div>
            <p className="section-kicker">{t('reproducibility')}</p>
            <h2 id="provenance-heading">{t('provenance')}</h2>
          </div>
          <StatusBadge tone="caution">
            {provenance.worktree_qualification === 'modified_worktree'
              ? t('modifiedWorktree')
              : provenance.worktree_qualification}
          </StatusBadge>
        </div>
        <p className="provenance-note">
          {translateServerText(provenance.worktree_qualification_note)}
        </p>
        <DefinitionList className="provenance-grid" items={[
          { label: t('repositoryRevision'), value: <TechnicalValue className="hash-value">{provenance.repository_revision}</TechnicalValue> },
          { label: t('manifestSha256'), value: <TechnicalValue className="hash-value">{provenance.manifest_sha256}</TechnicalValue> },
          { label: t('recordsSha256'), value: <TechnicalValue className="hash-value">{provenance.records_sha256}</TechnicalValue> },
          { label: t('validatorSha256'), value: <TechnicalValue className="hash-value">{provenance.experiment_time_validator_sha256}</TechnicalValue> },
        ]} />
      </section>

      <section className="surface-card scope-panel" aria-labelledby="scope-heading">
        <div className="card-heading-row">
          <div>
            <p className="section-kicker">{t('interpretationBoundary')}</p>
            <h2 id="scope-heading">{t('scopeAndLimitations')}</h2>
          </div>
          <StatusBadge>{scope.synthetic ? t('synthetic') : t('notSynthetic')}</StatusBadge>
        </div>
        <DefinitionList items={[
          { label: t('scenarioType'), value: <TechnicalValue>{scope.scenario_type}</TechnicalValue> },
          { label: t('specificationCount'), value: <TechnicalValue>{scope.specification_count}</TechnicalValue> },
          { label: t('clinicalValidation'), value: t('notValidated') },
          { label: t('realWorldEffectiveness'), value: t('notEstablished') },
          { label: t('policySuperiority'), value: t('notConcluded') },
        ]} />
        <h3 className="limitations-heading">{t('limitations')}</h3>
        <ul className="limitations-list">
          {scope.limitations.map((limitation) => (
            <li key={limitation}>{translateServerText(limitation)}</li>
          ))}
        </ul>
      </section>

      <SeedRangeResults />
    </section>
  )
}

function PolicyOrder({ policies }: { policies: readonly string[] }) {
  return (
    <span className="policy-list">
      {policies.map((policy, index) => (
        <span className="policy-order-item" key={policy}>
          <TechnicalValue className="policy-token">{policy}</TechnicalValue>
          {index < policies.length - 1 ? <span aria-hidden="true">→</span> : null}
        </span>
      ))}
    </span>
  )
}
