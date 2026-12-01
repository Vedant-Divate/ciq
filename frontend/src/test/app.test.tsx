import {fireEvent, render, screen, within} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {describe, expect, it} from 'vitest';
import {AppRoutes} from '@/src/App';

function renderAtRoute(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

describe('CIQ Phase 0 UI', () => {
  it('renders Landing page with promise, read-only notice, and both CTAs', () => {
    renderAtRoute('/');

    expect(
      screen.getByRole('heading', {level: 1, name: /understand why your build failed/i}),
    ).toBeInTheDocument();
    expect(screen.getByText(/read-only github app · no auto-fix/i)).toBeInTheDocument();
    expect(
      screen.getByText(/never modifies repositories, reruns workflows/i),
    ).toBeInTheDocument();

    const demoLinks = screen.getAllByRole('link', {name: /open demo/i});
    expect(demoLinks.length).toBeGreaterThanOrEqual(1);
    expect(demoLinks[0]).toHaveAttribute('href', '/app');

    const connectButton = screen.getByRole('button', {name: /connect github/i});
    fireEvent.click(connectButton);
    expect(
      screen.getByRole('dialog', {name: /connect github app/i}),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole('button', {name: /close github connection dialog/i}),
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('renders /app workspace shell with summary cards, Needs attention table, and repository list', () => {
    renderAtRoute('/app');

    expect(
      screen.getByRole('heading', {level: 1, name: /failure investigation overview/i}),
    ).toBeInTheDocument();

    expect(screen.getAllByText(/synthetic demo scenario/i).length).toBeGreaterThan(3);

    expect(screen.getByText('Processed runs')).toBeInTheDocument();
    expect(screen.getByText('Failed runs')).toBeInTheDocument();
    expect(screen.getByText('Pending analyses')).toBeInTheDocument();
    expect(screen.getByText('Recurring signatures')).toBeInTheDocument();

    const attentionHeading = screen.getByRole('heading', {
      level: 2,
      name: /needs attention/i,
    });
    const attentionSection = attentionHeading.closest('section');
    expect(attentionSection).not.toBeNull();
    expect(
      within(attentionSection!).getAllByText('acme-platform/checkout-service').length,
    ).toBeGreaterThanOrEqual(1);

    const searchInput = screen.getByLabelText(/filter needs attention runs/i);
    fireEvent.change(searchInput, {target: {value: 'nonexistent-repo-xyz'}});
    expect(
      screen.getByText(/no synthetic runs match the current filter/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', {name: /clear filters/i}));
    expect(
      within(attentionSection!).getAllByText('acme-platform/billing-worker').length,
    ).toBeGreaterThanOrEqual(1);

    const reposHeading = screen.getByRole('heading', {
      level: 2,
      name: /repositories/i,
    });
    const reposSection = reposHeading.closest('section');
    expect(reposSection).not.toBeNull();
    expect(within(reposSection!).getByText('acme-platform/legacy-docs')).toBeInTheDocument();
    expect(
      within(reposSection!).getAllByText('Paused').length,
    ).toBeGreaterThanOrEqual(2);

    // Ensure no prohibited auto-fix or write actions exist
    for (const forbidden of [/^fix$/i, /^rerun$/i, /push patch/i, /^approve$/i]) {
      expect(screen.queryByRole('button', {name: forbidden})).not.toBeInTheDocument();
    }
  });
});
