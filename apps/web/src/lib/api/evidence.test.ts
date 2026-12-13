import { afterEach, describe, expect, it, vi } from 'vitest'
import { evidenceFixture } from '../../test/fixtures/evidence'
import {
  EvidenceApiError,
  fetchEvidence,
  isEvidenceResponse,
  type ExperimentScope,
} from './evidence'

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: vi.fn().mockResolvedValue(body),
  } as unknown as Response
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('Evidence API client', () => {
  it('fetches and validates the complete backend DTO', async () => {
    const response = jsonResponse(evidenceFixture)
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(response)
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchEvidence()).resolves.toEqual(evidenceFixture)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/evidence/defense-defense-2026',
      expect.objectContaining({ headers: { Accept: 'application/json' } }),
    )
    expect(isEvidenceResponse(evidenceFixture)).toBe(true)
  })

  it('rejects a malformed or extended success DTO at the boundary', async () => {
    const malformed = { ...evidenceFixture, extra: 'unexpected' }
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(malformed)))

    await expect(fetchEvidence()).rejects.toMatchObject({
      name: 'EvidenceApiError',
      kind: 'malformed-response',
      statusCode: 200,
    })
  })

  it('accepts coherent pair-count boundaries from the backend contract', () => {
    const boundary = {
      ...evidenceFixture,
      red_served: { ...evidenceFixture.red_served, valid_pair_count: 99 },
      total_wait: { ...evidenceFixture.total_wait, valid_pair_count: 100 },
    }

    expect(isEvidenceResponse(boundary)).toBe(true)
  })

  it.each([
    ['valid pairs exceed expected', { valid_pair_count: 101 }],
    ['minimum exceeds expected', { minimum_valid_pair_count: 101 }],
    ['insufficient state meets the minimum', { valid_pair_count: 100 }],
  ])('rejects incoherent RED pair counts: %s', (_description, counts) => {
    const payload = {
      ...evidenceFixture,
      red_served: { ...evidenceFixture.red_served, ...counts },
    }

    expect(isEvidenceResponse(payload)).toBe(false)
  })

  it('rejects a defined total-wait result below its minimum pair count', () => {
    const payload = {
      ...evidenceFixture,
      total_wait: { ...evidenceFixture.total_wait, valid_pair_count: 99 },
    }

    expect(isEvidenceResponse(payload)).toBe(false)
  })

  it('rejects total-wait counts above expected or with an impossible minimum', () => {
    const tooManyPairs = {
      ...evidenceFixture,
      total_wait: { ...evidenceFixture.total_wait, valid_pair_count: 101 },
    }
    const impossibleMinimum = {
      ...evidenceFixture,
      total_wait: { ...evidenceFixture.total_wait, minimum_valid_pair_count: 101 },
    }

    expect(isEvidenceResponse(tooManyPairs)).toBe(false)
    expect(isEvidenceResponse(impossibleMinimum)).toBe(false)
  })

  it('rejects mismatched pair totals and incomplete record counts', () => {
    const mismatchedPairs = {
      ...evidenceFixture,
      total_wait: {
        ...evidenceFixture.total_wait,
        valid_pair_count: 100,
        expected_pair_count: 101,
        minimum_valid_pair_count: 100,
      },
    }
    const incompleteRecords = {
      ...evidenceFixture,
      experiment: { ...evidenceFixture.experiment, completed_record_count: 199 },
    }
    const mismatchedSpecificationCount = {
      ...evidenceFixture,
      scope: { ...evidenceFixture.scope, specification_count: 2 },
    }

    expect(isEvidenceResponse(mismatchedPairs)).toBe(false)
    expect(isEvidenceResponse(incompleteRecords)).toBe(false)
    expect(isEvidenceResponse(mismatchedSpecificationCount)).toBe(false)
  })

  it.each([-1, 96.5, Number.MAX_SAFE_INTEGER + 1, Number.NaN])(
    'rejects unsafe or invalid count values (%s)',
    (invalidCount) => {
      const payload = {
        ...evidenceFixture,
        red_served: { ...evidenceFixture.red_served, valid_pair_count: invalidCount },
      }

      expect(isEvidenceResponse(payload)).toBe(false)
    },
  )

  it('matches the backend boolean type and keeps this endpoint synthetic', () => {
    const validBooleanModel: ExperimentScope = {
      ...evidenceFixture.scope,
      synthetic: false,
    }
    const malformedBoolean = {
      ...evidenceFixture,
      scope: { ...evidenceFixture.scope, synthetic: 'true' as unknown as boolean },
    }

    expect(validBooleanModel.synthetic).toBe(false)
    expect(isEvidenceResponse({ ...evidenceFixture, scope: validBooleanModel })).toBe(false)
    expect(isEvidenceResponse(malformedBoolean)).toBe(false)
  })

  it('distinguishes the backend unknown-artifact 404 envelope', async () => {
    const response = jsonResponse({
      error: { code: 'unknown_artifact', message: 'The requested artifact was not found.' },
    }, 404)
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(response))

    await expect(fetchEvidence({ evidenceId: 'not-the-fixed-id' })).rejects.toMatchObject({
      name: 'EvidenceApiError',
      kind: 'not-found',
      statusCode: 404,
    })
  })

  it('distinguishes the fixed evidence-unavailable 503 response', async () => {
    const response = jsonResponse({
      evidence_id: 'defense-defense-2026',
      status: 'unavailable',
      code: 'evidence_unavailable',
      message: 'The completed evidence is unavailable.',
    }, 503)
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(response))

    await expect(fetchEvidence()).rejects.toMatchObject({
      name: 'EvidenceApiError',
      kind: 'unavailable',
      statusCode: 503,
    })
  })

  it('does not expose malformed server details for unrecognized HTTP errors', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({
      detail: 'internal path must not be surfaced',
    }, 500)))

    let caught: unknown
    try {
      await fetchEvidence()
    } catch (error: unknown) {
      caught = error
    }
    expect(caught).toBeInstanceOf(EvidenceApiError)
    expect(caught).toMatchObject({ kind: 'http', statusCode: 500 })
    expect((caught as Error).message).not.toContain('internal path')
  })

  it('distinguishes network errors from API responses', async () => {
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockRejectedValue(new TypeError('private detail')))

    await expect(fetchEvidence()).rejects.toMatchObject({
      name: 'EvidenceApiError',
      kind: 'network',
    })
  })

  it('classifies a request deadline as a timeout', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn<typeof fetch>().mockImplementation((_input, init) => new Promise(
      (_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'))
        }, { once: true })
      },
    ))
    vi.stubGlobal('fetch', fetchMock)

    const pendingAssertion = expect(fetchEvidence({ timeoutMs: 1200 })).rejects.toMatchObject({
      name: 'EvidenceApiError',
      kind: 'timeout',
    })
    await vi.advanceTimersByTimeAsync(1200)
    await pendingAssertion
  })
})
