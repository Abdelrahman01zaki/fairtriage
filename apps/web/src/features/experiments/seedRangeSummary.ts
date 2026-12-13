export const SEED_RANGE_SUMMARY_URL =
  '/research-results/experiment-seeds-100-219.json' as const

export interface PairedMetricSummary {
  n: number
  mean: number
  low: number
  high: number
  share_positive: number
  share_negative: number
}

export interface SeedRangeSummary {
  schema: 'fairtriage.frontend-research-summary'
  schema_version: 1
  experiment: {
    id: 'synthetic-b1-a2-w0-seeds-100-219'
    status: 'complete'
    workflow: 'base_grid'
    specification_name: 'b1_a2_w0'
    specification_sha256: string
    seed_start: 100
    seed_end: 219
    seed_count: 120
    record_count: 240
    policies: readonly ['greedy', 'greedy_fifo']
  }
  provenance: {
    artifact_inventory: readonly [
      'experiment.json',
      'generation.jsonl',
      'records.jsonl',
      'status.json',
    ]
    bundle_manifest_sha256: string
    generation_sha256: string
    manifest_file_sha256: string
    recorded_invocation_matches_observed_command: false
    records_sha256: string
    repository_revision: string
    status_sha256: string
  }
  metrics: {
    policy_order: readonly ['greedy', 'greedy_fifo']
    sign_convention: 'greedy - greedy_fifo'
    red_served: {
      state: 'available'
      expected_pair_count: 120
      valid_pair_count: 115
      missing_pair_both: 5
      missing_pair_first_only: 0
      missing_pair_second_only: 0
      invalid_pair_count: 0
      minimum_valid_pair_count: 100
      mean_paired_difference: number
      interval_lower: number
      interval_upper: number
      positive_difference_share: number
      negative_difference_share: number
      resample_count: 2000
      confidence_level: 0.95
      analysis_seed: 0
    }
    total_wait: {
      state: 'available'
      valid_pair_count: 120
      expected_pair_count: 120
      mean_total_wait_by_policy: {
        greedy: number
        greedy_fifo: number
      }
      mean_paired_difference: number
      interval_lower: number
      interval_upper: number
      positive_difference_share: number
      negative_difference_share: number
      positive_difference_count: number
      negative_difference_count: number
      exact_zero_difference_count: number
      resample_count: 2000
      confidence_level: 0.95
      analysis_seed: 0
    }
  }
  scope: {
    clinical_validation: false
    interpretation: string
    invocation_metadata_note: string | null
    missing_red_note: string
    policy_superiority_conclusion: false
    real_world_effectiveness: false
    synthetic: true
  }
}

export type SeedRangeFailureKind =
  | 'network'
  | 'timeout'
  | 'http'
  | 'malformed-response'
  | 'aborted'

export class SeedRangeSummaryError extends Error {
  constructor(readonly kind: SeedRangeFailureKind) {
    super(`Seed-range summary request failed: ${kind}`)
    this.name = 'SeedRangeSummaryError'
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasExactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  const actual = Object.keys(value)
  return actual.length === keys.length && keys.every((key) => key in value)
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isCount(value: unknown): value is number {
  return isFiniteNumber(value) && Number.isSafeInteger(value) && value >= 0
}

function isFraction(value: unknown): value is number {
  return isFiniteNumber(value) && value >= 0 && value <= 1
}

function isDigest(value: unknown): value is string {
  return typeof value === 'string' && /^[0-9a-f]{64}$/.test(value)
}

function isSummary(value: unknown, expectedCount: number): value is PairedMetricSummary {
  if (!isRecord(value) || !hasExactKeys(value, [
    'n', 'mean', 'low', 'high', 'share_positive', 'share_negative',
  ])) return false

  return value.n === expectedCount
    && isFiniteNumber(value.mean)
    && isFiniteNumber(value.low)
    && isFiniteNumber(value.high)
    && value.low <= value.high
    && isFraction(value.share_positive)
    && isFraction(value.share_negative)
}

export function isSeedRangeSummary(value: unknown): value is SeedRangeSummary {
  if (!isRecord(value) || !hasExactKeys(value, [
    'schema', 'schema_version', 'experiment', 'provenance', 'metrics', 'scope',
  ])) return false
  const experiment = value.experiment
  const provenance = value.provenance
  const metrics = value.metrics
  const scope = value.scope
  if (
    value.schema !== 'fairtriage.frontend-research-summary'
    || value.schema_version !== 1
    || !isRecord(experiment)
    || !isRecord(provenance)
    || !isRecord(metrics)
    || !isRecord(scope)
  ) return false

  if (!hasExactKeys(experiment, [
    'id', 'status', 'workflow', 'specification_name', 'specification_sha256',
    'seed_start', 'seed_end', 'seed_count', 'record_count', 'policies',
  ]) || !hasExactKeys(provenance, [
    'artifact_inventory', 'bundle_manifest_sha256', 'generation_sha256',
    'manifest_file_sha256', 'recorded_invocation_matches_observed_command',
    'records_sha256', 'repository_revision', 'status_sha256',
  ]) || !hasExactKeys(metrics, ['policy_order', 'sign_convention', 'red_served', 'total_wait'])
    || !hasExactKeys(scope, [
      'clinical_validation', 'interpretation', 'invocation_metadata_note',
      'missing_red_note', 'policy_superiority_conclusion',
      'real_world_effectiveness', 'synthetic',
    ])) return false

  if (
    experiment.id !== 'synthetic-b1-a2-w0-seeds-100-219'
    || experiment.status !== 'complete'
    || experiment.workflow !== 'base_grid'
    || experiment.specification_name !== 'b1_a2_w0'
    || experiment.specification_sha256
      !== 'f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111'
    || experiment.seed_start !== 100
    || experiment.seed_end !== 219
    || experiment.seed_count !== 120
    || experiment.record_count !== 240
    || !Array.isArray(experiment.policies)
    || experiment.policies.length !== 2
    || experiment.policies[0] !== 'greedy'
    || experiment.policies[1] !== 'greedy_fifo'
  ) return false

  if (
    !Array.isArray(provenance.artifact_inventory)
    || provenance.artifact_inventory.join('|')
      !== 'experiment.json|generation.jsonl|records.jsonl|status.json'
    || !isDigest(provenance.bundle_manifest_sha256)
    || !isDigest(provenance.generation_sha256)
    || provenance.manifest_file_sha256
      !== '5d426fd399148a946661300711676a5fe8c2c3d01f16fa12c1d199bfdca9719a'
    || provenance.recorded_invocation_matches_observed_command !== false
    || !isDigest(provenance.records_sha256)
    || typeof provenance.repository_revision !== 'string'
    || !/^[0-9a-f]{40}$/.test(provenance.repository_revision)
    || !isDigest(provenance.status_sha256)
  ) return false

  if (
    !Array.isArray(metrics.policy_order)
    || metrics.policy_order.length !== 2
    || metrics.policy_order[0] !== 'greedy'
    || metrics.policy_order[1] !== 'greedy_fifo'
    || metrics.sign_convention !== 'greedy - greedy_fifo'
  ) return false

  const red = metrics.red_served
  const total = metrics.total_wait
  if (!isRecord(red) || !isRecord(total)) return false
  if (!hasExactKeys(red, [
    'state', 'expected_pair_count', 'valid_pair_count', 'missing_pair_both',
    'missing_pair_first_only', 'missing_pair_second_only', 'invalid_pair_count',
    'minimum_valid_pair_count', 'mean_paired_difference', 'interval_lower',
    'interval_upper', 'positive_difference_share', 'negative_difference_share',
    'resample_count', 'confidence_level', 'analysis_seed',
  ]) || !hasExactKeys(total, [
    'state', 'valid_pair_count', 'expected_pair_count', 'mean_total_wait_by_policy',
    'mean_paired_difference', 'interval_lower', 'interval_upper',
    'positive_difference_share', 'negative_difference_share',
    'positive_difference_count', 'negative_difference_count',
    'exact_zero_difference_count', 'resample_count', 'confidence_level',
    'analysis_seed',
  ])) return false

  const redValid = red.valid_pair_count
  const redMissing = red.missing_pair_both
  if (
    red.state !== 'available'
    || red.expected_pair_count !== 120
    || !isCount(redValid)
    || !isCount(redMissing)
    || redValid + redMissing + Number(red.missing_pair_first_only)
      + Number(red.missing_pair_second_only) !== red.expected_pair_count
    || redValid !== 115
    || redMissing !== 5
    || red.missing_pair_first_only !== 0
    || red.missing_pair_second_only !== 0
    || red.invalid_pair_count !== 0
    || red.minimum_valid_pair_count !== 100
    || !isSummary({
      n: redValid,
      mean: red.mean_paired_difference,
      low: red.interval_lower,
      high: red.interval_upper,
      share_positive: red.positive_difference_share,
      share_negative: red.negative_difference_share,
    }, redValid)
    || red.resample_count !== 2000
    || red.confidence_level !== 0.95
    || red.analysis_seed !== 0
  ) return false

  const policyMeans = total.mean_total_wait_by_policy
  if (!isRecord(policyMeans) || !hasExactKeys(policyMeans, ['greedy', 'greedy_fifo'])) {
    return false
  }
  if (
    total.state !== 'available'
    || total.valid_pair_count !== 120
    || total.expected_pair_count !== 120
    || !isFiniteNumber(policyMeans.greedy)
    || !isFiniteNumber(policyMeans.greedy_fifo)
    || !isSummary({
      n: total.valid_pair_count,
      mean: total.mean_paired_difference,
      low: total.interval_lower,
      high: total.interval_upper,
      share_positive: total.positive_difference_share,
      share_negative: total.negative_difference_share,
    }, 120)
    || !isCount(total.positive_difference_count)
    || !isCount(total.negative_difference_count)
    || !isCount(total.exact_zero_difference_count)
    || total.positive_difference_count
      + total.negative_difference_count
      + total.exact_zero_difference_count !== 120
    || !isFraction(total.positive_difference_share)
    || !isFraction(total.negative_difference_share)
    || Math.abs(
      total.positive_difference_count / 120 - total.positive_difference_share,
    ) > 1e-12
    || Math.abs(
      total.negative_difference_count / 120 - total.negative_difference_share,
    ) > 1e-12
    || total.resample_count !== 2000
    || total.confidence_level !== 0.95
    || total.analysis_seed !== 0
  ) return false

  return scope.synthetic === true
    && scope.clinical_validation === false
    && scope.real_world_effectiveness === false
    && scope.policy_superiority_conclusion === false
    && typeof scope.interpretation === 'string'
    && typeof scope.missing_red_note === 'string'
    && (scope.invocation_metadata_note === null
      || typeof scope.invocation_metadata_note === 'string')
}

interface SeedRangeFetchOptions {
  signal?: AbortSignal
  timeoutMs?: number
}

export async function fetchSeedRangeSummary({
  signal,
  timeoutMs = 8000,
}: SeedRangeFetchOptions = {}): Promise<SeedRangeSummary> {
  const controller = new AbortController()
  let timedOut = false
  const abortFromCaller = () => controller.abort()
  signal?.addEventListener('abort', abortFromCaller, { once: true })
  if (signal?.aborted) controller.abort()
  const timeout = globalThis.setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)

  try {
    let response: Response
    try {
      response = await fetch(SEED_RANGE_SUMMARY_URL, {
        signal: controller.signal,
        headers: { Accept: 'application/json' },
      })
    } catch {
      if (timedOut) throw new SeedRangeSummaryError('timeout')
      if (signal?.aborted) throw new SeedRangeSummaryError('aborted')
      throw new SeedRangeSummaryError('network')
    }

    if (!response.ok) throw new SeedRangeSummaryError('http')
    let body: unknown
    try {
      body = await response.json() as unknown
    } catch {
      if (timedOut) throw new SeedRangeSummaryError('timeout')
      if (signal?.aborted) throw new SeedRangeSummaryError('aborted')
      throw new SeedRangeSummaryError('malformed-response')
    }
    if (!isSeedRangeSummary(body)) {
      throw new SeedRangeSummaryError('malformed-response')
    }
    return body
  } finally {
    globalThis.clearTimeout(timeout)
    signal?.removeEventListener('abort', abortFromCaller)
  }
}
