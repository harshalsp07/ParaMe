/** @jest-environment jsdom */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BudgetMeter } from '@/components/dashboard/BudgetMeter';
import OnboardingPage from '@/app/dashboard/onboarding/page';

const mockGetToken = jest.fn(async () => 'clerk-test-jwt-123');

jest.mock('@clerk/nextjs', () => ({
  useUser: () => ({
    isLoaded: true,
    user: {
      username: 'ada',
      firstName: 'Ada',
      primaryEmailAddress: { emailAddress: 'ada@example.com' },
    },
  }),
  useAuth: () => ({
    isLoaded: true,
    getToken: mockGetToken,
  }),
  UserButton: () => <div data-testid="clerk-user-button" />,
}));

jest.mock('next/link', () => {
  return function MockLink({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    [key: string]: unknown;
  }) {
    return (
      <a href={href} {...rest}>
        {children}
      </a>
    );
  };
});

describe('BudgetMeter color states', () => {
  it('test_budget_meter_color_states_74_75_90_percent', () => {
    const { rerender } = render(<BudgetMeter spentCents={740} capCents={1000} />);
    const meter = screen.getByTestId('budget-meter');
    const bar = screen.getByTestId('budget-meter-bar');

    expect(meter).toHaveAttribute('data-state', 'live');
    expect(bar.className).toContain('bg-state-live');
    expect(bar.style.width).toBe('74%');
    expect(screen.queryByText(/HD voice & singing paused/i)).not.toBeInTheDocument();

    rerender(<BudgetMeter spentCents={750} capCents={1000} />);
    expect(meter).toHaveAttribute('data-state', 'warn');
    expect(bar.className).toContain('bg-state-warn');
    expect(bar.style.width).toBe('75%');
    expect(screen.queryByText(/HD voice & singing paused/i)).not.toBeInTheDocument();

    rerender(<BudgetMeter spentCents={890} capCents={1000} />);
    expect(meter).toHaveAttribute('data-state', 'warn');
    expect(bar.className).toContain('bg-state-warn');
    expect(bar.style.width).toBe('89%');

    rerender(<BudgetMeter spentCents={900} capCents={1000} />);
    expect(meter).toHaveAttribute('data-state', 'error');
    expect(bar.className).toContain('bg-state-error');
    expect(bar.style.width).toBe('90%');
    expect(
      screen.getByText(/HD voice & singing paused; T2\/T3 calls stay online/i)
    ).toBeInTheDocument();
  });
});

describe('OnboardingPage', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    mockGetToken.mockClear();
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 201,
      json: async () => ({ status: 'created', id: 'p-1', handle: 'ada-twin' }),
      text: async () => '',
    })) as unknown as typeof fetch;
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('test_onboarding_calls_post_personas', async () => {
    render(<OnboardingPage />);

    const handleInput = screen.getByLabelText(/handle/i);
    const nameInput = screen.getByLabelText(/display name/i);
    const bioInput = screen.getByLabelText(/bio/i);

    fireEvent.change(handleInput, { target: { value: 'ada-twin' } });
    fireEvent.change(nameInput, { target: { value: 'Ada Lovelace' } });
    fireEvent.change(bioInput, { target: { value: 'Analytical engine twin' } });

    const submitBtn = screen.getByRole('button', { name: /create twin|launch twin/i });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledTimes(1);
    });

    const [url, options] = (global.fetch as jest.Mock).mock.calls[0];
    expect(String(url)).toMatch(/\/api\/personas$/);
    expect(options.method).toBe('POST');
    expect(options.headers.Authorization).toBe('Bearer clerk-test-jwt-123');

    const body = JSON.parse(options.body);
    expect(body).toMatchObject({
      handle: 'ada-twin',
      display_name: 'Ada Lovelace',
      bio: 'Analytical engine twin',
    });

    await waitFor(() => {
      expect(screen.getByRole('link', { name: /face studio/i })).toHaveAttribute(
        'href',
        '/dashboard/face'
      );
      expect(screen.getByRole('link', { name: /voice studio/i })).toHaveAttribute(
        'href',
        '/dashboard/voice'
      );
    });
  });
});
