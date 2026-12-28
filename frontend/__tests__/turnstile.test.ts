/**
 * @jest-environment jsdom
 */
import { getTurnstileToken } from '@/lib/turnstile';

describe('turnstile helper', () => {
  const prevKey = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY;

  afterEach(() => {
    if (prevKey === undefined) {
      delete process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY;
    } else {
      process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY = prevKey;
    }
    delete window.turnstile;
    document.getElementById('parame-turnstile-slot')?.remove();
    jest.restoreAllMocks();
  });

  it('returns null cleanly when NEXT_PUBLIC_TURNSTILE_SITE_KEY is unset', async () => {
    delete process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY;
    await expect(getTurnstileToken('livekit_token')).resolves.toBeNull();
  });

  it('renders with execution=render and interaction-only and resolves token', async () => {
    process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY = '0x4AAAAAA_TEST_KEY_00000';
    const render = jest.fn(
      (_el: HTMLElement, opts: Parameters<NonNullable<typeof window.turnstile>['render']>[1]) => {
        expect(opts.execution).toBe('render');
        expect(opts.appearance).toBe('interaction-only');
        expect(opts.action).toBe('livekit_token');
        const cb = opts.callback!;
        setTimeout(() => cb('tok-123'), 0);
        return 'wid-1';
      }
    );
    const remove = jest.fn();
    window.turnstile = { render, reset: jest.fn(), remove };

    await expect(getTurnstileToken('livekit_token')).resolves.toBe('tok-123');
    expect(render).toHaveBeenCalledTimes(1);
    expect(remove).toHaveBeenCalledWith('wid-1');
  });

  it('logs Cloudflare error-callback code and returns null cleanly', async () => {
    process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY = '0x4AAAAAA_TEST_KEY_00000';
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
    const render = jest.fn(
      (_el: HTMLElement, opts: Parameters<NonNullable<typeof window.turnstile>['render']>[1]) => {
        const errCb = opts['error-callback']!;
        setTimeout(() => errCb('110200'), 0);
        return 'wid-2';
      }
    );
    window.turnstile = { render, reset: jest.fn(), remove: jest.fn() };

    await expect(getTurnstileToken('chat_stream')).resolves.toBeNull();
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('code=110200'));
  });
});
