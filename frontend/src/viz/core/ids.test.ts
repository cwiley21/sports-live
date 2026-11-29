import { describe, it, expect } from 'vitest'
import { sanitizeId, svgUrlRef } from './ids'

describe('ids', () => {
  it('sanitizeId strips colons and unsafe chars', () => {
    const id = sanitizeId(':r1:')
    expect(id).not.toContain(':')
    expect(id).toMatch(/^viz-[A-Za-z0-9_-]+$/)
    expect(sanitizeId('a)b#c')).toMatch(/^viz-[A-Za-z0-9_-]+$/)
  })
  it('different inputs give different outputs', () => {
    expect(sanitizeId(':r1:')).not.toBe(sanitizeId(':r2:'))
  })
  it('is collision-free: lossy cases that used to collide stay distinct', () => {
    expect(sanitizeId('a:b')).not.toBe(sanitizeId('a_b'))
    expect(sanitizeId(':r0:')).not.toBe(sanitizeId('_r0_'))
    expect(sanitizeId('a b')).not.toBe(sanitizeId('a_20_b'))
    const inputs = [':r0:', '_r0_', 'a:b', 'a_b', 'a_3a_b', 'a b', 'a-b', '', '_', '__', 'é', 'e']
    expect(new Set(inputs.map(sanitizeId)).size).toBe(inputs.length)
  })
  it('output is always url(#...)-safe', () => {
    for (const raw of [':r0:', 'a)b#c', 'x y', '😀']) expect(sanitizeId(raw)).toMatch(/^viz-[A-Za-z0-9_-]+$/)
  })
  it('svgUrlRef wraps the id', () => {
    expect(svgUrlRef('viz-a')).toBe('url(#viz-a)')
  })
})
