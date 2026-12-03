// Legible SVG text sizing. SVG text is sized in viewBox units, so a fixed
// font-size shrinks with the rendered width (a 9-unit label in a ~553-unit
// viewBox renders at ~5.9 CSS px in a 360 px container). Instead we derive the
// label size from the viewBox width so labels render at >= MIN_LABEL_PX when
// the SVG is MIN_LABEL_WIDTH_PX wide (or wider).

/** Smallest acceptable rendered label size, in CSS px. */
export const MIN_LABEL_PX = 11
/** Narrowest container width the labels are guaranteed legible at, in CSS px. */
export const MIN_LABEL_WIDTH_PX = 360

/** Label, value and halo sizes in CSS px (UI-SPEC Typography). */
export const LABEL_PX = 11
export const VALUE_PX = 13
export const HALO_PX = 3
/** Default rendered width assumed before a ResizeObserver reports one. */
export const DEFAULT_RENDER_WIDTH_PX = 480
/** Content width at a 360px viewport; fixed-width surfaces size default labels for it. */
export const REFERENCE_RENDER_WIDTH_PX = 312

/** Label font size in viewBox units for a viewBox of the given width. */
export function labelFontSize(viewBoxWidth: number): number {
  return Math.round(((MIN_LABEL_PX * viewBoxWidth) / MIN_LABEL_WIDTH_PX) * 100) / 100
}

/** Rendered CSS px size of a font given in viewBox units, at a container width. */
export function renderedPx(fontSizeUnits: number, viewBoxWidth: number, containerPx: number): number {
  return (fontSizeUnits * containerPx) / viewBoxWidth
}

/** Viewbox units for a CSS px size at a rendered width (falls back to the default width). */
export function unitsForPx(px: number, viewBoxWidth: number, renderedWidthPx: number): number {
  const w = renderedWidthPx > 0 ? renderedWidthPx : DEFAULT_RENDER_WIDTH_PX
  return (px * viewBoxWidth) / w
}

/** Estimated text width in viewBox units (0.62 em per character), for label-fit checks. */
export function estimateTextWidthUnits(text: string, fontPx: number, pxPerUnit: number): number {
  return (text.length * 0.62 * fontPx) / pxPerUnit
}
