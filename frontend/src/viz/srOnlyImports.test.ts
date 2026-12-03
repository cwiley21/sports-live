// Guard (Phase 28): every viz consumer that renders the visually hidden
// `ax-sr-only` class imports Analytics.css itself, so the hidden text equivalent
// never depends on another component having loaded the stylesheet first.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const VIZ_CONSUMER_DIRS = [
  'components/analytics/fieldViews',
  'components/analytics/matchup',
  'components/analytics/passRush',
  'components/game',
  'components/nba',
  'viz',
]

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) ? [full] : []
  })
}

describe('ax-sr-only consumers import Analytics.css', () => {
  const files = VIZ_CONSUMER_DIRS.flatMap((d) => sourceFiles(join(SRC, d)))
  const users = files.filter((f) => readFileSync(f, 'utf-8').includes('ax-sr-only'))

  it('finds the consumers it guards', () => {
    expect(users.length).toBeGreaterThan(3)
  })

  it.each(users.map((f) => [relative(SRC, f).replace(/\\/g, '/'), f]))('%s', (_name, file) => {
    expect(readFileSync(file, 'utf-8')).toMatch(/import ['"][./]*\/?(?:\.\.\/)*styles\/Analytics\.css['"]/)
  })
})
