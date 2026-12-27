/** @jest-environment jsdom */
import { TextDecoder, TextEncoder } from 'util';
import {
  MAX_OFFLINE_QUEUE,
  claimOfflineFlushLock,
  clearOfflineQueue,
  enqueueOfflineMessage,
  readOfflineQueue,
  releaseOfflineFlushLock,
  removeOfflineMessage,
  subscribeOfflineQueue,
  withOfflineFlushLock,
} from '@/lib/twin/offline-queue';
import { extractSogZipPreview } from '@/lib/twin/room-splat-loader';

if (typeof globalThis.TextEncoder === 'undefined') {
  globalThis.TextEncoder = TextEncoder as unknown as typeof globalThis.TextEncoder;
}
if (typeof globalThis.TextDecoder === 'undefined') {
  globalThis.TextDecoder = TextDecoder as unknown as typeof globalThis.TextDecoder;
}

function buildStoredZip(entries: Array<{ name: string; data: Uint8Array }>): Uint8Array {
  const encoder = new TextEncoder();
  const parts: Uint8Array[] = [];
  let total = 0;

  for (const entry of entries) {
    const nameBytes = encoder.encode(entry.name);
    const header = new Uint8Array(30 + nameBytes.byteLength);
    const view = new DataView(header.buffer);
    view.setUint32(0, 0x04034b50, true);
    view.setUint16(8, 0, true); // stored (no compression)
    view.setUint32(18, entry.data.byteLength, true);
    view.setUint32(22, entry.data.byteLength, true);
    view.setUint16(26, nameBytes.byteLength, true);
    header.set(nameBytes, 30);
    parts.push(header, entry.data);
    total += header.byteLength + entry.data.byteLength;
  }

  const out = new Uint8Array(total);
  let pos = 0;
  for (const p of parts) {
    out.set(p, pos);
    pos += p.byteLength;
  }
  return out;
}

describe('offline-queue and binary .sog ZIP preview extractor', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('persists, caps at 20, expires stale items (>24h), removes, and clears offline queue', () => {
    const t0 = 1_700_000_000_000;
    enqueueOfflineMessage('harshal', 'Old stale note', t0 - 25 * 60 * 60 * 1000);
    expect(readOfflineQueue('harshal', t0)).toHaveLength(0);

    for (let i = 0; i < 25; i += 1) {
      enqueueOfflineMessage('harshal', `Msg ${i}`, t0 + i);
    }
    const items = readOfflineQueue('harshal', t0 + 50);
    expect(items).toHaveLength(MAX_OFFLINE_QUEUE);
    expect(items[0].text).toBe('Msg 5');

    const afterRemove = removeOfflineMessage('harshal', items[0].id, t0 + 50);
    expect(afterRemove).toHaveLength(MAX_OFFLINE_QUEUE - 1);

    clearOfflineQueue('harshal');
    expect(readOfflineQueue('harshal', t0 + 50)).toHaveLength(0);
  });

  it('extracts preview.webp from stored binary .sog ZIP and rejects truncated archives', async () => {
    const fakeWebp = new Uint8Array([0x52, 0x49, 0x46, 0x46, 0x10, 0x00, 0x00, 0x00]);
    const zip = buildStoredZip([
      { name: 'meta.json', data: new TextEncoder().encode('{"version":2}') },
      { name: 'preview.webp', data: fakeWebp },
    ]);
    const preview = await extractSogZipPreview(zip);
    expect(preview).not.toBeNull();
    expect(preview?.filename).toBe('preview.webp');
    expect(preview?.mimeType).toBe('image/webp');
    expect(Array.from(preview!.bytes)).toEqual(Array.from(fakeWebp));

    // Non-ZIP returns null safely
    expect(await extractSogZipPreview(new Uint8Array([1, 2, 3, 4]))).toBeNull();

    // Truncated local entry header throws clean error
    const truncated = zip.slice(0, 42);
    await expect(extractSogZipPreview(truncated)).rejects.toThrow(/truncated/i);
  });

  it('prevents concurrent multi-tab double-flush via lease lock and broadcasts updates', () => {
    const t0 = 1_700_000_000_000;
    expect(claimOfflineFlushLock('harshal', 'tab_a', t0, 15_000)).toBe(true);
    // Second tab cannot steal an active lease.
    expect(claimOfflineFlushLock('harshal', 'tab_b', t0 + 1000, 15_000)).toBe(false);
    // Same tab may re-enter.
    expect(claimOfflineFlushLock('harshal', 'tab_a', t0 + 2000, 15_000)).toBe(true);
    // Wrong tab cannot release tab_a's lock.
    releaseOfflineFlushLock('harshal', 'tab_b');
    expect(claimOfflineFlushLock('harshal', 'tab_b', t0 + 3000, 15_000)).toBe(false);
    // After expiry of renewed lease (t0 + 2000 + 15_000), tab_b acquires cleanly.
    expect(claimOfflineFlushLock('harshal', 'tab_b', t0 + 17_001, 15_000)).toBe(true);
    releaseOfflineFlushLock('harshal', 'tab_b');
    expect(claimOfflineFlushLock('harshal', 'tab_a', t0 + 17_500, 15_000)).toBe(true);

    // StorageEvent sync fires subscription callback.
    const seen: string[][] = [];
    const unsubscribe = subscribeOfflineQueue('harshal', (items) => {
      seen.push(items.map((m) => m.text));
    });
    enqueueOfflineMessage('harshal', 'Cross-tab msg', Date.now());
    window.dispatchEvent(
      new StorageEvent('storage', { key: 'parame:offline-queue:harshal' })
    );
    expect(seen).toEqual([['Cross-tab msg']]);
    unsubscribe();
  });

  it('prefers navigator.locks when available and falls back to localStorage lease lock', async () => {
    const originalLocks = (navigator as Navigator & { locks?: unknown }).locks;
    const requested: Array<{ name: string; options: unknown }> = [];
    try {
      // Available Web Lock executes fn and returns its result.
      Object.defineProperty(navigator, 'locks', {
        configurable: true,
        value: {
          request: async (
            name: string,
            options: { ifAvailable?: boolean },
            cb: (lock: object | null) => Promise<unknown>
          ) => {
            requested.push({ name, options });
            return cb({ name });
          },
        },
      });
      const result = await withOfflineFlushLock('Harshal', 'tab_1', async () => 'flushed');
      expect(result).toEqual({ acquired: true, value: 'flushed' });
      expect(requested[0]).toEqual({
        name: 'parame:offline-queue-lock:harshal',
        options: { ifAvailable: true },
      });

      // Unavailable Web Lock (held by another tab) skips fn cleanly.
      Object.defineProperty(navigator, 'locks', {
        configurable: true,
        value: {
          request: async (
            _name: string,
            _options: { ifAvailable?: boolean },
            cb: (lock: object | null) => Promise<unknown>
          ) => cb(null),
        },
      });
      let ran = false;
      const busy = await withOfflineFlushLock('harshal', 'tab_2', async () => {
        ran = true;
        return 'nope';
      });
      expect(busy).toEqual({ acquired: false });
      expect(ran).toBe(false);

      // Missing navigator.locks falls back to localStorage lease lock cleanly.
      Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined });
      const fallbackOk = await withOfflineFlushLock('harshal', 'tab_3', async () => 42);
      expect(fallbackOk).toEqual({ acquired: true, value: 42 });
      // Lease released after completion so another tab acquires immediately.
      expect(claimOfflineFlushLock('harshal', 'tab_4')).toBe(true);
      releaseOfflineFlushLock('harshal', 'tab_4');
    } finally {
      Object.defineProperty(navigator, 'locks', {
        configurable: true,
        value: originalLocks,
      });
    }
  });
});
