import type { CSSProperties, ReactNode } from 'react';
import '../../styles/Analytics.css';

interface AxLowerThirdProps {
  /** Logo (40px) or headshot node. */
  media?: ReactNode;
  title: string;
  subtitle?: string;
  /** Team accent from pickAccent(); used only as edge, wash and underline. */
  accent?: string | null;
  /** Window toggle and selects. */
  controls?: ReactNode;
  /** `h1` on pages, `h2` when embedded. */
  as?: 'h1' | 'h2';
}

export function AxLowerThird({ media, title, subtitle, accent, controls, as: Heading = 'h1' }: AxLowerThirdProps) {
  const style = (accent ? { '--ax-accent': accent } : undefined) as CSSProperties | undefined;
  return (
    <header className="ax-lower" style={style}>
      {media ? <div className="ax-lower__media">{media}</div> : null}
      <div className="ax-lower__text">
        <Heading className="ax-lower__title" title={title}>
          {title}
        </Heading>
        {subtitle ? <p className="ax-lower__sub">{subtitle}</p> : null}
      </div>
      {controls ? <div className="ax-lower__controls">{controls}</div> : null}
    </header>
  );
}
