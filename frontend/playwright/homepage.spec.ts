import { test, expect } from '@playwright/test';

test('homepage loads with brand name', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('text=ParaMe')).toBeVisible();
});

test('nav links exist', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('link', { name: 'Talk to Harshal' }).first()).toBeVisible();
});

test('dashboard redirects unauthenticated users', async ({ page }) => {
  await page.goto('/dashboard');
  await expect(page).toHaveURL(/\/sign-in/);
});
