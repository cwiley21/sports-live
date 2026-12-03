// Shared absence checks for production bundles. Used by check-demo-mode.mjs for both
// builds and by src/demoAssertions.test.ts as an automated negative control.
// `files` is the list of emitted file paths; `text` is the concatenated .js/.html text.
export function absenceAssertions(files, text) {
  return [
    { label: 'no "/dev/viz" route string', ok: !text.includes('/dev/viz') },
    { label: 'no "Development only. Synthetic fixture" playground heading', ok: !text.includes('Development only. Synthetic fixture') },
    { label: 'no "Synthetic fixture" fixture label', ok: !text.includes('Synthetic fixture') },
    // Bundle guard: the baseball surfaces are re-exported from the viz barrel and rely on tree-shaking.
    { label: 'no "Baseball diamond" surface text', ok: !text.includes('Baseball diamond') },
    { label: 'no "Plate 17 in" strike-zone text', ok: !text.includes('Plate 17 in') },
    // Phase 26 dev-only code (benchmark, density) must not reach a normal production bundle. The minifier
    // mangles the `contourDensity` identifier, so that check alone is weak; the d3-contour error string
    // survives minification and is the check that fails when the density engine leaks (verified against
    // a development-mode build that includes VizPlayground).
    { label: 'no "Benchmark (development only" section title', ok: !text.includes('Benchmark (development only') },
    { label: 'no "Shot concentration (not efficiency)" density heading', ok: !text.includes('Shot concentration (not efficiency)') },
    { label: 'no d3-contour "contourDensity" code', ok: !text.includes('contourDensity') },
    { label: 'no d3-contour "invalid bandwidth" string (density engine)', ok: !text.includes('invalid bandwidth') },
    // Phase 27 dev-only registry (adds the density layer type); the marker is a plain literal that survives minification.
    { label: 'no "Dev scene registry with density layer" marker', ok: !text.includes('Dev scene registry with density layer') },
    { label: 'no emitted asset named like VizPlayground', ok: !files.some((f) => /VizPlayground/i.test(f)) },
  ];
}
