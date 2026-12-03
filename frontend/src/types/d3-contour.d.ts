// Minimal local declaration for d3-contour (no @types package; only what density.ts uses).
declare module 'd3-contour' {
  export interface ContourMultiPolygon {
    type: 'MultiPolygon'
    value: number
    coordinates: number[][][][]
  }
  export interface ContourDensity<D> {
    (data: ArrayLike<D>): ContourMultiPolygon[]
    contours(data: ArrayLike<D>): ((value: number) => ContourMultiPolygon) & { max: number }
    x(fn: (d: D) => number): this
    y(fn: (d: D) => number): this
    weight(w: number | ((d: D) => number)): this
    size(): [number, number]
    size(s: [number, number]): this
    cellSize(): number
    cellSize(n: number): this
    bandwidth(): number
    bandwidth(n: number): this
    thresholds(t: number | number[]): this
  }
  export function contourDensity<D = unknown>(): ContourDensity<D>
}
