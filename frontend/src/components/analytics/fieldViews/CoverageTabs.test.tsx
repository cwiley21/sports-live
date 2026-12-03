import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { CoverageTabs } from './CoverageTabs';

afterEach(cleanup);
const tabs = [
  { id: 'all', label: 'All', usageText: null, usageShare: null },
  { id: 'COVER_3', label: 'Cover 3', usageText: '38% of dropbacks', usageShare: 0.38 },
];
const css = readFileSync(join(__dirname, 'coverage.css'), 'utf8');

describe('CoverageTabs', () => {
  it('renders buttons with aria-pressed and usage text', () => {
    render(<CoverageTabs tabs={tabs} selected="all" onSelect={() => {}} />);
    expect(screen.getAllByRole('button')).toHaveLength(2);
    expect(screen.getByRole('button', { name: /All/ }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: /Cover 3/ }).getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByText('38% of dropbacks')).toBeTruthy();
  });
  it('selects unselected tabs only', () => {
    const fn = vi.fn();
    render(<CoverageTabs tabs={tabs} selected="all" onSelect={fn} />);
    fireEvent.click(screen.getByRole('button', { name: /All/ }));
    expect(fn).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /Cover 3/ }));
    expect(fn).toHaveBeenCalledWith('COVER_3');
    expect(fn).toHaveBeenCalledTimes(1);
  });
  it('has a labelled group and accessible css', () => {
    render(<CoverageTabs tabs={tabs} selected="all" onSelect={() => {}} />);
    expect(screen.getByRole('group', { name: 'Coverage' })).toBeTruthy();
    expect(css).toContain('flex-wrap: wrap');
    expect(css).not.toContain('overflow-x');
    expect(css).toContain('min-height: 44px');
    expect(css).not.toContain('accent-green');
  });
  it('distinguishes selected class', () => {
    render(<CoverageTabs tabs={tabs} selected="all" onSelect={() => {}} />);
    expect(screen.getByRole('button', { name: /All/ }).className).toContain('cov-tab--on');
    expect(screen.getByRole('button', { name: /Cover 3/ }).className).not.toContain('cov-tab--on');
  });
});
