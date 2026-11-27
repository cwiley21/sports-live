import type { QuadrantTeam } from '../../api/nbaAnalytics';
import { AxQuadrant } from '../analytics/AxQuadrant';
import { formatValue } from '../analytics/axFormat';
import { nbaSampleLine } from './nbaFormat';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

/** Highlight key for a team dot or table row; the page keeps one key for bars, rows and dots. */
export const nbaTeamKey = (id: string) => `team:${id}`;

interface NbaQuadrantProps {
  teams: QuadrantTeam[];
  /** ESPN id of the page team. */
  selectedId: string;
  highlightKey?: string | null;
  onHover?: (key: string | null) => void;
  onSelect?: (key: string) => void;
}

const fmt = (v: number) => formatValue(v, 'rating');

/**
 * Offense rating (x, right is better) against defensive rating allowed (y, inverted so up is better
 * defence). Thin wrapper over the shared AxQuadrant with NBA wording and formatters.
 */
export function NbaQuadrant({ teams, selectedId, highlightKey, onHover, onSelect }: NbaQuadrantProps) {
  return (
    <AxQuadrant
      className="axn-quad"
      teams={teams}
      selectedId={selectedId}
      highlightKey={highlightKey}
      onHover={onHover}
      onSelect={onSelect}
      formatX={fmt}
      formatY={fmt}
      formatTick={fmt}
      teamHref={(id) => `/teams/nba/${id}`}
      sampleUnit="possessions"
      sampleText={nbaSampleLine}
      tableSummary="See all 30 teams as a table"
      tableHeaders={{ off: 'Off rating', def: 'Def rating allowed' }}
      tableLinkClass="axn-quad__link"
      ariaLabel={({ count, abbr, corner }) =>
        `Offensive rating versus defensive rating allowed, in points per 100 possessions, for all ${count} teams. ${abbr} is in the ${corner} corner.`
      }
    />
  );
}
