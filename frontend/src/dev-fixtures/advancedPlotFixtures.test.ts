import { describe, it, expect } from 'vitest'
import { prepareNbaShots } from '../viz'
import { HEX_LEAGUE_SAMPLE, makeHexSamples, HEX_SAMPLES, INVALID_VALID_COUNT } from './advancedPlotFixtures'

describe('advanced plot fixtures', () => {
  it('are seeded: two generations are deep-equal', () => {
    expect(makeHexSamples()).toEqual(makeHexSamples())
    expect(makeHexSamples()).toEqual(HEX_SAMPLES)
  })
  it('has the documented counts', () => {
    expect(HEX_SAMPLES.empty).toHaveLength(0)
    expect(HEX_SAMPLES.sparse).toHaveLength(12)
    expect(HEX_SAMPLES.identical).toHaveLength(40)
    expect(HEX_SAMPLES.dense).toHaveLength(2500)
    expect(new Set(HEX_SAMPLES.identical.map((p) => `${p.x},${p.y}`)).size).toBe(1)
  })
  it('league sample differs from the player sample', () => {
    expect(HEX_LEAGUE_SAMPLE).toHaveLength(2500)
    expect(HEX_LEAGUE_SAMPLE).not.toEqual(HEX_SAMPLES.dense)
  })
  it('invalid keeps a known valid count through prepareNbaShots', () => {
    const p = prepareNbaShots(HEX_SAMPLES.invalid)
    expect(p.drawn).toHaveLength(INVALID_VALID_COUNT)
    expect(p.dropped).toBe(HEX_SAMPLES.invalid.length - INVALID_VALID_COUNT)
  })
  it('valid samples are fully drawn', () => {
    for (const k of ['sparse', 'identical', 'dense'] as const) {
      expect(prepareNbaShots(HEX_SAMPLES[k]).dropped).toBe(0)
    }
  })
})
