export const DEFENSE_EVIDENCE_ID = 'defense-defense-2026' as const

export interface ExperimentIdentity {
  evidence_id: typeof DEFENSE_EVIDENCE_ID
  workflow: 'base_grid'
  specification_name: 'b1_a2_w0'
  specification_sha256: string
  selected_policies: readonly ['greedy', 'greedy_fifo']
  seed_count: number
  completed_record_count: number
  completion_status: 'complete'
}

export interface Provenance {
  repository_revision: string
  manifest_sha256: string
  records_sha256: string
  experiment_time_validator_sha256: string
  worktree_qualification: 'modified_worktree'
  worktree_qualification_note: string
  synthetic_designation: 'synthetic'
}

export interface RedServedComparison {
  metric_id: 'red_served'
  state: 'insufficient_pairs'
  valid_pair_count: number
  expected_pair_count: number
  minimum_valid_pair_count: number
  estimate: null
  confidence_interval: null
  explanation: string
}

export interface BootstrapMethod {
  method: 'percentile bootstrap of the mean paired difference'
  confidence_level: number
  resample_count: number
  deterministic_seed: number
}

export interface TotalWaitComparison {
  metric_id: 'total_wait'
  state: 'exploratory'
  valid_pair_count: number
  expected_pair_count: number
  minimum_valid_pair_count: number
  policy_order: readonly ['greedy', 'greedy_fifo']
  sign_convention: 'greedy - greedy_fifo'
  mean_difference: string
  interval_lower: string
  interval_upper: string
  positive_difference_share: string
  negative_difference_share: string
  method: BootstrapMethod
  warning: string
}

export interface ExperimentScope {
  synthetic: boolean
  specification_count: number
  scenario_type: 'simultaneous_arrival_stress'
  clinical_validation: false
  real_world_effectiveness: false
  policy_superiority_conclusion: false
  limitations: string[]
}

export interface EvidenceResponse {
  status: 'complete'
  experiment: ExperimentIdentity
  provenance: Provenance
  red_served: RedServedComparison
  total_wait: TotalWaitComparison
  scope: ExperimentScope
}

export interface EvidenceUnavailableResponse {
  evidence_id: typeof DEFENSE_EVIDENCE_ID
  status: 'unavailable'
  code: 'evidence_unavailable'
  message: 'The completed evidence is unavailable.'
}

export type EvidenceFailureKind =
  | 'not-found'
  | 'unavailable'
  | 'network'
  | 'timeout'
  | 'malformed-response'
  | 'http'
  | 'aborted'

export class EvidenceApiError extends Error {
  readonly kind: EvidenceFailureKind
  readonly statusCode: number | undefined

  constructor(kind: EvidenceFailureKind, statusCode?: number) {
    super(messageForKind(kind))
    this.name = 'EvidenceApiError'
    this.kind = kind
    this.statusCode = statusCode
  }
}

function messageForKind(kind: EvidenceFailureKind): string {
  switch (kind) {
    case 'not-found': return 'The requested evidence was not found.'
    case 'unavailable': return 'The completed evidence is unavailable.'
    case 'network': return 'The evidence request could not reach the API.'
    case 'timeout': return 'The evidence request timed out.'
    case 'malformed-response': return 'The API returned an invalid evidence response.'
    case 'http': return 'The API could not complete the evidence request.'
    case 'aborted': return 'The evidence request was cancelled.'
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasExactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  const actual = Object.keys(value)
  return actual.length === keys.length && keys.every((key) => key in value)
}

function isString(value: unknown): value is string {
  return typeof value === 'string'
}

function isStrictCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function isStrictFloat(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isPolicies(value: unknown): value is readonly ['greedy', 'greedy_fifo'] {
  return Array.isArray(value)
    && value.length === 2
    && value[0] === 'greedy'
    && value[1] === 'greedy_fifo'
}

function hasCoherentPairCounts(
  validPairCount: number,
  expectedPairCount: number,
  minimumValidPairCount: number,
  resultIsDefined: boolean,
): boolean {
  if (
    expectedPairCount <= 0
    || minimumValidPairCount <= 0
    || minimumValidPairCount > expectedPairCount
    || validPairCount > expectedPairCount
  ) return false

  return resultIsDefined
    ? validPairCount >= minimumValidPairCount
    : validPairCount < minimumValidPairCount
}

function hasCompleteRecordCount(experiment: ExperimentIdentity): boolean {
  const expectedRecords = experiment.seed_count * experiment.selected_policies.length
  return Number.isSafeInteger(expectedRecords)
    && experiment.completed_record_count === expectedRecords
}

function isExperimentIdentity(value: unknown): value is ExperimentIdentity {
  if (!isRecord(value) || !hasExactKeys(value, [
    'evidence_id', 'workflow', 'specification_name', 'specification_sha256',
    'selected_policies', 'seed_count', 'completed_record_count', 'completion_status',
  ])) return false

  return value.evidence_id === DEFENSE_EVIDENCE_ID
    && value.workflow === 'base_grid'
    && value.specification_name === 'b1_a2_w0'
    && isString(value.specification_sha256)
    && isPolicies(value.selected_policies)
    && isStrictCount(value.seed_count)
    && isStrictCount(value.completed_record_count)
    && value.completion_status === 'complete'
}

function isProvenance(value: unknown): value is Provenance {
  if (!isRecord(value) || !hasExactKeys(value, [
    'repository_revision', 'manifest_sha256', 'records_sha256',
    'experiment_time_validator_sha256', 'worktree_qualification',
    'worktree_qualification_note', 'synthetic_designation',
  ])) return false

  return isString(value.repository_revision)
    && isString(value.manifest_sha256)
    && isString(value.records_sha256)
    && isString(value.experiment_time_validator_sha256)
    && value.worktree_qualification === 'modified_worktree'
    && isString(value.worktree_qualification_note)
    && value.synthetic_designation === 'synthetic'
}

function isRedServed(value: unknown): value is RedServedComparison {
  if (!isRecord(value) || !hasExactKeys(value, [
    'metric_id', 'state', 'valid_pair_count', 'expected_pair_count',
    'minimum_valid_pair_count', 'estimate', 'confidence_interval', 'explanation',
  ])) return false

  return value.metric_id === 'red_served'
    && value.state === 'insufficient_pairs'
    && isStrictCount(value.valid_pair_count)
    && isStrictCount(value.expected_pair_count)
    && isStrictCount(value.minimum_valid_pair_count)
    && hasCoherentPairCounts(
      value.valid_pair_count,
      value.expected_pair_count,
      value.minimum_valid_pair_count,
      false,
    )
    && value.estimate === null
    && value.confidence_interval === null
    && isString(value.explanation)
}

function isBootstrapMethod(value: unknown): value is BootstrapMethod {
  if (!isRecord(value) || !hasExactKeys(value, [
    'method', 'confidence_level', 'resample_count', 'deterministic_seed',
  ])) return false

  return value.method === 'percentile bootstrap of the mean paired difference'
    && isStrictFloat(value.confidence_level)
    && isStrictCount(value.resample_count)
    && isStrictCount(value.deterministic_seed)
}

function isTotalWait(value: unknown): value is TotalWaitComparison {
  if (!isRecord(value) || !hasExactKeys(value, [
    'metric_id', 'state', 'valid_pair_count', 'expected_pair_count',
    'minimum_valid_pair_count', 'policy_order', 'sign_convention',
    'mean_difference', 'interval_lower', 'interval_upper',
    'positive_difference_share', 'negative_difference_share', 'method', 'warning',
  ])) return false

  return value.metric_id === 'total_wait'
    && value.state === 'exploratory'
    && isStrictCount(value.valid_pair_count)
    && isStrictCount(value.expected_pair_count)
    && isStrictCount(value.minimum_valid_pair_count)
    && hasCoherentPairCounts(
      value.valid_pair_count,
      value.expected_pair_count,
      value.minimum_valid_pair_count,
      true,
    )
    && isPolicies(value.policy_order)
    && value.sign_convention === 'greedy - greedy_fifo'
    && isString(value.mean_difference)
    && isString(value.interval_lower)
    && isString(value.interval_upper)
    && isString(value.positive_difference_share)
    && isString(value.negative_difference_share)
    && isBootstrapMethod(value.method)
    && isString(value.warning)
}

function isScope(value: unknown): value is ExperimentScope {
  if (!isRecord(value) || !hasExactKeys(value, [
    'synthetic', 'specification_count', 'scenario_type', 'clinical_validation',
    'real_world_effectiveness', 'policy_superiority_conclusion', 'limitations',
  ])) return false

  return typeof value.synthetic === 'boolean'
    && isStrictCount(value.specification_count)
    && value.scenario_type === 'simultaneous_arrival_stress'
    && value.clinical_validation === false
    && value.real_world_effectiveness === false
    && value.policy_superiority_conclusion === false
    && Array.isArray(value.limitations)
    && value.limitations.every(isString)
}

export function isEvidenceResponse(value: unknown): value is EvidenceResponse {
  return isRecord(value)
    && hasExactKeys(value, [
      'status', 'experiment', 'provenance', 'red_served', 'total_wait', 'scope',
    ])
    && value.status === 'complete'
    && isExperimentIdentity(value.experiment)
    && isProvenance(value.provenance)
    && isRedServed(value.red_served)
    && isTotalWait(value.total_wait)
    && isScope(value.scope)
    && value.scope.synthetic === true
    && value.scope.specification_count === 1
    && hasCompleteRecordCount(value.experiment)
    && value.red_served.expected_pair_count === value.experiment.seed_count
    && value.total_wait.expected_pair_count === value.experiment.seed_count
    && value.red_served.expected_pair_count === value.total_wait.expected_pair_count
    && value.red_served.minimum_valid_pair_count
      === value.total_wait.minimum_valid_pair_count
}

function isUnavailableResponse(value: unknown): value is EvidenceUnavailableResponse {
  return isRecord(value)
    && hasExactKeys(value, ['evidence_id', 'status', 'code', 'message'])
    && value.evidence_id === DEFENSE_EVIDENCE_ID
    && value.status === 'unavailable'
    && value.code === 'evidence_unavailable'
    && value.message === 'The completed evidence is unavailable.'
}

function isUnknownArtifactEnvelope(value: unknown): boolean {
  if (!isRecord(value) || !hasExactKeys(value, ['error']) || !isRecord(value.error)) {
    return false
  }
  return hasExactKeys(value.error, ['code', 'message'])
    && value.error.code === 'unknown_artifact'
    && value.error.message === 'The requested artifact was not found.'
}

interface EvidenceFetchOptions {
  evidenceId?: string
  basePath?: string
  timeoutMs?: number
  signal?: AbortSignal
}

export async function fetchEvidence({
  evidenceId = DEFENSE_EVIDENCE_ID,
  basePath = '/api',
  timeoutMs = 8000,
  signal,
}: EvidenceFetchOptions = {}): Promise<EvidenceResponse> {
  const controller = new AbortController()
  let timedOut = false
  const abortFromCaller = () => controller.abort()
  signal?.addEventListener('abort', abortFromCaller, { once: true })
  if (signal?.aborted) controller.abort()
  const timeout = globalThis.setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)

  const endpoint = `${basePath.replace(/\/$/, '')}/evidence/${encodeURIComponent(evidenceId)}`

  try {
    let response: Response
    try {
      response = await fetch(endpoint, {
        signal: controller.signal,
        headers: { Accept: 'application/json' },
      })
    } catch {
      if (timedOut) throw new EvidenceApiError('timeout')
      if (signal?.aborted) throw new EvidenceApiError('aborted')
      throw new EvidenceApiError('network')
    }

    if (response.status === 404) {
      let body: unknown
      try {
        body = await response.json() as unknown
      } catch {
        if (timedOut) throw new EvidenceApiError('timeout')
        if (signal?.aborted) throw new EvidenceApiError('aborted')
        throw new EvidenceApiError('malformed-response', 404)
      }
      if (isUnknownArtifactEnvelope(body)) throw new EvidenceApiError('not-found', 404)
      throw new EvidenceApiError('http', 404)
    }

    if (response.status === 503) {
      let body: unknown
      try {
        body = await response.json() as unknown
      } catch {
        if (timedOut) throw new EvidenceApiError('timeout')
        if (signal?.aborted) throw new EvidenceApiError('aborted')
        throw new EvidenceApiError('malformed-response', 503)
      }
      if (isUnavailableResponse(body)) throw new EvidenceApiError('unavailable', 503)
      throw new EvidenceApiError('http', 503)
    }

    if (!response.ok) throw new EvidenceApiError('http', response.status)

    let body: unknown
    try {
      body = await response.json() as unknown
    } catch {
      if (timedOut) throw new EvidenceApiError('timeout')
      if (signal?.aborted) throw new EvidenceApiError('aborted')
      throw new EvidenceApiError('malformed-response', response.status)
    }
    if (!isEvidenceResponse(body)) {
      throw new EvidenceApiError('malformed-response', response.status)
    }
    return body
  } finally {
    globalThis.clearTimeout(timeout)
    signal?.removeEventListener('abort', abortFromCaller)
  }
}
