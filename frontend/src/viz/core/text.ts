// Legible SVG text sizing. SVG text is sized in viewBox units, so a fixed
// font-size shrinks with the rendered width (a 9-unit label in a ~553-unit
// viewBox renders at ~5.9 CSS px in a 360 px container). Instead we derive the
// label size from the viewBox width so labels render at >= MIN_LABEL_PX when
// the SVG is MIN_LABEL_WIDTH_PX wide (or wider).

/** Smallest acceptable rendered label size, in CSS px. */
export const MIN_LABEL_PX = 11
/** Narrowest container width the labels are guaranteed legible at, in CSS px. */
export const MIN_LABEL_WIDTH_PX = 360

/** Label font size in viewBox units for a viewBox of the given width. */
export function labelFontSize(viewBoxWidth: number): number {
  return Math.round(((MIN_LABEL_PX * viewBoxWidth) / MIN_LABEL_WIDTH_PX) * 100) / 100
}

/** Rendered CSS px size of a font given in viewBox units, at a container width. */
export function renderedPx(fontSizeUnits: number, viewBoxWidth: number, containerPx: number): number {
  return (fontSizeUnits * containerPx) / viewBoxWidth
}
