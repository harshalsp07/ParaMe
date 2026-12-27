/**
 * Bounded localStorage-backed offline outbound chat queue with cross-tab sync
 * and per-handle flush locking so multiple open tabs never double-send messages.
 */

export interface QueuedChatMessage {
  id: string;
  text: string;
  queuedAtMs: number;
}

export const MAX_OFFLINE_QUEUE = 20;
const MAX_MESSAGE_AGE_MS = 24 * 60 * 60 * 1000;
const FLUSH_LOCK_TTL_MS = 15_000;
const QUEUE_CHANNEL_NAME = 'parame:offline-queue';

interface FlushLockPayload {
  ownerId: string;
  expiresAtMs: number;
}

export function offlineQueueKey(handle: string): string {
  const clean = handle.trim().toLowerCase() || 'twin';
  return `parame:offline-queue:${clean}`;
}

export function offlineFlushLockKey(handle: string): string {
  const clean = handle.trim().toLowerCase() || 'twin';
  return `parame:offline-queue-lock:${clean}`;
}

function broadcastQueueChange(handle: string): void {
  if (typeof window === 'undefined' || typeof BroadcastChannel === 'undefined') {
    return;
  }
  try {
    const channel = new BroadcastChannel(QUEUE_CHANNEL_NAME);
    channel.postMessage({ handle: handle.trim().toLowerCase() || 'twin', ts: Date.now() });
    channel.close();
  } catch {
    // Ignore BroadcastChannel errors in restricted browsers or sandboxes.
  }
}

export function subscribeOfflineQueue(
  handle: string,
  onChange: (items: QueuedChatMessage[]) => void
): () => void {
  if (typeof window === 'undefined') {
    return () => undefined;
  }
  const normalizedHandle = handle.trim().toLowerCase() || 'twin';
  const expectedKey = offlineQueueKey(normalizedHandle);
  const handleStorage = (ev: StorageEvent) => {
    if (ev.key === expectedKey || ev.key === null) {
      onChange(readOfflineQueue(normalizedHandle));
    }
  };
  window.addEventListener('storage', handleStorage);

  let channel: BroadcastChannel | null = null;
  if (typeof BroadcastChannel !== 'undefined') {
    try {
      channel = new BroadcastChannel(QUEUE_CHANNEL_NAME);
      channel.onmessage = (ev: MessageEvent<{ handle?: string }>) => {
        if (!ev.data?.handle || ev.data.handle === normalizedHandle) {
          onChange(readOfflineQueue(normalizedHandle));
        }
      };
    } catch {
      channel = null;
    }
  }

  return () => {
    window.removeEventListener('storage', handleStorage);
    try {
      channel?.close();
    } catch {
      // Ignore close errors.
    }
  };
}

export function claimOfflineFlushLock(
  handle: string,
  ownerId: string,
  nowMs: number = Date.now(),
  ttlMs: number = FLUSH_LOCK_TTL_MS
): boolean {
  if (typeof window === 'undefined') return true;
  const key = offlineFlushLockKey(handle);
  try {
    const raw = window.localStorage.getItem(key);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<FlushLockPayload>;
      if (
        typeof parsed.ownerId === 'string' &&
        parsed.ownerId !== ownerId &&
        typeof parsed.expiresAtMs === 'number' &&
        parsed.expiresAtMs > nowMs
      ) {
        return false;
      }
    }
    const next: FlushLockPayload = { ownerId, expiresAtMs: nowMs + Math.max(1000, ttlMs) };
    window.localStorage.setItem(key, JSON.stringify(next));
    // Re-read to reduce simultaneous-claim race across tabs sharing localStorage.
    const verifyRaw = window.localStorage.getItem(key);
    if (!verifyRaw) return false;
    const verify = JSON.parse(verifyRaw) as Partial<FlushLockPayload>;
    return verify.ownerId === ownerId;
  } catch {
    return true;
  }
}

export function releaseOfflineFlushLock(handle: string, ownerId: string): void {
  if (typeof window === 'undefined') return;
  const key = offlineFlushLockKey(handle);
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return;
    const parsed = JSON.parse(raw) as Partial<FlushLockPayload>;
    if (parsed.ownerId === ownerId) {
      window.localStorage.removeItem(key);
    }
  } catch {
    // Ignore storage errors.
  }
}

export type OfflineFlushLockResult<T> =
  | { acquired: true; value: T }
  | { acquired: false };

/**
 * Run an offline queue flush under Web Locks API (`navigator.locks`) when supported
 * so tabs never race on localStorage leases; cleanly falls back to the TTL lease lock.
 */
export async function withOfflineFlushLock<T>(
  handle: string,
  ownerId: string,
  fn: () => Promise<T>,
  ttlMs: number = FLUSH_LOCK_TTL_MS
): Promise<OfflineFlushLockResult<T>> {
  const lockName = offlineFlushLockKey(handle);
  const locksApi =
    typeof navigator !== 'undefined'
      ? (navigator as Navigator & {
          locks?: {
            request?: <R>(
              name: string,
              options: { ifAvailable?: boolean },
              callback: (lock: unknown | null) => Promise<R>
            ) => Promise<R>;
          };
        }).locks
      : undefined;

  if (typeof locksApi?.request === 'function') {
    return locksApi.request(lockName, { ifAvailable: true }, async (lock) => {
      if (!lock) {
        return { acquired: false } as const;
      }
      const value = await fn();
      return { acquired: true, value } as const;
    });
  }

  if (!claimOfflineFlushLock(handle, ownerId, Date.now(), ttlMs)) {
    return { acquired: false };
  }
  try {
    const value = await fn();
    return { acquired: true, value };
  } finally {
    releaseOfflineFlushLock(handle, ownerId);
  }
}

export function readOfflineQueue(handle: string, nowMs: number = Date.now()): QueuedChatMessage[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = window.localStorage.getItem(offlineQueueKey(handle));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (item): item is QueuedChatMessage =>
          Boolean(item) &&
          typeof item.id === 'string' &&
          typeof item.text === 'string' &&
          item.text.trim().length > 0 &&
          typeof item.queuedAtMs === 'number' &&
          nowMs - item.queuedAtMs <= MAX_MESSAGE_AGE_MS
      )
      .slice(-MAX_OFFLINE_QUEUE);
  } catch {
    return [];
  }
}

function writeOfflineQueue(handle: string, items: QueuedChatMessage[]): void {
  if (typeof window === 'undefined') return;
  try {
    const key = offlineQueueKey(handle);
    if (items.length === 0) {
      window.localStorage.removeItem(key);
    } else {
      window.localStorage.setItem(key, JSON.stringify(items.slice(-MAX_OFFLINE_QUEUE)));
    }
    broadcastQueueChange(handle);
  } catch {
    // Ignore storage quota or private-mode errors.
  }
}

export function enqueueOfflineMessage(
  handle: string,
  text: string,
  nowMs: number = Date.now()
): QueuedChatMessage[] {
  const clean = text.trim();
  if (!clean) return readOfflineQueue(handle, nowMs);
  const current = readOfflineQueue(handle, nowMs);
  const next: QueuedChatMessage[] = [
    ...current,
    {
      id: `q_${nowMs}_${Math.random().toString(36).slice(2, 8)}`,
      text: clean,
      queuedAtMs: nowMs,
    },
  ].slice(-MAX_OFFLINE_QUEUE);
  writeOfflineQueue(handle, next);
  return next;
}

export function removeOfflineMessage(
  handle: string,
  id: string,
  nowMs: number = Date.now()
): QueuedChatMessage[] {
  const next = readOfflineQueue(handle, nowMs).filter((m) => m.id !== id);
  writeOfflineQueue(handle, next);
  return next;
}

export function clearOfflineQueue(handle: string): void {
  writeOfflineQueue(handle, []);
}
