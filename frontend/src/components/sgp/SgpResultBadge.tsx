import type { SgpResult } from '../../hooks/usePredictionsQuery';
import '../../styles/Sgp.css';

interface SgpResultBadgeProps {
  result?: SgpResult | null;
  wager?: number | null;
  playType?: string | null;
}

const signed = (n: number): string => (n > 0 ? `+${n}` : `${n}`);

export function SgpResultBadge({ result }: SgpResultBadgeProps) {
  if (!result) return null;
  const isRefund = result.status === 'refund';
  const cls = isRefund
    ? 'refund'
    : result.profit > 0
      ? 'win'
      : result.profit < 0
        ? 'loss'
        : 'refund';
  const statusText = isRefund ? 'Refunded' : result.status === 'win' ? 'Won' : 'Lost';
  return (
    <span className={`sgp-badge sgp-badge--${cls}`}>
      <span className="sgp-badge__status">{statusText}</span>
      {isRefund ? (
        <span className="sgp-badge__note">{result.note || 'Refunded'}</span>
      ) : (
        <span>
          {result.hits}/{result.effective_legs} {'·'} Returned {result.returned} ({signed(result.profit)})
        </span>
      )}
    </span>
  );
}

export default SgpResultBadge;
