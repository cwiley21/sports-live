// One shared dense-plot threshold (UI-SPEC: "more than 50 marks"). Plots above it drop
// per-mark focus stops and rely on the hidden table plus the visible summary.
export const DENSE_MARK_THRESHOLD = 50

export function isDense(markCount: number): boolean {
  return markCount > DENSE_MARK_THRESHOLD
}
