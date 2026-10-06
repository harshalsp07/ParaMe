const BLOCKED_PROP_KEYS = new Set([
  'email',
  'name',
  'phone',
  'message',
  'transcript',
  'text',
  'prompt',
  'token',
  'authorization',
]);

export function isDoNotTrackEnabled(nav?: { doNotTrack?: string | null }): boolean {
  const source = nav ?? (typeof navigator !== 'undefined' ? navigator : undefined);
  if (!source) {
    return false;
  }
  return source.doNotTrack === '1' || source.doNotTrack === 'yes';
}

export function sanitizeEventProps(
  props: Record<string, unknown> = {}
): Record<string, unknown> {
  const clean: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(props)) {
    if (BLOCKED_PROP_KEYS.has(key.toLowerCase())) {
      continue;
    }
    if (typeof value === 'string' && value.length > 200) {
      continue;
    }
    clean[key] = value;
  }
  return clean;
}

export function trackTwinEvent(
  eventName: string,
  props: Record<string, unknown> = {}
): void {
  if (typeof window === 'undefined' || isDoNotTrackEnabled()) {
    return;
  }
  const key = process.env.NEXT_PUBLIC_POSTHOG_KEY?.trim();
  if (!key) {
    return;
  }
  const host = (
    process.env.NEXT_PUBLIC_POSTHOG_HOST?.trim() || 'https://us.i.posthog.com'
  ).replace(/\/+$/, '');
  const payload = {
    api_key: key,
    event: eventName,
    properties: {
      ...sanitizeEventProps(props),
      $current_url: window.location.pathname,
    },
  };
  try {
    const body = JSON.stringify(payload);
    if (navigator.sendBeacon) {
      navigator.sendBeacon(`${host}/capture/`, new Blob([body], { type: 'application/json' }));
    } else {
      void fetch(`${host}/capture/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body,
        keepalive: true,
      }).catch(() => {});
    }
  } catch {
    // Telemetry must never interrupt user flows.
  }
}
