import { describe, it, expect, vi, beforeEach } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import * as zones from '../plots/zones'
import * as scatter from '../plots/scatter'

vi.mock('../plots/zones', async (importOriginal) => {
  const orig = await importOriginal<typeof import('../plots/zones')>()
  return {
    ...orig,
    assignZones: vi.fn(orig.assignZones),
    aggregateZones: vi.fn(orig.aggregateZones),
  }
})
vi.mock('../plots/scatter', async (importOriginal) => {
  const orig = await importOriginal<typeof import('../plots/scatter')>()
  return { ...orig, prepareScatter: vi.fn(orig.prepareScatter) }
})

import { NFL_DEPTH_FIXTURE, nflDepthBandStats } from './nflPlayZones'
import { nbaShotsToZoneStats, prepareNbaShots } from './nbaShotChart'

const shots = [
  { x: 0, y: 0, made: true },
  { x: 100, y: 100, made: false },
  { x: 235, y: 0, made: true },
]

beforeEach(() => {
  vi.mocked(zones.assignZones).mockClear()
  vi.mocked(zones.aggregateZones).mockClear()
  vi.mocked(scatter.prepareScatter).mockClear()
})

// jsdom replaces the global URL class, so the path is built from strings (as contrast.test.ts does).
const here = dirname(fileURLToPath(import.meta.url))
const srcRoot = resolve(here, '../..')

function sourceFiles(dir: string): string[] {
  const out: string[] = []
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) out.push(...sourceFiles(p))
    else if (/\.tsx?$/.test(name) && !/\.test\./.test(name)) out.push(p)
  }
  return out
}

const RATE_PATTERNS = [/numerator\s*\//, /\/\s*denominator/, /fgm\s*\//, /\/\s*fga/]
const hasRate = (src: string) => RATE_PATTERNS.some((re) => re.test(src))

describe('shared plot code', () => {
  it('both adapters call the shared assignZones', () => {
    nflDepthBandStats(NFL_DEPTH_FIXTURE)
    expect(zones.assignZones).toHaveBeenCalledTimes(1)
    nbaShotsToZoneStats(shots)
    expect(zones.assignZones).toHaveBeenCalledTimes(2)
  })

  it('both adapters call the shared aggregateZones', () => {
    nflDepthBandStats(NFL_DEPTH_FIXTURE)
    expect(zones.aggregateZones).toHaveBeenCalledTimes(1)
    nbaShotsToZoneStats(shots)
    expect(zones.aggregateZones).toHaveBeenCalledTimes(2)
  })

  it('the NBA adapter calls the shared prepareScatter', () => {
    prepareNbaShots(shots)
    expect(scatter.prepareScatter).toHaveBeenCalledTimes(1)
  })

  it('no zone rate computed outside viz/plots', () => {
    const files = [...sourceFiles(join(srcRoot, 'components', 'nba')), ...sourceFiles(join(srcRoot, 'viz', 'presets'))]
    expect(files.length).toBeGreaterThan(3)
    const offenders = files.filter((f) => hasRate(readFileSync(f, 'utf8')))
    expect(offenders).toEqual([])
  })

  it('no hex aggregation outside viz/plots', () => {
    const files = [...sourceFiles(join(srcRoot, 'components', 'nba')), ...sourceFiles(join(srcRoot, 'viz', 'presets'))]
    const HEX_PATTERNS = [
      /\bmade\s*\/\s*fga\b/,
      /\bfga\s*\+=/,
      /cube\s*round/i,
      /Math\.round\(\s*[a-z]*\s*(q|r)\w*\s*\)/,
    ]
    // The model file that will wrap hexbin() (a later plan) may call it, but not re-implement it.
    const offenders = files.filter((f) => {
      const src = readFileSync(f, 'utf8')
      return HEX_PATTERNS.some((re) => re.test(src))
    })
    expect(offenders).toEqual([])
  })

  it('hex scan finds the aggregation in plots/hexbin', () => {
    const src = readFileSync(join(srcRoot, 'viz', 'plots', 'hexbin.ts'), 'utf8')
    expect(/\bfga\s*\+=/.test(src)).toBe(true)
    expect(/Math\.round\(\s*[a-z]*\s*(q|r)\w*\s*\)/.test(src)).toBe(true)
  })

  it('scan finds the rate computation in plots/zones', () => {
    expect(hasRate(readFileSync(join(srcRoot, 'viz', 'plots', 'zones.ts'), 'utf8'))).toBe(true)
  })
})
