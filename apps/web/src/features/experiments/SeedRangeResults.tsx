import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DefinitionList, StatusBadge, TechnicalValue } from '../evidence/EvidenceComponents'
import {
  fetchSeedRangeSummary,
  type SeedRangeFailureKind,
  type SeedRangeSummary,
} from './seedRangeSummary'

type SummaryState =
  | { status: 'loading' }
  | { status: 'complete'; data: SeedRangeSummary }
  | { status: 'error'; kind: SeedRangeFailureKind }

const failureKeys: Record<SeedRangeFailureKind, readonly [string, string]> = {
  network: ['seedRangeUnavailableTitle', 'seedRangeNetworkError'],
  timeout: ['seedRangeUnavailableTitle', 'seedRangeTimeout'],
  http: ['seedRangeUnavailableTitle', 'seedRangeUnavailableBody'],
  'malformed-response': ['seedRangeMalformedTitle', 'seedRangeMalformedBody'],
  aborted: ['seedRangeUnavailableTitle', 'seedRangeUnavailableBody'],
}

function formatFixed(value: number, language: string): string {
  return new Intl.NumberFormat(language, {
    minimumFractionDigits: 3,
    maximumFractionDigits: 3,
  }).format(value)
}

function formatDifference(value: number, language: string): string {
  if (Math.abs(value) < 0.001) return value.toExponential(3)
  return formatFixed(value, language)
}

function formatPercent(value: number, language: string): string {
  return `${new Intl.NumberFormat(language, { maximumFractionDigits: 1 }).format(value * 100)}%`
}

export function SeedRangeResults() {
  const { t, i18n } = useTranslation()
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<SummaryState>({ status: 'loading' })
  const language = i18n.resolvedLanguage ?? i18n.language

  useEffect(() => {
    const controller = new AbortController()
    let active = true

    fetchSeedRangeSummary({ signal: controller.signal })
      .then((data) => {
        if (active) setState({ status: 'complete', data })
      })
      .catch((error: unknown) => {
        if (!active) return
        const kind = error instanceof Error
          && 'kind' in error
          && typeof error.kind === 'string'
          && error.kind in failureKeys
          ? error.kind as SeedRangeFailureKind
          : 'network'
        setState({ status: 'error', kind })
      })

    return () => {
      active = false
      controller.abort()
    }
  }, [attempt])

  if (state.status === 'loading') {
    return (
      <section className="surface-card seed-range-state" aria-labelledby="seed-range-heading">
        <p className="section-kicker">{t('supplementalRun')}</p>
        <h2 id="seed-range-heading">{t('seedRangeExperimentTitle')}</h2>
        <p role="status" aria-live="polite">{t('seedRangeLoading')}</p>
      </section>
    )
  }

  if (state.status === 'error') {
    const [titleKey, bodyKey] = failureKeys[state.kind]
    return (
      <section className="surface-card seed-range-state" aria-labelledby="seed-range-heading">
        <p className="section-kicker">{t('supplementalRun')}</p>
        <div role="alert" aria-live="assertive">
          <h2 id="seed-range-heading">{t(titleKey)}</h2>
          <p>{t(bodyKey)}</p>
        </div>
        <button
          className="button-secondary"
          type="button"
          onClick={() => {
            setState({ status: 'loading' })
            setAttempt((current) => current + 1)
          }}
        >
          {t('seedRangeRetry')}
        </button>
      </section>
    )
  }

  return <SeedRangeSummaryPanel data={state.data} language={language} />
}

function SeedRangeSummaryPanel({
  data,
  language,
}: {
  data: SeedRangeSummary
  language: string
}) {
  const { t } = useTranslation()
  const { experiment, metrics, provenance, scope } = data
  const red = metrics.red_served
  const total = metrics.total_wait

  return (
    <section className="surface-card seed-range-results" aria-labelledby="seed-range-heading">
      <div className="card-heading-row">
        <div>
          <p className="section-kicker">{t('supplementalRun')}</p>
          <h2 id="seed-range-heading">{t('seedRangeExperimentTitle')}</h2>
        </div>
        <StatusBadge tone="positive">{t('complete')}</StatusBadge>
      </div>
      <p className="metric-lede">{t('seedRangeExperimentIntro')}</p>
      <p className="notice" role="note">{t('seedRangeNotApiExecuted')}</p>

      <DefinitionList items={[
        {
          label: t('experimentId'),
          value: <TechnicalValue>{experiment.id}</TechnicalValue>,
          className: 'definition-wide',
        },
        { label: t('workflow'), value: <TechnicalValue>{experiment.workflow}</TechnicalValue> },
        {
          label: t('specification'),
          value: <TechnicalValue>{experiment.specification_name}</TechnicalValue>,
        },
        {
          label: t('seedRange'),
          value: <TechnicalValue>{`${experiment.seed_start}–${experiment.seed_end}`}</TechnicalValue>,
        },
        {
          label: t('seedCount'),
          value: <TechnicalValue>{experiment.seed_count}</TechnicalValue>,
        },
        {
          label: t('recordCount'),
          value: <TechnicalValue>{experiment.record_count}</TechnicalValue>,
        },
        {
          label: t('policyOrder'),
          value: <PolicyOrder policies={experiment.policies} />,
          className: 'definition-wide',
        },
        {
          label: t('specificationHash'),
          value: <TechnicalValue className="hash-value">{experiment.specification_sha256}</TechnicalValue>,
          className: 'definition-wide',
        },
      ]} />

      <div className="results-metric-grid seed-range-metric-grid">
        <section className="metric-panel metric-panel-warning" aria-labelledby="seed-range-red-heading">
          <div className="card-heading-row">
            <div>
              <p className="section-kicker">{t('categoryFairness')}</p>
              <h3 id="seed-range-red-heading">{t('seedRangeRedTitle')}</h3>
            </div>
            <StatusBadge tone="caution">{t('exploratory')}</StatusBadge>
          </div>
          <p className="pair-stat">
            <TechnicalValue>{red.valid_pair_count} / {red.expected_pair_count}</TechnicalValue>
            <span>{t('validPairs')}</span>
          </p>
          <DefinitionList className="metric-definition-grid" items={[
            {
              label: t('missingRedPairs'),
              value: <TechnicalValue>{red.missing_pair_both}</TechnicalValue>,
            },
            {
              label: t('minimumRequired'),
              value: <TechnicalValue>{red.minimum_valid_pair_count}</TechnicalValue>,
            },
            {
              label: t('meanPairedDifference'),
              value: <TechnicalValue>{formatFixed(red.mean_paired_difference, language)}</TechnicalValue>,
            },
            {
              label: t('confidenceInterval'),
              value: <TechnicalValue>{`${formatFixed(red.interval_lower, language)} – ${formatFixed(red.interval_upper, language)}`}</TechnicalValue>,
              className: 'definition-wide',
            },
            {
              label: t('positiveDifferenceShare'),
              value: <TechnicalValue>{formatPercent(red.positive_difference_share, language)}</TechnicalValue>,
            },
          ]} />
          <p className="metric-explanation" role="note">
            {t('seedRangeRedExplanation', {
              missing: red.missing_pair_both,
              valid: red.valid_pair_count,
              minimum: red.minimum_valid_pair_count,
            })}
          </p>
        </section>

        <section className="metric-panel" aria-labelledby="seed-range-total-heading">
          <div className="card-heading-row">
            <div>
              <p className="section-kicker">{t('pairedComparison')}</p>
              <h3 id="seed-range-total-heading">{t('seedRangeTotalWaitTitle')}</h3>
            </div>
            <StatusBadge tone="caution">{t('exploratory')}</StatusBadge>
          </div>
          <p className="metric-lede">{t('seedRangeTotalWaitExplanation')}</p>
          <DefinitionList className="metric-definition-grid" items={[
            {
              label: t('greedyMeanTotalWait'),
              value: <TechnicalValue>{formatFixed(total.mean_total_wait_by_policy.greedy, language)}</TechnicalValue>,
            },
            {
              label: t('greedyFifoMeanTotalWait'),
              value: <TechnicalValue>{formatFixed(total.mean_total_wait_by_policy.greedy_fifo, language)}</TechnicalValue>,
            },
            {
              label: t('meanPairedDifference'),
              value: <TechnicalValue>{formatDifference(total.mean_paired_difference, language)}</TechnicalValue>,
            },
            {
              label: t('confidenceInterval'),
              value: <TechnicalValue>{`${formatDifference(total.interval_lower, language)} – ${formatDifference(total.interval_upper, language)}`}</TechnicalValue>,
              className: 'definition-wide',
            },
            {
              label: t('validPairs'),
              value: <TechnicalValue>{total.valid_pair_count} / {total.expected_pair_count}</TechnicalValue>,
            },
            {
              label: t('positiveDifferenceShare'),
              value: <TechnicalValue>{formatPercent(total.positive_difference_share, language)}</TechnicalValue>,
            },
            {
              label: t('negativeDifferenceShare'),
              value: <TechnicalValue>{formatPercent(total.negative_difference_share, language)}</TechnicalValue>,
            },
            {
              label: t('exactZeroDifferences'),
              value: <TechnicalValue>{total.exact_zero_difference_count}</TechnicalValue>,
            },
            {
              label: t('bootstrapSettings'),
              value: <TechnicalValue>{`${total.resample_count} · ${formatPercent(total.confidence_level, language)} · seed ${total.analysis_seed}`}</TechnicalValue>,
              className: 'definition-wide',
            },
          ]} />
        </section>
      </div>

      <section className="provenance-panel seed-range-provenance" aria-labelledby="seed-range-provenance-heading">
        <div className="card-heading-row">
          <div>
            <p className="section-kicker">{t('reproducibility')}</p>
            <h3 id="seed-range-provenance-heading">{t('provenance')}</h3>
          </div>
          <StatusBadge tone="caution">{t('synthetic')}</StatusBadge>
        </div>
        <DefinitionList className="provenance-grid" items={[
          {
            label: t('repositoryRevision'),
            value: <TechnicalValue className="hash-value">{provenance.repository_revision}</TechnicalValue>,
          },
          {
            label: t('manifestSha256'),
            value: <TechnicalValue className="hash-value">{provenance.manifest_file_sha256}</TechnicalValue>,
          },
          {
            label: t('recordsSha256'),
            value: <TechnicalValue className="hash-value">{provenance.records_sha256}</TechnicalValue>,
          },
          {
            label: t('generationSha256'),
            value: <TechnicalValue className="hash-value">{provenance.generation_sha256}</TechnicalValue>,
          },
          {
            label: t('bundleManifestSha256'),
            value: <TechnicalValue className="hash-value">{provenance.bundle_manifest_sha256}</TechnicalValue>,
          },
          {
            label: t('statusSha256'),
            value: <TechnicalValue className="hash-value">{provenance.status_sha256}</TechnicalValue>,
          },
        ]} />
        {scope.invocation_metadata_note !== null ? (
          <p className="provenance-note" role="note">{t('seedRangeInvocationWarning')}</p>
        ) : null}
      </section>
      <p className="scope-footnote">{t('seedRangeLimitations')}</p>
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
