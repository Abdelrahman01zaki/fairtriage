const arabicTranslationKeys: Readonly<Record<string, string>> = {
  'The manifest validator had uncommitted worktree changes at experiment time; this is not a clean-checkout run.': 'worktreeNoteModifiedArabic',
  'percentile bootstrap of the mean paired difference': 'bootstrapMethodArabic',
  'The RED category was absent in four generated scenarios, making RED served fraction undefined for those pairs. No estimate or confidence interval is available.': 'redExplanationArabic',
  'Exploratory, not confirmatory, evidence from one synthetic specification; the rounded interval does not establish exact equality or policy superiority.': 'totalWaitWarningArabic',
  'One synthetic specification only.': 'limitationOneSpecificationArabic',
  'Simultaneous-arrival stress scenario.': 'limitationSimultaneousArrivalArabic',
  'No clinical validation.': 'limitationNoClinicalValidationArabic',
  'No real-world effectiveness claim.': 'limitationNoRealWorldClaimArabic',
  'No policy-superiority conclusion.': 'limitationNoSuperiorityArabic',
}

export function localizeEvidenceText(
  value: string,
  language: string,
  translate: (key: string) => string,
): string {
  if (language !== 'ar') return value
  const key = arabicTranslationKeys[value]
  return key === undefined ? value : translate(key)
}
