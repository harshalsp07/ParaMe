import { test, expect, type Page } from '@playwright/test';

const MOCK_PERSONA = {
  id: '00000000-0000-0000-0000-000000000001',
  handle: 'harshal',
  display_name: 'Harshal',
  bio: 'Building real-time digital twins and developer tools.',
  system_prompt: 'You are Harshal.',
  avatar_glb_url: 'https://models.readyplayer.me/mock-harshal.glb',
  voice_config: {},
  traits: {},
  is_public: true,
};

const MOCK_AVATAR_META = {
  active: null,
  fallback_glb_url: 'https://models.readyplayer.me/mock-harshal.glb',
  versions_count: 0,
};

const MOCK_SSE_BODY = [
  'event: mood',
  'data: {"mood":"warm","intensity":0.75}',
  '',
  'event: token',
  'data: {"t":"Hey! "}',
  '',
  'event: token',
  'data: {"t":"Streaming from the mocked SSE endpoint."}',
  '',
  'event: done',
  'data: {"session_id":"pw-session-1"}',
  '',
].join('\n');

function isBannedCoolHue(color: string): boolean {
  const match = color.match(/rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)(?:,\s*([0-9.]+))?\s*\)/i);
  if (!match) {
    return false;
  }
  const r = Number(match[1]);
  const g = Number(match[2]);
  const b = Number(match[3]);
  const a = match[4] === undefined ? 1 : Number(match[4]);
  if (a < 0.05) {
    return false;
  }

  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const delta = max - min;
  if (delta === 0) {
    return false;
  }
  const saturation = delta / max;
  if (saturation < 0.25 || max < 80) {
    return false;
  }

  let hue = 0;
  if (max === r) {
    hue = ((g - b) / delta) % 6;
  } else if (max === g) {
    hue = (b - r) / delta + 2;
  } else {
    hue = (r - g) / delta + 4;
  }
  hue = (hue * 60 + 360) % 360;

  // Reject cyan/blue/indigo/violet/purple band (~175 deg to 315 deg).
  return hue >= 175 && hue <= 315;
}

async function collectBannedAccentViolations(page: Page): Promise<string[]> {
  const samples = await page.evaluate(() => {
    const selectors = [
      'header',
      'nav',
      'button',
      'a',
      '[role="status"]',
      '[data-accent]',
    ];
    const nodes = Array.from(document.querySelectorAll(selectors.join(',')));
    const results: Array<{ tag: string; text: string; prop: string; value: string }> = [];
    for (const el of nodes.slice(0, 120)) {
      const style = window.getComputedStyle(el);
      const label = (el.textContent || '').trim().slice(0, 32);
      for (const prop of ['color', 'backgroundColor', 'borderTopColor', 'outlineColor'] as const) {
        results.push({
          tag: el.tagName.toLowerCase(),
          text: label,
          prop,
          value: style[prop],
        });
      }
    }
    return results;
  });

  return samples
    .filter((entry) => isBannedCoolHue(entry.value))
    .map((entry) => `${entry.tag}("${entry.text}") ${entry.prop}=${entry.value}`);
}

async function mockHomepageApis(page: Page): Promise<void> {
  await page.route('https://api.harshalsp.com/**', async (route) => {
    const url = route.request().url();
    if (url.includes('/api/metrics/public')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ sample_count: 0, p50_ms: null, p95_ms: null }),
      });
      return;
    }
    if (url.includes('/api/songs')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ songs: [], count: 0 }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({}),
    });
  });

  // Fallback Clerk publishable key points at a placeholder domain in offline CI.
  await page.route('https://*.clerk.*/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/javascript',
      body: '',
    });
  });
  await page.route('https://clerk.hero.dev/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/javascript',
      body: '',
    });
  });
}

async function mockTwinApis(page: Page): Promise<void> {
  await mockHomepageApis(page);

  await page.route('**/api/personas/harshal', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(MOCK_PERSONA),
    });
  });

  await page.route('**/api/avatars/harshal', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(MOCK_AVATAR_META),
    });
  });

  await page.route('**/api/voice/warm', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ tier: 't1', warming: false }),
    });
  });

  await page.route('**/api/memories*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ memories: [], count: 0 }),
    });
  });

  await page.route('**/api/songs*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ songs: [], count: 0 }),
    });
  });

  await page.route('**/api/twin/chat/stream', async (route) => {
    await route.fulfill({
      status: 200,
      headers: {
        'Content-Type': 'text/event-stream; charset=utf-8',
        'Cache-Control': 'no-cache',
      },
      body: MOCK_SSE_BODY,
    });
  });

  await page.route('https://models.readyplayer.me/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'model/gltf-binary',
      body: Buffer.alloc(0),
    });
  });
}

test('homepage smoke: renders ParaMe with no console errors or banned accents', async ({ page }) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];

  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      consoleErrors.push(msg.text());
    }
  });
  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });

  await mockHomepageApis(page);
  await page.goto('/');
  await expect(page.locator('text=ParaMe').first()).toBeVisible();
  await expect(page.locator('a[href="/u/harshal"]').first()).toBeVisible();

  const violations = await collectBannedAccentViolations(page);
  expect(violations).toEqual([]);
  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});

test('/u/harshal smoke: AI disclosure, Dock controls, mocked Type SSE stream, CALIPER colors', async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];

  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      consoleErrors.push(msg.text());
    }
  });
  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });

  await mockTwinApis(page);
  await page.goto('/u/harshal');

  // Persistent AI disclosure badge
  await expect(page.getByText('AI TWIN', { exact: true })).toBeVisible();

  // Dock buttons are visible and interactive
  const dock = page.getByRole('navigation', { name: 'Twin controls' });
  await expect(dock).toBeVisible();

  const talkBtn = dock.getByRole('button', { name: 'Talk' });
  const typeBtn = dock.getByRole('button', { name: 'Type' });
  const singBtn = dock.getByRole('button', { name: 'Sing' });
  const memoriesBtn = dock.getByRole('button', { name: 'Memories' });

  await expect(talkBtn).toBeVisible();
  await expect(typeBtn).toBeVisible();
  await expect(singBtn).toBeVisible();
  await expect(memoriesBtn).toBeVisible();

  // Cycle Sing -> Memories -> Type panels
  await singBtn.click();
  await expect(singBtn).toHaveAttribute('aria-pressed', 'true');

  await memoriesBtn.click();
  await expect(memoriesBtn).toHaveAttribute('aria-pressed', 'true');

  await typeBtn.click();
  await expect(typeBtn).toHaveAttribute('aria-pressed', 'true');

  // Submit a message and verify mocked SSE stream renders
  const chatInput = page.getByPlaceholder(/Ask .* anything/i);
  await expect(chatInput).toBeVisible();
  await chatInput.fill('Hello from Playwright');
  await page.getByRole('button', { name: 'Send message' }).click();

  await expect(
    page.getByLabel('Chat with twin').getByText('Hey! Streaming from the mocked SSE endpoint.')
  ).toBeVisible();

  // Anti-blue/violet/purple/cyan computed accent check
  const violations = await collectBannedAccentViolations(page);
  expect(violations).toEqual([]);
  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});
