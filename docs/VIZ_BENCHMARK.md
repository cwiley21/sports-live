# Viz benchmark

Status: recorded 2026-12-02 (one owner run, dev mode).

## Purpose

Measure how much the shared plots cost at three sizes, so a later phase can decide with evidence
whether any plot needs Canvas. This phase makes no Canvas decision (deferred).

Surfaces: Points (scatter of makes and misses), Hex (hexbin), Density (contour bands). Sizes: 100,
1,000 and 10,000 events.

## Method

The benchmark lives in the development-only playground at `/dev/viz`, in the section "Benchmark
(development only, synthetic fixture)". Click "Run benchmark", then "Copy results".

- Every measured step runs from the Run button's click handler, wrapped in `flushSync`, and is timed
  with `performance.now()`. Nothing is timed in an effect.
- Each cell is the median of 5 runs, in milliseconds.
- **Initial render:** a fresh mount of the plot with a seeded synthetic fixture, until the DOM is
  committed.
- **Update:** a second seeded fixture of the same size applied to the mounted plot.
- **Interaction:** one dispatched focus event on a table row (Points and Hex) or on a density
  legend swatch (Density), timed until the readout DOM has updated.
- **Paint:** the initial-render commit plus two `requestAnimationFrame` waits, on a fresh mount.
- The plots are called directly, not through the NBA shot chart, so the 10,000-event case is above
  the production cap of 2,500 shots. It measures the plot, not the page.

## Caveat: these are dev-mode numbers

The numbers come from the Vite dev server with the development React build; harness roots are not
wrapped in StrictMode. They are dev-mode numbers, not production numbers: a production build will be
faster, because the development React build adds extra checks. Compare cells with each other on one
machine, and do not quote them as production performance.

The recorded run (2026-12-02) predates the harness memoization fix (review WR-04), so its Hex and Points interaction numbers slightly overstate cost; re-run to refresh.

## Environment

| Item | Value |
| --- | --- |
| Device | Owner's Windows desktop (hardware not recorded) |
| OS | Windows (NT 10.0, x64) |
| Browser and version | Chrome 158 |
| Viewport | 1920 x 957 px |
| Date | 2026-12-02T02:44:25Z |

## Results (ms, median of 5 runs)

| Surface | Events | Initial render | Update | Interaction | Paint |
| --- | --- | --- | --- | --- | --- |
| Points | 100 | 1.7 | 1.7 | 1.2 | 7.9 |
| Points | 1,000 | 13.5 | 12.6 | 9.2 | 19.2 |
| Points | 10,000 | 136.3 | 126.1 | 91.5 | 183.3 |
| Hex | 100 | 0.8 | 0.9 | 0.7 | 10.2 |
| Hex | 1,000 | 1.7 | 1.8 | 1.5 | 7.9 |
| Hex | 10,000 | 2.9 | 3.0 | 2.7 | 9.9 |
| Density | 100 | 1.8 | 1.6 | 0.2 | 9.9 |
| Density | 1,000 | 1.5 | 1.4 | 0.2 | 10.1 |
| Density | 10,000 | 1.7 | 1.7 | 0.2 | 7.9 |

Paint is the initial-render commit plus two `requestAnimationFrame` waits. It is reported on its own
and is not part of the other columns.

## Reading the results

Report the numbers as measured. No Canvas decision is made in this phase; whether any plot needs
Canvas is deferred to a later phase.

Observations from this run (dev mode):
- Points (one SVG mark per event) scales roughly linearly: about 136 ms initial render and 183 ms to
  paint at 10,000 events, which is above one 100 ms interaction budget. The production page caps
  points at 2,500.
- Hex and Density aggregate first, so their cost barely grows with event count (under 3 ms render at
  10,000). Paint stays near one frame pair (about 8-10 ms) for both.
- Density's 0.2 ms interaction is a class toggle on a band; it never recomputes contours.
