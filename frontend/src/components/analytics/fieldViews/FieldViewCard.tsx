import type { ReactNode } from 'react';
import './fieldViews.css';

interface Props {
  title: ReactNode;
  subtitle?: ReactNode;
  /** Right-aligned header slot, for example a season picker. */
  actions?: ReactNode;
  /** Legend and notes. */
  footer?: ReactNode;
  children: ReactNode;
  /** Accessible name for the card. Defaults to the title when it is plain text. */
  ariaLabel?: string;
}

/** The shared frame around every field view: header, body and an optional footer. */
export function FieldViewCard({ title, subtitle, actions, footer, children, ariaLabel }: Props) {
  const label = ariaLabel ?? (typeof title === 'string' ? title : undefined);
  return (
    <section className="fv-card" aria-label={label}>
      <header className="fv-card-header">
        <div className="fv-card-heading">
          <h3 className="fv-card-title">{title}</h3>
          {subtitle ? <p className="fv-card-subtitle">{subtitle}</p> : null}
        </div>
        {actions ? <div className="fv-card-actions">{actions}</div> : null}
      </header>
      <div className="fv-card-body">{children}</div>
      {footer ? <footer className="fv-card-footer">{footer}</footer> : null}
    </section>
  );
}
