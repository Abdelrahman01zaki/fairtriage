export interface HealthResponse {
  status: 'ok'
}

export type HealthState =
  | { status: 'loading' }
  | { status: 'connected' }
  | { status: 'unavailable'; message: 'Health request failed' }
  | { status: 'malformed'; message: 'Malformed health response' }

export async function fetchHealth(basePath = '/api', timeoutMs = 4000): Promise<HealthResponse> {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs)

  try {
    const response = await fetch(`${basePath}/health`, {
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    })
    if (!response.ok) throw new Error('Health request failed')

    const value: unknown = await response.json()
    if (
      typeof value !== 'object' ||
      value === null ||
      !('status' in value) ||
      (value as { status?: unknown }).status !== 'ok'
    ) {
      throw new MalformedHealthResponse()
    }
    return { status: 'ok' }
  } finally {
    window.clearTimeout(timeout)
  }
}

export class MalformedHealthResponse extends Error {
  constructor() {
    super('Malformed health response')
    this.name = 'MalformedHealthResponse'
  }
}
