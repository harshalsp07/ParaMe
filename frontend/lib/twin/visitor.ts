/**
 * Client-side returning-visitor helpers for `/u/[username]`.
 *
 * The backend's `parame_vid` cookie is issued as `HttpOnly; SameSite=Lax` on
 * the API origin and is used by backend rate-limiting/caching — it is not
 * readable by browser scripts or guaranteed to be sent on cross-origin SSR
 * requests. For the non-security "welcome back" banner, we track prior visits
 * locally per handle in `localStorage` and suppress repeat banners within the
 * same tab session via `sessionStorage`.
 */

export const RETURNING_VISITOR_GREETING =
  'Back again — want to pick up where we left off?';

function seenStorageKey(username: string): string {
  return `parame:visited:${username.trim().toLowerCase()}`;
}

function greetedStorageKey(username: string): string {
  return `parame:greeted:${username.trim().toLowerCase()}`;
}

export function hasVisitedBefore(username: string): boolean {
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

export function shouldShowReturningGreeting(username: string): boolean {
  if (!hasVisitedBefore(username)) {
    return false;
  }
  if (typeof window === 'undefined') {
    return false;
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
