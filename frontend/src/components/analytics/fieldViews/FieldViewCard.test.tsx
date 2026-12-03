import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { FieldViewCard } from './FieldViewCard';

afterEach(cleanup);

describe('FieldViewCard', () => {
  it('renders title, subtitle, actions, body and footer in a labelled section', () => {
    render(
      <FieldViewCard title="Throw zones" subtitle="120 attempts" actions={<button>Season</button>} footer={<p>Legend</p>}>
        <div>Body</div>
      </FieldViewCard>,
    );
    const card = screen.getByRole('region', { name: 'Throw zones' });
    expect(card.tagName).toBe('SECTION');
    expect(card.className).toContain('fv-card');
    expect(screen.getByRole('heading', { name: 'Throw zones' })).toBeTruthy();
    expect(screen.getByText('120 attempts')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Season' })).toBeTruthy();
    expect(screen.getByText('Body')).toBeTruthy();
    expect(screen.getByText('Legend')).toBeTruthy();
  });

  it('omits optional slots and honors an explicit aria-label', () => {
    const { container } = render(
      <FieldViewCard title={<span>Routes</span>} ariaLabel="Routes card">
        <div>Body</div>
      </FieldViewCard>,
    );
    expect(screen.getByLabelText('Routes card')).toBeTruthy();
    expect(container.querySelector('.fv-card-subtitle')).toBeNull();
    expect(container.querySelector('.fv-card-actions')).toBeNull();
    expect(container.querySelector('.fv-card-footer')).toBeNull();
  });
});
