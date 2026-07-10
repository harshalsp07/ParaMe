/**
 * Returning-visitor helpers for the signed `parame_vid` cookie and
 * once-per-session welcome notice on `/u/[username]`.
 *
 * The backend issues `parame_vid` as an HttpOnly HMAC-signed cookie
 * (`<32-hex-id>.<64-hex-sig>`), so SSR reads cookie presence via
 * `next/headers` while client code tracks whether the greeting has already
 * been shown in this browser session.
 */

export const VISITOR_COOKIE_NAME = 'parame_vid';
export const RETURNING_VISITOR_GREETING =
  'Back again — want to pick up where we left off?';

const VISITOR_COOKIE_FORMAT = /^[0-9a-f]{32}\.[0-9a-f]{64}$/i;

function seenStorageKey(username: string): string {
  return `parame:visited:${username.trim().toLowerCase()}`;
}

function greetedStorageKey(username: string): string {
  return `parame:greeted:${username.trim().toLowerCase()}`;
}

export function isValidVisitorCookieFormat(value: string | null | undefined): boolean {
  if (!value) {
    return false;
  }
  return VISITOR_COOKIE_FORMAT.test(value.trim());
}

export function hasVisitedBefore(
  username: string,
  hasSignedVisitorCookie = false
): boolean {
  if (hasSignedVisitorCookie) {
    return true;
  }
  if (typeof window === 'undefined') {
    return false;
  }
  try {
    return window.localStorage.getItem(seenStorageKey(username)) === '1';
  } catch {
    return false;
  }
}

export function markVisitorSeen(username: string): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.setItem(seenStorageKey(username), '1');
  } catch {
    // Ignore storage quota or private-mode errors.
  }
}

export function shouldShowReturningGreeting(
  username: string,
  hasSignedVisitorCookie = false
): boolean {
  if (!hasVisitedBefore(username, hasSignedVisitorCookie)) {
    return false;
  }
  if (typeof window === 'undefined') {
    return hasSignedVisitorCookie;
  }
  try {
    return window.sessionStorage.getItem(greetedStorageKey(username)) !== '1';
  } catch {
    return true;
  }
}

export function markReturningGreetingShown(username: string): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.sessionStorage.setItem(greetedStorageKey(username), '1');
  } catch {
    // Ignore storage errors.
  }
}
