import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Vitest runs from frontend/, so the repo root is one level up.
const FRONTEND = process.cwd()
const REPO = resolve(FRONTEND, '..')
const README = resolve(FRONTEND, 'src/viz/README.md')
const PRESETS = resolve(FRONTEND, 'src/viz/presets')
const ALLOWED = ['Real data', 'Fixture (illustrative)']

type Row = { file: string; kind: string }

function tableRows(text: string): Row[] {
  const rows: Row[] = []
  for (const line of text.split(/\r?\n/)) {
    const m = /^\|\s*`([^`]+\.ts)`\s*\|(.*)$/.exec(line)
    if (!m) continue
    const cols = m[2].split('|').map((c) => c.trim())
    rows.push({ file: m[1], kind: cols[1] ?? '' })
  }
  return rows
}

function presetFiles(): string[] {
  return readdirSync(PRESETS, { withFileTypes: true })
    .filter((d) => d.isFile() && d.name.endsWith('.ts') && !d.name.endsWith('.test.ts'))
    .map((d) => d.name)
}

/** Preset files with no valid table row. */
function missingFromTable(text: string, files: string[]): string[] {
  const rows = tableRows(text)
  return files.filter((f) => !rows.some((r) => r.file === f && ALLOWED.includes(r.kind)))
}

describe('viz README guard', () => {
  const text = readFileSync(README, 'utf8')

  it('has the required headings', () => {
    for (const h of ['Limitations', 'Add a surface', 'Add a primitive', 'Add a plot', 'Add a preset']) {
      expect(text.toLowerCase()).toContain(`## ${h.toLowerCase()}`)
    }
  })

  it('has a valid table row for every preset module', () => {
    const files = presetFiles()
    expect(files.length).toBeGreaterThanOrEqual(6)
    expect(missingFromTable(text, files)).toEqual([])
  })

  it('has no table row for a file that does not exist', () => {
    const stale = tableRows(text).filter((r) => !existsSync(resolve(PRESETS, r.file)))
    expect(stale).toEqual([])
  })

  it('reports a preset that is missing from the table', () => {
    const files = presetFiles()
    const without = text
      .split(/\r?\n/)
      .filter((l) => !l.startsWith('| `nflPlayZones.ts`'))
      .join('\n')
    expect(missingFromTable(without, files)).toEqual(['nflPlayZones.ts'])
    const badKind = text.replace('| Fixture (illustrative) |', '| Maybe |')
    expect(missingFromTable(badKind, files)).toEqual(['nflPlayZones.ts'])
  })

  it('is linked from the root README and the architecture doc', () => {
    for (const rel of ['README.md', 'docs/ARCHITECTURE.md']) {
      const doc = readFileSync(resolve(REPO, rel), 'utf8')
      expect(doc).toContain('Visualization engine README')
      expect(doc).toContain('frontend/src/viz/README.md')
    }
  })
})
