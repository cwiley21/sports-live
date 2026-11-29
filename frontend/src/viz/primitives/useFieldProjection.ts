import { useContext } from 'react'
import { FieldProjectionContext } from '../surfaces/FootballField'
import type { Projection } from '../core/projection'

/** Projection of the enclosing FootballField; primitives take WORLD coordinates. */
export function useFieldProjection(): Projection {
  const p = useContext(FieldProjectionContext)
  if (!p) throw new Error('Viz primitives must be rendered inside a surface such as FootballField')
  return p
}
