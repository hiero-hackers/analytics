import type { Locator } from '@playwright/test';
import type { SectionDoc, Manifest } from '../src/api';
import { PRINT_MANIFEST } from './fixtures';
import { test, expect } from './browser';

async function scrollDown(scroller: Locator) {
  await scroller.evaluate((element) => {
    element.scrollTop = 300;
  });
  await expect.poll(() => scroller.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
}

async function expectTop(scroller: Locator) {
  await expect.poll(() => scroller.evaluate((element) => element.scrollTop)).toBe(0);
}

test('repository table resets scrolling on sorting and filtering', async ({ page }) => {
  const doc: SectionDoc = {
    id: 'prwaitsrepo',
    title: 'PR responsiveness by repository',
    description: 'Repository responsiveness.',
    group: 'Responsiveness',
    macro: 'Contributors',
    source: 'pr_waits_repo.csv',
    columns: [{ key: 'repo', label: 'Repo' }],
    rows: Array.from({ length: 43 }, (_, index) => ({
      repo:
        index < 30
          ? `hiero-ledger/hiero-${String(index + 1).padStart(2, '0')}`
          : `other-org/repo-${index + 1}`,
    })),
    row_count: 43,
  };

  const org = PRINT_MANIFEST.orgs['hiero-ledger'];
  const manifest: Manifest = {
    ...PRINT_MANIFEST,
    orgs: {
      ...PRINT_MANIFEST.orgs,
      'hiero-ledger': {
        ...org,
        sections: [
          ...org.sections,
          {
            id: doc.id,
            title: doc.title,
            macro: 'Contributors',
            row_count: doc.row_count,
            path: 'hiero-ledger/prwaitsrepo.json',
          },
        ],
      },
    },
  };

  await page.route('**/manifest.json', (route) => route.fulfill({ json: manifest }));
  await page.route('**/prwaitsrepo.json', (route) => route.fulfill({ json: doc }));

  await page.goto('./#tab=Contributors');

  const section = page.locator('#prwaitsrepo');
  const scroller = section.locator('[data-slot="table-container"]');
  const filter = section.getByRole('textbox', { name: 'Filter rows' });

  await expect(section.locator('tbody tr')).toHaveCount(43);

  await scrollDown(scroller);
  await section.getByRole('button', { name: 'Repo', exact: true }).click();
  await expectTop(scroller);

  await filter.focus();
  await scrollDown(scroller);
  await filter.fill('hiero-ledger/hiero');
  await expect(section.locator('tbody tr')).toHaveCount(30);
  await expectTop(scroller);
  await expect(filter).toBeFocused();

  await scrollDown(scroller);
  await section.getByRole('button', { name: 'Clear filter', exact: true }).click();
  await expect(section.locator('tbody tr')).toHaveCount(43);
  await expectTop(scroller);
});

test('virtualized contributor table resets scrolling when sorting and filtering', async ({
  page,
}) => {
  await page.goto('./#tab=Contributors');

  const section = page.locator('#profiles');
  const scroller = section.locator('[data-slot="table-container"]');
  const filter = section.getByRole('textbox', { name: 'Filter rows' });
  const rows = section.locator('tbody tr[data-index]');

  await expect(section.getByRole('status')).toHaveText('620 rows');
  await expect.poll(() => rows.count()).toBeLessThan(620);

  await scrollDown(scroller);
  await section.getByRole('button', { name: 'contributor', exact: true }).click();
  await expectTop(scroller);

  await filter.focus();
  await scrollDown(scroller);
  await filter.fill('contributor-00');
  await expect(rows).toHaveCount(99);
  await expectTop(scroller);
  await expect(filter).toBeFocused();

  await scrollDown(scroller);
  await filter.fill('');
  await expectTop(scroller);
  await expect.poll(() => rows.count()).toBeLessThan(620);
  await expect(filter).toBeFocused();
});
