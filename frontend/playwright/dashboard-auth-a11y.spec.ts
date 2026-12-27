import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

/**
 * Authenticated /dashboard/* layout, overflow, and axe-core WCAG 2.1 AA audit.
 *
 * Skips cleanly when E2E_AUTH_STORAGE_STATE is unset so unauthenticated PR runs
 * remain deterministic. Run against a seeded session with:
 *   E2E_AUTH_STORAGE_STATE=.auth/owner.json npx playwright test playwright/dashboard-auth-a11y.spec.ts
 */

const DASHBOARD_ROUTES = [
  '/dashboard',
  '/dashboard/billing',
  '/dashboard/face',
  '/dashboard/interview',
  '/dashboard/memories',
  '/dashboard/onboarding',
  '/dashboard/privacy',
  '/dashboard/questions',
  '/dashboard/songs',
  '/dashboard/voice',
] as const;

const VIEWPORTS = [
  { name: 'mobile', width: 390, height: 844 },
  { name: 'desktop', width: 1440, height: 900 },
] as const;

const authState = process.env.E2E_AUTH_STORAGE_STATE?.trim();

test.describe('authenticated /dashboard/* responsive & axe-core audit', () => {
  test.skip(!authState, 'Set E2E_AUTH_STORAGE_STATE to run authenticated dashboard audits.');
  test.use(authState ? { storageState: authState } : {});

  for (const vp of VIEWPORTS) {
    for (const route of DASHBOARD_ROUTES) {
      test(`${route} passes layout + zero critical/serious axe violations (${vp.name})`, async ({
        page,
      }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        const consoleErrors: string[] = [];
        page.on('console', (msg) => {
          if (msg.type() === 'error') {
            consoleErrors.push(msg.text());
          }
        });

        await page.goto(route, { waitUntil: 'networkidle' });
        await expect(page.locator('body')).toBeVisible();

        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth
        );
        expect(overflow, `horizontal overflow on ${route} at ${vp.width}px`).toBeLessThanOrEqual(1);

        const results = await new AxeBuilder({ page })
          .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
          .analyze();
        const blocking = results.violations.filter(
          (v) => v.impact === 'critical' || v.impact === 'serious'
        );
        expect(
          blocking,
          `axe blocking violations on ${route} (${vp.name}): ${blocking
            .map((v) => `${v.id} (${v.impact}): ${v.help}`)
            .join('; ')}`
        ).toEqual([]);
        expect(consoleErrors, `console errors on ${route}`).toEqual([]);
      });
    }
  }
});
