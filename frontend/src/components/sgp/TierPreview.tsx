import type { SgpTier } from '../../hooks/usePredictionsQuery';
import { formatReturns } from '../../utils/payout';
import '../../styles/Sgp.css';

interface TierPreviewProps {
  tiers?: SgpTier[] | null;
  wager?: number | null;
  legCount: number;
  variant?: 'default' | 'slip';
}

export function TierPreview({ tiers, wager, legCount, variant = 'default' }: TierPreviewProps) {
  if (!tiers || tiers.length === 0 || !wager || wager <= 0) return null;
  if (variant === 'slip') {
    return (
      <ul className="sgp-tiers sgp-tiers--slip">
        {tiers.map((t) => (
          <li key={t.hits} className={`sgp-tier${t.total < wager ? ' sgp-tier--low' : ''}`}>
            <span>
              {t.hits}/{legCount} hit
            </span>
            <span>{formatReturns(t.total, wager)}</span>
          </li>
        ))}
      </ul>
    );
  }
  return (
    <div className="sgp-tiers">
      {tiers.map((t) => (
        <span key={t.hits} className={`sgp-tier${t.total < wager ? ' sgp-tier--low' : ''}`}>
          {t.hits}/{legCount} {'→'} {formatReturns(t.total, wager)}
        </span>
      ))}
    </div>
  );
}

export default TierPreview;
