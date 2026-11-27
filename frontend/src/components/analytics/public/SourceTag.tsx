export type SourceKind = 'preview' | 'official' | 'replayed';

const TEXT: Record<SourceKind, string> = { preview: 'Preview', official: 'Official', replayed: 'Replayed' };

/** Preview / Official / Replayed tag. Exactly one per number; the three look different at a glance. */
export function SourceTag({ kind, hint }: { kind: SourceKind; hint?: string | null }) {
  return (
    <span className={`ax-tag ax-tag--${kind}`} title={kind === 'preview' && hint ? hint : undefined}>
      {TEXT[kind]}
    </span>
  );
}
