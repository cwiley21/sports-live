import { useSearchParams } from 'react-router-dom';
import { usePlayerRoutes, usePlayerRunGaps, usePlayerThrowZones } from '../../hooks/useNflSpatial';
import { PassRushSeasonSelect } from '../analytics/passRush/PassRushSeasonSelect';
import { RouteTree } from '../analytics/fieldViews/RouteTree';
import { RunGapArrows } from '../analytics/fieldViews/RunGapArrows';
import { ThrowZoneGrid } from '../analytics/fieldViews/ThrowZoneGrid';
import {
  fieldViewRole,
  hashNote,
  routeSeasonPlan,
  runGapView,
  throwZoneView,
} from '../analytics/fieldViews/fieldViewModel';
import { parseGsn, parseZsn, writeGsn, writeZsn } from '../analytics/fieldViews/fieldViewParam';

interface Props {
  espnId: string;
  positionAbbr: string | null | undefined;
  subjectName: string;
}

/** Ids passed to the hooks: only the role's views get an id, so the others stay disabled. */
function useRoleQueries(espnId: string | undefined, positionAbbr: string | null | undefined, zsn: number | null, gsn: number | null) {
  const role = fieldViewRole(positionAbbr);
  const zonesId = role === 'passer' || role === 'receiver' ? espnId : undefined;
  const gapsId = role === 'rusher' ? espnId : undefined;
  const routesId = role === 'receiver' ? espnId : undefined;
  const zones = usePlayerThrowZones(zonesId, { season: zsn, role: role === 'receiver' ? 'receiver' : 'passer' });
  const gaps = usePlayerRunGaps(gapsId, { season: gsn });
  const routes = usePlayerRoutes(routesId, { season: zsn });
  const routesData = routes.isPlaceholderData ? undefined : routes.data;
  const plan = routesData ? routeSeasonPlan(routesData) : { refetchSeason: null, label: null };
  const fallback = usePlayerRoutes(plan.refetchSeason != null ? routesId : undefined, {
    season: plan.refetchSeason,
  });
  return { role, zones, gaps, routes, routesData, plan, fallback };
}

/** True when the player's role has field data. Shares query keys with FieldViewSection. */
export function useFieldViewAvailable(espnId: string | undefined, positionAbbr: string | null | undefined): boolean {
  const { role, zones, gaps, routes } = useRoleQueries(espnId, positionAbbr, null, null);
  if (!espnId || role == null) return false;
  // Cell and bucket lists are always full-length on a 200, so availability rests on real counts.
  const hasZones = zones.data?.available === true && (zones.data?.total.attempts ?? 0) > 0;
  if (role === 'passer') return hasZones;
  if (role === 'rusher') return gaps.data?.available === true && (gaps.data?.total.carries ?? 0) > 0;
  return hasZones || routes.data?.available === true || (routes.data?.routes.length ?? 0) > 0;
}

/** Role-based Field view for the NFL player Advanced tab. */
export function FieldViewSection({ espnId, positionAbbr, subjectName }: Props) {
  const [params, setParams] = useSearchParams();
  const zsn = parseZsn(params);
  const gsn = parseGsn(params);
  const { role, zones: zq, gaps: gq, routes: rq, routesData, plan, fallback } = useRoleQueries(
    espnId,
    positionAbbr,
    zsn,
    gsn,
  );
  if (role == null) return null;

  // keepPreviousData: a placeholder belongs to another season, so it is never rendered.
  const zones = zq.isPlaceholderData ? undefined : zq.data;
  const gaps = gq.isPlaceholderData ? undefined : gq.data;

  const showZones = role === 'passer' || role === 'receiver';
  const showRoutes = role === 'receiver';

  const fb = plan.refetchSeason != null ? (fallback.isPlaceholderData ? undefined : fallback.data) : undefined;
  const routeView = (() => {
    if (plan.refetchSeason != null) {
      if (fb) return fb;
      return fallback.isError ? ({ kind: 'error' } as const) : ({ kind: 'loading' } as const);
    }
    if (routesData) return routesData;
    return rq.isError ? ({ kind: 'error' } as const) : ({ kind: 'loading' } as const);
  })();
  const routeSeason = plan.refetchSeason ?? routesData?.season ?? zsn ?? 0;
  const seasonLabel = fb ? plan.label : null;

  return (
    <section className="ax-pr ax-fv-section" aria-labelledby="ax-fv-section-title">
      <h3 id="ax-fv-section-title" className="ax-pr-heading">
        Field view
      </h3>

      {showZones ? (
        <div className="ax-fv-block">
          <ThrowZoneGrid
            view={zones ? throwZoneView(zones) : zq.isError ? { kind: 'error' } : { kind: 'loading' }}
            subjectName={subjectName}
            season={zones?.season ?? zsn ?? 0}
            onRetry={() => void zq.refetch()}
            attribution={zones?.attribution}
            sourceNote={zones?.source_note}
            actions={
              <PassRushSeasonSelect
                id={`ax-fv-zsn-${espnId}`}
                seasons={zq.data?.seasons ?? []}
                value={zsn ?? zones?.season ?? null}
                onChange={(y) => writeZsn(params, setParams, y)}
              />
            }
          />
        </div>
      ) : null}

      {showRoutes ? (
        <div className="ax-fv-block">
          <RouteTree
            view={routeView}
            seasonLabel={seasonLabel}
            subjectName={subjectName}
            season={routeSeason}
            onRetry={() => void (plan.refetchSeason != null ? fallback.refetch() : rq.refetch())}
          />
        </div>
      ) : null}

      {role === 'rusher' ? (
        <div className="ax-fv-block">
          <RunGapArrows
            view={gaps ? runGapView(gaps) : gq.isError ? { kind: 'error' } : { kind: 'loading' }}
            hashNote={hashNote(gaps?.charting)}
            subjectName={subjectName}
            season={gaps?.season ?? gsn ?? 0}
            onRetry={() => void gq.refetch()}
            attribution={gaps?.attribution}
            actions={
              <PassRushSeasonSelect
                id={`ax-fv-gsn-${espnId}`}
                seasons={gq.data?.seasons ?? []}
                value={gsn ?? gaps?.season ?? null}
                onChange={(y) => writeGsn(params, setParams, y)}
              />
            }
          />
        </div>
      ) : null}
    </section>
  );
}
