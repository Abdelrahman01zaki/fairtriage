import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { EvidenceApiError, fetchEvidence, type EvidenceResponse } from '../../lib/api/evidence'

export type EvidenceState =
  | { status: 'loading' }
  | { status: 'complete'; data: EvidenceResponse }
  | { status: 'not-found' }
  | { status: 'unavailable' }
  | { status: 'network-error' }
  | { status: 'timeout' }
  | { status: 'malformed-response' }
  | { status: 'http-error'; statusCode: number }

interface EvidenceContextValue {
  state: EvidenceState
  retry: () => void
  hasPendingRetryFocus: () => boolean
  consumeRetryFocus: () => void
}

const EvidenceContext = createContext<EvidenceContextValue | null>(null)

export function EvidenceProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<EvidenceState>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const retryFocusPending = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    fetchEvidence({ signal: controller.signal })
      .then((data) => {
        if (active) setState({ status: 'complete', data })
      })
      .catch((error: unknown) => {
        if (!active) return
        retryFocusPending.current = false
        if (!(error instanceof EvidenceApiError)) {
          setState({ status: 'http-error', statusCode: 0 })
          return
        }
        switch (error.kind) {
          case 'not-found': setState({ status: 'not-found' }); break
          case 'unavailable': setState({ status: 'unavailable' }); break
          case 'network': setState({ status: 'network-error' }); break
          case 'timeout': setState({ status: 'timeout' }); break
          case 'malformed-response': setState({ status: 'malformed-response' }); break
          case 'http': setState({ status: 'http-error', statusCode: error.statusCode ?? 0 }); break
          case 'aborted': break
        }
      })

    return () => {
      active = false
      controller.abort()
    }
  }, [attempt])

  const retry = useCallback(() => {
    retryFocusPending.current = true
    setState({ status: 'loading' })
    setAttempt((current) => current + 1)
  }, [])
  const hasPendingRetryFocus = useCallback(() => retryFocusPending.current, [])
  const consumeRetryFocus = useCallback(() => {
    retryFocusPending.current = false
  }, [])
  const value = useMemo<EvidenceContextValue>(() => ({
    state,
    retry,
    hasPendingRetryFocus,
    consumeRetryFocus,
  }), [state, retry, hasPendingRetryFocus, consumeRetryFocus])

  return <EvidenceContext.Provider value={value}>{children}</EvidenceContext.Provider>
}

export function useEvidence(): EvidenceContextValue {
  const context = useContext(EvidenceContext)
  if (context === null) {
    throw new Error('useEvidence must be used within EvidenceProvider')
  }
  return context
}
