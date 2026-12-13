import { afterEach, describe, expect, it, vi } from 'vitest'
import { seedRangeSummaryFixture } from '../../test/fixtures/seedRangeSummary'
import {
  fetchSeedRangeSummary,
  isSeedRangeSummary,
  SEED_RANGE_SUMMARY_URL,
  SeedRangeSummaryError,
} from './seedRangeSummary'

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: vi.fn().mockResolvedValue(body),
  } as unknown as Response
}

function copySummary(): Record<string, unknown> {
  return JSON.parse(JSON.stringify(seedRangeSummaryFixture)) as Record<string, unknown>
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('seed-range research summary contract', () => {
  it('accepts the derived summary from the verified artifact bundle', () => {
    expect(isSeedRangeSummary(seedRangeSummaryFixture)).toBe(true)
  })

  it('keeps the approved range, policies, and complete record count distinct from baseline', () => {
    const summary = seedRangeSummaryFixture
    expect(isSeedRangeSummary(summary)).toBe(true)
    if (!isSeedRangeSummary(summary)) throw new Error('verified fixture must be valid')

    expect(summary.experiment.seed_start).toBe(100)
    expect(summary.experiment.seed_end).toBe(219)
    expect(summary.experiment.seed_count).toBe(120)
    expect(summary.experiment.record_count).toBe(240)
    expect(summary.experiment.policies).toEqual(['greedy', 'greedy_fifo'])
    expect(summary.experiment.id).not.toContain('baseline')
  })

  it('retains five unavailable RED pairs instead of converting them to zero', () => {
    const summary = seedRangeSummaryFixture
    expect(isSeedRangeSummary(summary)).toBe(true)
    if (!isSeedRangeSummary(summary)) throw new Error('verified fixture must be valid')

    expect(summary.metrics.red_served.expected_pair_count).toBe(120)
    expect(summary.metrics.red_served.valid_pair_count).toBe(115)
    expect(summary.metrics.red_served.missing_pair_both).toBe(5)
    expect(summary.metrics.red_served.missing_pair_first_only).toBe(0)
    expect(summary.metrics.red_served.missing_pair_second_only).toBe(0)
  })

  it('rejects altered seed range, policy identity, or record count', () => {
    const wrongSeed = copySummary()
    ;(wrongSeed.experiment as Record<string, unknown>).seed_end = 118
    expect(isSeedRangeSummary(wrongSeed)).toBe(false)

    const wrongPolicy = copySummary()
    ;(wrongPolicy.experiment as Record<string, unknown>).policies = ['greedy', 'other']
    expect(isSeedRangeSummary(wrongPolicy)).toBe(false)

    const wrongRecords = copySummary()
    ;(wrongRecords.experiment as Record<string, unknown>).record_count = 239
    expect(isSeedRangeSummary(wrongRecords)).toBe(false)
  })

  it('rejects missing-as-zero and non-finite summary substitutions', () => {
    const redZeroed = copySummary()
    const redMetrics = (redZeroed.metrics as Record<string, unknown>)
      .red_served as Record<string, unknown>
    redMetrics.missing_pair_both = 0
    redMetrics.valid_pair_count = 120
    expect(isSeedRangeSummary(redZeroed)).toBe(false)

    const nonFinite = copySummary()
    const total = (nonFinite.metrics as Record<string, unknown>)
      .total_wait as Record<string, unknown>
    total.mean_paired_difference = Number.NaN
    expect(isSeedRangeSummary(nonFinite)).toBe(false)
  })
})

describe('seed-range summary fetch', () => {
  it('loads the read-only summary asset and validates it', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(seedRangeSummaryFixture))
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchSeedRangeSummary()).resolves.toEqual(seedRangeSummaryFixture)
    expect(fetchMock).toHaveBeenCalledWith(
      SEED_RANGE_SUMMARY_URL,
      expect.objectContaining({ headers: { Accept: 'application/json' } }),
    )
  })

  it('classifies unavailable and malformed summary responses safely', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({}, 404)))
    await expect(fetchSeedRangeSummary()).rejects.toMatchObject({ kind: 'http' })

    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({})))
    await expect(fetchSeedRangeSummary()).rejects.toMatchObject({
      name: 'SeedRangeSummaryError',
      kind: 'malformed-response',
    })
  })

  it('classifies network failures without exposing low-level details', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockRejectedValue(new TypeError('private detail')))
    let caught: unknown
    try {
      await fetchSeedRangeSummary()
    } catch (error: unknown) {
      caught = error
    }
    expect(caught).toBeInstanceOf(SeedRangeSummaryError)
    expect(caught).toMatchObject({ kind: 'network' })
    expect((caught as Error).message).not.toContain('private detail')
  })
})
