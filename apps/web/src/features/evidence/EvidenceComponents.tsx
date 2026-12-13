import { useLayoutEffect, useRef, type Ref } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useEvidence } from './EvidenceContext'

interface EvidenceStatePanelProps {
  status: Exclude<ReturnType<typeof useEvidence>['state']['status'], 'complete'>
}

export function EvidenceStatePanel({ status }: EvidenceStatePanelProps) {
  const { t } = useTranslation()
  const { retry } = useEvidence()
  const retryFocusPending = useRef(false)
  const headingRef = useRef<HTMLHeadingElement>(null)

  useLayoutEffect(() => {
    if (status === 'loading' && retryFocusPending.current) {
      headingRef.current?.focus()
      retryFocusPending.current = false
    }
  }, [status])

  const content = {
    loading: ['evidenceLoadingTitle', 'evidenceLoadingBody'],
    'not-found': ['evidenceNotFoundTitle', 'evidenceNotFoundBody'],
    unavailable: ['evidenceUnavailableTitle', 'evidenceUnavailableBody'],
    'network-error': ['evidenceNetworkTitle', 'evidenceNetworkBody'],
    timeout: ['evidenceTimeoutTitle', 'evidenceTimeoutBody'],
    'malformed-response': ['evidenceMalformedTitle', 'evidenceMalformedBody'],
    'http-error': ['evidenceHttpTitle', 'evidenceHttpBody'],
  } as const
  const [titleKey, bodyKey] = content[status]

  return (
    <section className="state-panel" aria-labelledby="evidence-state-heading">
      <span className={`state-mark state-mark-${status}`} aria-hidden="true" />
      <div>
        <div
          role={status === 'loading' ? 'status' : 'alert'}
          aria-live={status === 'loading' ? 'polite' : 'assertive'}
          aria-atomic="true"
        >
          <h2
            id="evidence-state-heading"
            className="state-heading"
            ref={headingRef}
            tabIndex={-1}
          >
            {t(titleKey)}
          </h2>
          <p>{t(bodyKey)}</p>
        </div>
        {status !== 'loading' ? (
          <button
            type="button"
            className="button-secondary"
            onClick={() => {
              retryFocusPending.current = true
              retry()
            }}
          >
            {t('retryEvidence')}
          </button>
        ) : null}
      </div>
    </section>
  )
}

export function StatusBadge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: 'positive' | 'caution' | 'neutral'
}) {
  return <span className={`status-badge status-badge-${tone}`}>{children}</span>
}

export function DefinitionList({
  items,
  className = '',
}: {
  items: Array<{ label: string; value: React.ReactNode; className?: string }>
  className?: string
}) {
  return (
    <dl className={`definition-grid ${className}`.trim()}>
      {items.map((item) => (
        <div
          className={`definition-item ${item.className ?? ''}`.trim()}
          key={item.label}
        >
          <dt>{item.label}</dt>
          <dd>{item.value}</dd>
        </div>
      ))}
    </dl>
  )
}

export function TechnicalValue({
  children,
  className = '',
}: {
  children: ReactNode
  className?: string
}) {
  return <bdi dir="ltr" className={`technical-value ${className}`.trim()}>{children}</bdi>
}

export function EvidencePageHeader({
  eyebrow,
  title,
  description,
  headingRef,
}: {
  eyebrow: string
  title: string
  description: string
  headingRef?: Ref<HTMLHeadingElement>
}) {
  return (
    <header className="page-heading">
      <p className="eyebrow">{eyebrow}</p>
      <h1 ref={headingRef} tabIndex={headingRef ? -1 : undefined}>{title}</h1>
      <p className="lede">{description}</p>
    </header>
  )
}
