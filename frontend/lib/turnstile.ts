/**
 * Lightweight lazy-loaded Cloudflare Turnstile helper (zero npm dependencies).
 *
 * Uses `appearance: "interaction-only"` and `execution: "render"` so real
 * visitors see zero chrome unless Cloudflare asks for an interactive check,
 * avoids the async render()+execute() race, and gives humans enough time to
 * finish interactive checks instead of failing prematurely with HTTP 403.
 */

const TURNSTILE_SCRIPT_ID = 'cf-turnstile-api-script';
const TURNSTILE_SCRIPT_SRC =
  'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
const SCRIPT_TIMEOUT_MS = 15_000;
const CHALLENGE_TIMEOUT_MS = 45_000;

export const TURNSTILE_CLIENT_ERROR_MESSAGE =
  'Bot verification did not complete. Please allow challenges.cloudflare.com (or pause ad/privacy blockers for this site) and try again.';

interface TurnstileRenderOptions {
  sitekey: string;
  action?: string;
  theme?: 'light' | 'dark' | 'auto';
  appearance?: 'always' | 'execute' | 'interaction-only';
  execution?: 'render' | 'execute';
  size?: 'normal' | 'flexible' | 'compact';
  retry?: 'auto' | 'never';
  'retry-interval'?: number;
  callback?: (token: string) => void;
  'error-callback'?: (errorCode?: string) => boolean | void;
  'expired-callback'?: () => void;
  'timeout-callback'?: () => void;
}

interface TurnstileGlobal {
  render: (container: HTMLElement, options: TurnstileRenderOptions) => string;
  execute?: (widgetId: string) => void;
  reset: (widgetId: string) => void;
  remove: (widgetId: string) => void;
}

declare global {
  interface Window {
    turnstile?: TurnstileGlobal;
  }
}

let scriptPromise: Promise<TurnstileGlobal | null> | null = null;
let queueTail: Promise<unknown> = Promise.resolve();

export function getTurnstileSiteKey(): string {
  return (process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY || '').trim();
}

function getPreferredTheme(): 'light' | 'dark' | 'auto' {
  if (typeof document === 'undefined') return 'auto';
  const theme = document.documentElement.dataset.theme;
  if (theme === 'light' || theme === 'dark') return theme;
  return 'auto';
}

function loadTurnstileScript(): Promise<TurnstileGlobal | null> {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return Promise.resolve(null);
  }
  if (window.turnstile) {
    return Promise.resolve(window.turnstile);
  }
  if (scriptPromise) {
    return scriptPromise;
  }

  scriptPromise = new Promise<TurnstileGlobal | null>((resolve) => {
    const existing = document.getElementById(
      TURNSTILE_SCRIPT_ID
    ) as HTMLScriptElement | null;

    const finish = () => resolve(window.turnstile ?? null);
    const fail = () => {
      scriptPromise = null;
      resolve(null);
    };

    const timer = window.setTimeout(fail, SCRIPT_TIMEOUT_MS);
    const onLoad = () => {
      window.clearTimeout(timer);
      finish();
    };
    const onError = () => {
      window.clearTimeout(timer);
      fail();
    };

    if (existing) {
      if (window.turnstile) {
        window.clearTimeout(timer);
        finish();
        return;
      }
      existing.addEventListener('load', onLoad, { once: true });
      existing.addEventListener('error', onError, { once: true });
      return;
    }

    const script = document.createElement('script');
    script.id = TURNSTILE_SCRIPT_ID;
    script.src = TURNSTILE_SCRIPT_SRC;
    script.async = true;
    script.defer = true;
    script.addEventListener('load', onLoad, { once: true });
    script.addEventListener('error', onError, { once: true });
    document.head.appendChild(script);
  });

  return scriptPromise;
}

function ensureContainer(): HTMLElement {
  const existing = document.getElementById('parame-turnstile-slot');
  if (existing) return existing;
  const slot = document.createElement('div');
  slot.id = 'parame-turnstile-slot';
  slot.setAttribute('aria-live', 'polite');
  slot.style.position = 'fixed';
  slot.style.right = '16px';
  slot.style.bottom = '16px';
  slot.style.zIndex = '70';
  document.body.appendChild(slot);
  return slot;
}

async function executeTurnstileOnce(action: string): Promise<string | null> {
  const sitekey = getTurnstileSiteKey();
  if (!sitekey || typeof window === 'undefined' || typeof document === 'undefined') {
    return null;
  }

  const turnstile = await loadTurnstileScript();
  if (!turnstile) {
    console.warn('[Turnstile] api.js failed to load or timed out');
    return null;
  }

  const container = ensureContainer();
  let widgetId: string | null = null;

  return new Promise<string | null>((resolve) => {
    let settled = false;
    const done = (token: string | null) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timer);
      if (widgetId) {
        try {
          turnstile.remove(widgetId);
        } catch {
          // Ignore cleanup errors if Cloudflare already detached the node.
        }
      }
      resolve(token);
    };

    const timer = window.setTimeout(() => {
      console.warn(`[Turnstile] challenge timed out after ${CHALLENGE_TIMEOUT_MS}ms (action=${action})`);
      done(null);
    }, CHALLENGE_TIMEOUT_MS);

    try {
      widgetId = turnstile.render(container, {
        sitekey,
        action,
        theme: getPreferredTheme(),
        appearance: 'interaction-only',
        execution: 'render',
        size: 'normal',
        retry: 'auto',
        'retry-interval': 1500,
        callback: (token) => done(token || null),
        'error-callback': (errorCode) => {
          console.warn(`[Turnstile] error-callback code=${errorCode ?? 'unknown'} action=${action}`);
          done(null);
          return true;
        },
        'expired-callback': () => {
          console.warn(`[Turnstile] token expired (action=${action})`);
          done(null);
        },
        'timeout-callback': () => {
          console.warn(`[Turnstile] widget timeout-callback (action=${action})`);
          done(null);
        },
      });
    } catch (err) {
      console.warn('[Turnstile] render threw', err);
      done(null);
    }
  });
}

/**
 * Request a fresh single-use Turnstile token for a protected backend action.
 * Returns `null` cleanly during SSR/tests or when `NEXT_PUBLIC_TURNSTILE_SITE_KEY` is unset.
 */
export function getTurnstileToken(action: string): Promise<string | null> {
  if (!getTurnstileSiteKey() || typeof window === 'undefined') {
    return Promise.resolve(null);
  }
  const run = () => executeTurnstileOnce(action);
  const next = queueTail.then(run, run);
  queueTail = next.then(
    () => undefined,
    () => undefined
  );
  return next;
}
