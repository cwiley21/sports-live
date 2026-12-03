// NBA half-court geometry in the canonical viz frame: FEET, baseline at y = 0, x centred on the hoop
// (-25..25), y growing toward the half-court line (47). The hoop sits at (0, 5.25). Every other number
// is derived from COURT, so each dimension is written once. On screen the baseline is drawn at the top
// (flipY projection), so path arc sweep flags carry over from the old basket-centred frame unchanged.

const FT_Y = 19

export const COURT = {
  width: 50,
  length: 47,
  hoopY: 5.25,
  rimR: 0.75,
  backboardY: 4,
  backboardHalfWidth: 3,
  restrictedR: 4,
  laneHalf: 8,
  laneLength: FT_Y,
  freeThrowY: FT_Y,
  freeThrowR: 6,
  threeR: 23.75,
  cornerX: 22,
  centerR: 6,
} as const

const {
  width, length, hoopY, rimR, backboardY, backboardHalfWidth, restrictedR, laneHalf, laneLength,
  freeThrowY, freeThrowR, threeR, cornerX, centerR,
} = COURT

/** Where the straight corner line meets the arc (y of the join, about 14.20 ft). */
export const CORNER_JOIN_Y = hoopY + Math.sqrt(threeR ** 2 - cornerX ** 2)

export const COURT_BOUNDS = { xmin: -width / 2, xmax: width / 2, ymin: 0, ymax: length } as const
export const COURT_PADDING_FT = 1

/** Padded viewBox size in feet (1 viewBox unit = 1 ft). */
export const courtViewBox = (): { width: number; height: number } => ({
  width: width + 2 * COURT_PADDING_FT,
  height: length + 2 * COURT_PADDING_FT,
})

const n = (v: number): string => Number(v.toFixed(3)).toString()
const { xmin, xmax, ymin, ymax } = COURT_BOUNDS
const joinY = n(CORNER_JOIN_Y)

export interface CourtLine {
  id: string
  d: string
  dashed?: boolean
}

export const COURT_LINES: readonly CourtLine[] = [
  { id: 'outline', d: `M ${xmin} ${ymin} H ${xmax} V ${ymax} H ${xmin} Z` },
  { id: 'lane', d: `M ${-laneHalf} ${ymin} V ${laneLength} H ${laneHalf} V ${ymin}` },
  { id: 'ft-solid', d: `M ${-freeThrowR} ${freeThrowY} A ${freeThrowR} ${freeThrowR} 0 0 0 ${freeThrowR} ${freeThrowY}` },
  { id: 'ft-dashed', d: `M ${-freeThrowR} ${freeThrowY} A ${freeThrowR} ${freeThrowR} 0 0 1 ${freeThrowR} ${freeThrowY}`, dashed: true },
  { id: 'restricted', d: `M ${-restrictedR} ${backboardY} V ${hoopY} A ${restrictedR} ${restrictedR} 0 0 0 ${restrictedR} ${hoopY} V ${backboardY}` },
  { id: 'backboard', d: `M ${-backboardHalfWidth} ${backboardY} H ${backboardHalfWidth}` },
  { id: 'rim', d: `M ${-rimR} ${hoopY} A ${rimR} ${rimR} 0 1 0 ${rimR} ${hoopY} A ${rimR} ${rimR} 0 1 0 ${-rimR} ${hoopY} Z` },
  { id: 'three', d: `M ${-cornerX} ${ymin} V ${joinY} A ${threeR} ${threeR} 0 0 0 ${cornerX} ${joinY} V ${ymin}` },
  { id: 'centre', d: `M ${-centerR} ${ymax} A ${centerR} ${centerR} 0 0 1 ${centerR} ${ymax}` },
]

/** The painted lane rectangle (x -8..8, y 0..19), used for the paint fill. */
export const PAINT_RECT = { x: -laneHalf, y: ymin, width: 2 * laneHalf, height: laneLength } as const

export interface CourtZoneRegion {
  /** Exact SHOT_ZONE_BASIC string the API sends. */
  id: string
  path: string
  evenOdd: boolean
  contains(x: number, y: number): boolean
}

const inBounds = (x: number, y: number): boolean => x >= xmin && x <= xmax && y >= ymin && y <= ymax
const hoopDist = (x: number, y: number): number => Math.hypot(x, y - hoopY)
const inRestricted = (x: number, y: number): boolean => hoopDist(x, y) <= restrictedR
const inLane = (x: number, y: number): boolean => Math.abs(x) <= laneHalf && y >= ymin && y <= laneLength
const inCorner = (x: number, y: number): boolean => Math.abs(x) >= cornerX && y <= CORNER_JOIN_Y
const inAbove = (x: number, y: number): boolean => y > CORNER_JOIN_Y && hoopDist(x, y) >= threeR

const restrictedPath =
  `M ${-restrictedR} ${hoopY} A ${restrictedR} ${restrictedR} 0 1 0 ${restrictedR} ${hoopY} ` +
  `A ${restrictedR} ${restrictedR} 0 1 0 ${-restrictedR} ${hoopY} Z`

/** First-match order; the predicates are mutually exclusive, so boundary points belong to the earlier region. */
export const COURT_ZONE_REGIONS: readonly CourtZoneRegion[] = [
  {
    id: 'Restricted Area',
    path: restrictedPath,
    evenOdd: false,
    contains: (x, y) => inBounds(x, y) && inRestricted(x, y),
  },
  {
    id: 'In The Paint (Non-RA)',
    path: `M ${-laneHalf} ${ymin} H ${laneHalf} V ${laneLength} H ${-laneHalf} Z ${restrictedPath}`,
    evenOdd: true,
    contains: (x, y) => inBounds(x, y) && inLane(x, y) && !inRestricted(x, y),
  },
  {
    id: 'Left Corner 3',
    path: `M ${xmin} ${ymin} H ${-cornerX} V ${joinY} H ${xmin} Z`,
    evenOdd: false,
    contains: (x, y) => inBounds(x, y) && x < 0 && inCorner(x, y),
  },
  {
    id: 'Right Corner 3',
    path: `M ${cornerX} ${ymin} H ${xmax} V ${joinY} H ${cornerX} Z`,
    evenOdd: false,
    contains: (x, y) => inBounds(x, y) && x > 0 && inCorner(x, y),
  },
  {
    id: 'Mid-Range',
    path:
      `M ${-cornerX} ${ymin} H ${-laneHalf} V ${laneLength} H ${laneHalf} V ${ymin} H ${cornerX} ` +
      `V ${joinY} A ${threeR} ${threeR} 0 0 1 ${-cornerX} ${joinY} Z`,
    evenOdd: false,
    contains: (x, y) => inBounds(x, y) && !inLane(x, y) && !inCorner(x, y) && !inAbove(x, y),
  },
  {
    id: 'Above the Break 3',
    path:
      `M ${-cornerX} ${joinY} H ${xmin} V ${ymax} H ${xmax} V ${joinY} H ${cornerX} ` +
      `A ${threeR} ${threeR} 0 0 1 ${-cornerX} ${joinY} Z`,
    evenOdd: false,
    contains: (x, y) => inBounds(x, y) && inAbove(x, y),
  },
]
