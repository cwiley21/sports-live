import { describe, it, expect } from 'vitest'
import {
  FIELD_WIDTH_YD, FIELD_LENGTH_YD, END_ZONE_YD, HASH_FROM_SIDELINE_YD, HASH_LEFT_X, HASH_RIGHT_X,
  yardLineYs, yardLineLabel, fieldBounds,
} from './footballGeometry'

describe('footballGeometry', () => {
  it('has regulation dimensions', () => {
    expect(FIELD_WIDTH_YD).toBeCloseTo(160 / 3, 9)
    expect(FIELD_LENGTH_YD).toBe(120)
    expect(END_ZONE_YD).toBe(10)
  })
  it('places hashes 70ft 9in from sidelines', () => {
    expect(HASH_FROM_SIDELINE_YD).toBeCloseTo(23.5833, 4)
    expect(HASH_LEFT_X).toBeCloseTo(23.5833, 4)
    expect(HASH_RIGHT_X).toBeCloseTo(FIELD_WIDTH_YD - 23.5833, 4)
    expect(HASH_RIGHT_X - HASH_LEFT_X).toBeCloseTo(6.1667, 4)
  })
  it('lists 21 yard lines with goal lines and midfield', () => {
    const ys = yardLineYs()
    expect(ys.length).toBe(21)
    expect(ys[0]).toBe(10)
    expect(ys[20]).toBe(110)
    expect(ys).toContain(60)
  })
  it('labels numbers 10..50..10', () => {
    expect(yardLineLabel(20)).toBe(10)
    expect(yardLineLabel(60)).toBe(50)
    expect(yardLineLabel(100)).toBe(10)
    expect(yardLineLabel(10)).toBeNull()
    expect(yardLineLabel(25)).toBeNull()
  })
  it('returns full and local bounds', () => {
    const f = fieldBounds({ kind: 'full' })
    expect(f).toMatchObject({ xmin: 0, ymin: 0, ymax: 120 })
    expect(f.xmax).toBeCloseTo(53.333, 3)
    expect(fieldBounds({ kind: 'local', losY: 50, aheadYd: 20, behindYd: 10 })).toMatchObject({ ymin: 40, ymax: 70 })
  })
  it('throws when a local viewport exceeds the field', () => {
    expect(() => fieldBounds({ kind: 'local', losY: 115, aheadYd: 20, behindYd: 5 })).toThrow()
    expect(() => fieldBounds({ kind: 'local', losY: 5, aheadYd: 5, behindYd: 10 })).toThrow()
  })
})
