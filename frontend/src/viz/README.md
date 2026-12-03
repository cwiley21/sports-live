# Visualization engine

SVG visualization engine for sport surfaces (football field, basketball court, strike zone, diamond), drawing primitives, shared plots and scene presets. Production code imports only through `frontend/src/viz/index.ts`.

## Purpose

The engine draws sport surfaces in real-world units and layers primitives and plots on top of them. It is descriptive only: it shows counts, rates and shapes from the API or from labelled fixtures. It does not infer, predict or fabricate positions. Surfaces live in `surfaces/`, primitives in `primitives/`, plots in `plots/`, plain-data presets in `presets/`, shared interaction in `interaction/`, and the one stylesheet in `viz.css`.

## Coordinate conventions

All data is in world units, never pixels (spec section 4).

- Football: yards. Lateral x across the field, y downfield; the line of scrimmage of a template sits at its own origin.
- NBA court: feet, with the baseline at y = 0 and x across the court. The NBA API sends tenths of feet with the basket at the origin; `sourceToCourt` in `presets/nbaShotChart.ts` is the only place units or origin change.
- Baseball: feet from home plate.
- Strike zone: feet.

Scale is uniform and the SVG uses `preserveAspectRatio="xMidYMid meet"`. `createProjection` and `clientToWorld` (via `getScreenCTM`) are exact inverses, so a pointer position maps back to world units. `FootballField` also accepts `orientation: 'portrait' | 'landscape'`; landscape is a projection rotation, not a CSS transform.

## Layer order

Layers draw in the order of `LAYER_ORDER` in `core/types.ts`:

1. `surface`
2. `zone`
3. `density`
4. `path`
5. `vector`
6. `marker`
7. `annotation`
8. `highlight`

`surface` is drawn by the surface itself. Decorative layers take no pointer events; only interactive marks do.

## Add a surface

Follow `surfaces/FootballField.tsx` and `surfaces/BasketballCourt.tsx`.

1. Put geometry constants in a `*Geometry.ts` file with its own test. Keep geometry pure and exported from `index.ts`.
2. Build the component with `const uid = sanitizeId(useId())` and derive `titleId`, `descId` and a clip id from it. Never use a raw `useId()` value in an id or `url(#...)`; use `sanitizeId` and `svgUrlRef` from `core/ids`.
3. Render `<title id={titleId}>` and `<desc id={descId}>` inside the `<svg>`.
4. Set `role="img"` with `aria-labelledby` and `aria-describedby` when the surface is static. When children are interactive, use `role="group"` instead, because `role="img"` makes descendants presentational and hides focusable marks (see the `interactive` prop on `FootballField`).
5. Accept an optional `summaryId` prop. `FootballField` sets `aria-describedby={summaryId ?? descId}`, so the description points at a visible summary paragraph when the consumer renders one. `ComparisonPanel` forwards `summaryId` the same way; the consumer renders the paragraph.
6. Set the `viewBox` from the geometry bounds plus padding and export the surface and its props type from `index.ts`.

## Add a primitive

Primitives are the small SVG building blocks in `primitives/` (`Marker`, `Arrow`, `Path`, `Polygon`, `Annotation`, `Legend`). A primitive must render from world units through the projection (`useFieldProjection`) and must not read pixels. Classify it into a `RenderLayer` (`zone`, `density`, `path`, `vector`, `marker`, `annotation`, `highlight`) so `LayerStack` places it in `LAYER_ORDER`. Add a test in `primitives/primitives.test.tsx` and export it from `index.ts`.

## Add a plot

Shared plots live in `plots/`: `ScatterPlot`, `ZonePlot` (`ZoneFills`, `ZoneLabels`) and `HexPlot` (`HexUnderlay`, `HexHighlight`). Keep the maths (`zones.ts`, `scatter.ts`, `hexbin.ts`) pure and separate from the renderer, and sport-neutral.

Interaction is shared, not per plot:

- `usePlotSelection()` returns `rootProps` (spread on a `position: relative` figure wrapper), `markProps(key, { label, focusable })` for each mark, plus `pinnedKey`, `previewKey`, `activeKey`, `anchor`, `toggle`, `clear` and `isPinned`. Hover or focus previews a mark; click, tap, Enter or Space pins it; Escape or a tap outside clears the pin.
- `PlotTooltip` takes `selection`, `title` and `lines` and positions itself with the pure `placeTooltip`. Content is rendered as React text only; never inject markup into it.
- `DENSE_MARK_THRESHOLD` is 50 and `isDense(markCount)` is true above it. A dense plot gets no per-mark tab stops (`focusable: false`) and must provide a hidden table.
- `plotSummary.ts` has the pure formatters for the visible one-line summary: `summarizeRate`, `summarizeCount`, `summarizeDelta`, `illustrativeSummary`, `smallSampleLine` and `missingLine`. Pass already formatted strings; the module has no component imports.

## Add a preset

A preset is a pure adapter in `presets/`: plain data in, a scene or plain-data spec out, with no React and no side effects.

1. Create `presets/yourPreset.ts` with a header comment stating what is real and what is illustrative.
2. For scene-spec presets, produce a `SceneSpec`, check it with `validateSceneSpec`, and draw it with `renderScene(spec, ctx)`. The production layer renderers are `PRODUCTION_RENDERERS` in `plots/sceneRegistry.tsx`. A layer type with no renderer throws a `SceneSpecError`. The `density` layer is registered only in `pages/dev/devSceneRegistry.tsx`, so it stays out of the production bundle.
3. Add a test file next to it.
4. Add a row to the preset table below. The guard test `readme.test.ts` fails if a preset file has no row, if a row names a file that does not exist, or if the third column is not exactly `Real data` or `Fixture (illustrative)`.

## Presets: real data or fixture

| Preset | Data | Real or fixture | Source |
|---|---|---|---|
| `passRushTemplate.ts` | 11v11 shotgun alignment for the 4 vs 5+ rush comparison | Real data | Real API counts and rates drawn on constant illustrative geometry; player positions are schematic |
| `coverageShellTemplates.ts` | Coverage shell zones and man lines | Real data | Real coverage metrics from the API on constant illustrative geometry; Cover 6, Cover 9 and 2-Man role maps are provisional |
| `fieldViewTemplates.ts` | Throw zones, run gaps, route tree geometry | Real data | Real API metrics on constant illustrative geometry; route shapes are illustrative |
| `nbaShotChart.ts` | NBA shots (x, y), zone stats | Real data | NBA shot API; tenths of feet converted to court feet by `sourceToCourt` |
| `nbaShotScene.ts` | NBA shot scene spec (zones, hex, points) | Real data | Built from the prepared NBA shots and shared zone and hex functions |
| `nflPlayZones.ts` | NFL depth bands over `NFL_DEPTH_FIXTURE` (24 synthetic throws) | Fixture (illustrative) | Synthetic fixture, dev playground only; not API data |

## Accessibility checklist

Every plot or surface that ships should have:

- [ ] A name (`<title>`) and a description (`<desc>`).
- [ ] A visible summary below the figure, referenced by `summaryId` and `aria-describedby`.
- [ ] A hidden table (`ax-sr-only`): always when the figure is interactive, required above 50 marks.
- [ ] Keyboard: marks are tab stops (unless dense) and Enter or Space pins them.
- [ ] Touch: tap pins a mark; Escape or a tap outside clears it.
- [ ] Reduced motion: handled by the one `prefers-reduced-motion` rule in `viz.css`, enforced by `reducedMotion.test.ts`. Do not add per-component motion rules.
- [ ] An explicit import of `Analytics.css` wherever `ax-sr-only` is used, so the hidden table is hidden in that bundle.

## Limitations

- No player tracking data. Positions are schematic, derived or illustrative; measured positions are never fabricated (V1.2 spatial viz spec).
- NFL has no per-play coordinates. Only NBA shots have x and y. NFL views use fixed geometry templates carrying real aggregate metrics.
- Baseball surfaces and the strike zone use illustrative fixtures only (playground).
- Rusher counts are charted from 2022. Starting hash and defenders in the box are charted from 2022 (phases 22 to 27).
- The `was_pressure` source changes from NGS to FTN in 2023, so pressure rates across that boundary are not strictly comparable.
- Coverage data covers 2018 to 2025; 2016 and 2017 are null. 2026 shows the last completed season.
- Route types are drawn only as illustrative shapes, not tracked routes.
- Cover 6, Cover 9 and 2-Man role maps are provisional defaults pending owner review.
- Small-sample thresholds apply: 30 dropbacks for NFL views, 20 shots for NBA zones. Small cells are labelled, not hidden.
- Density shows where shots concentrate, not shooting efficiency.
- NBA shot points are capped at 2,500 (`MAX_DRAWN_POINTS`).
- Benchmark numbers in [docs/VIZ_BENCHMARK.md](../../../docs/VIZ_BENCHMARK.md) are dev-mode, from one Windows desktop in Chrome, and predate the harness memoization fix. Do not quote them as production performance.
- The live drive chart payload is unverified (owner-deferred).
- Phase 27 pixel parity is owner-deferred.
- No zoom, pan, or SVG or PNG export (spec section 14, deferred; listed under REQUIREMENTS Future).
- The frontend GitHub workflow runs typecheck, rewrites and build, but not Vitest. Run `npm test` locally.

## Verification

Commands to run locally. This README documents them; it does not record results.

```
cd frontend && npm test
cd frontend && VITE_API_URL=https://api.example.invalid npm run ci
cd frontend && npm run check:demo
uv run pytest
```

Backend tests need a PostgreSQL URL set only through the environment, as a placeholder like `postgresql+psycopg2://nfl_live:<password>@127.0.0.1:5432/postgres`; see [docs/POSTGRES.md](../../../docs/POSTGRES.md). Never commit a real URL or credentials.
