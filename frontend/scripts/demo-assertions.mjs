// Shared absence checks for production bundles. Used by check-demo-mode.mjs for both
// builds and by src/demoAssertions.test.ts as an automated negative control.
// `files` is the list of emitted file paths; `text` is the concatenated .js/.html text.
export function absenceAssertions(files, text) {
  return [
    { label: 'no "/dev/viz" route string', ok: !text.includes('/dev/viz') },
    { label: 'no "Development only. Synthetic fixture" playground heading', ok: !text.includes('Development only. Synthetic fixture') },
    { label: 'no "Synthetic fixture" fixture label', ok: !text.includes('Synthetic fixture') },
    { label: 'no emitted asset named like VizPlayground', ok: !files.some((f) => /VizPlayground/i.test(f)) },
  ];
}
