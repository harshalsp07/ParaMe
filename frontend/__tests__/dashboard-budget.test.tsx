/** @jest-environment jsdom */
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BudgetMeter } from '@/components/dashboard/BudgetMeter';
import OnboardingPage from '@/app/dashboard/onboarding/page';
import DashboardPage from '@/app/dashboard/page';

const mockGetToken = jest.fn(async () => 'auth-test-jwt-123');
const mockReplace = jest.fn();
const mockSearchParams = new URLSearchParams();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: jest.fn(), refresh: jest.fn() }),
  useSearchParams: () => mockSearchParams,
}));

jest.mock('@/lib/auth-client', () => ({
  useUser: () => ({
    isLoaded: true,
    isSignedIn: true,
    user: {
      id: 'user-ada',
      email: 'ada@example.com',
      name: 'Ada Lovelace',
      firstName: 'Ada',
      fullName: 'Ada Lovelace',
      username: 'ada',
      imageUrl: null,
      primaryEmailAddress: { emailAddress: 'ada@example.com' },
    },
  }),
  useAuth: () => ({
    isLoaded: true,
    isSignedIn: true,
    userId: 'user-ada',
    getToken: mockGetToken,
    signOut: jest.fn(async () => {}),
  }),
}));

jest.mock('@/components/auth/AccountMenu', () => ({
  AccountMenu: () => <div data-testid="account-menu" />,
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

  it('renders explicit unavailable state on error instead of $0.00 NOMINAL', () => {
    render(<BudgetMeter spentCents={null} capCents={null} error="HTTP 500" />);
    const meter = screen.getByTestId('budget-meter');
    expect(meter).toHaveAttribute('data-state', 'unavailable');
    expect(screen.getByText('UNAVAILABLE')).toBeInTheDocument();
    expect(screen.getByText(/Budget telemetry unavailable/i)).toBeInTheDocument();
    expect(screen.queryByText(/NOMINAL/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/\$0\.00/)).not.toBeInTheDocument();
  });

  it('renders restricted state when deployment spend is operator-gated', () => {
    render(<BudgetMeter spentCents={null} capCents={null} restricted />);
    const meter = screen.getByTestId('budget-meter');
    expect(meter).toHaveAttribute('data-state', 'restricted');
    expect(screen.getByText(/SHARED CAP/i)).toBeInTheDocument();
    expect(screen.getByText(/visible only to operators/i)).toBeInTheDocument();
    expect(screen.queryByText(/NOMINAL/i)).not.toBeInTheDocument();
  });
});

describe('DashboardPage persona isolation & budget error handling', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    mockGetToken.mockClear();
  });

  it('does not fall back to user.username when budget returns persona_handle: null', async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL): Promise<Partial<Response>> => {
      const url = String(input);
      if (url.includes('/api/metrics/budget')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            provider: 'modal',
            scope: 'none',
            spent_cents: 0,
            cap_cents: 2500,
            pct: 0,
            persona_handle: null,
            counts: { conversations: 0, songs: 0, memories: 0 },
          }),
          text: async () => '',
        };
      }
      if (url.includes('/api/metrics/public')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ sample_count: 0, p50_ms: null, p95_ms: null }),
          text: async () => '',
        };
      }
      throw new Error(`Unexpected fetch to ${url}`);
    }) as unknown as typeof fetch;

    render(<DashboardPage />);

    await waitFor(() => {
      expect(screen.getByText(/No Digital Twin Yet/i)).toBeInTheDocument();
    });

    const calledUrls = (global.fetch as jest.Mock).mock.calls.map(([u]) => String(u));
    expect(calledUrls.some((u) => u.includes('/api/personas/ada'))).toBe(false);
  });

  it('renders unavailable budget state and dashes when /api/metrics/budget fails', async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/metrics/budget')) {
        return {
          ok: false,
          status: 500,
          json: async () => ({}),
          text: async () => 'Internal Server Error',
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ sample_count: 0, p50_ms: null, p95_ms: null }),
        text: async () => '',
      };
    }) as unknown as typeof fetch;

    render(<DashboardPage />);

    await waitFor(() => {
      expect(screen.getByTestId('budget-meter')).toHaveAttribute('data-state', 'unavailable');
    });
    expect(screen.queryByText(/NOMINAL/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/\$0\.00/)).not.toBeInTheDocument();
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
    expect(options.headers.Authorization).toBe('Bearer auth-test-jwt-123');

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
