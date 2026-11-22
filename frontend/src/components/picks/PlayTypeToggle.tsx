import { flexLocked, type PlayType } from '../../store/slipStore';

interface Props {
  effective: PlayType;
  legCount: number;
  onChange: (pt: PlayType) => void;
}

export function PlayTypeToggle({ effective, legCount, onChange }: Props) {
  const locked = flexLocked(legCount);
  return (
    <div className="play-type-selector">
      <button
        type="button"
        className={`play-type-btn ${effective === 'power' ? 'active' : ''}`}
        onClick={() => onChange('power')}
      >
        Power
      </button>
      <button
        type="button"
        className={`play-type-btn ${effective === 'flex' ? 'active' : ''}`}
        disabled={locked}
        onClick={() => onChange('flex')}
      >
        {locked ? 'Flex · 3+ picks' : 'Flex'}
      </button>
    </div>
  );
}
