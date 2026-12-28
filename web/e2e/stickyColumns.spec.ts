import { PRINT_GOV_DOC } from './fixtures';
import { test, expect } from './browser';

// A wide repository table with enough rows to exercise the existing virtual window.
// Keep this fixture local: the print suite uses the original roles document.
const metrics = Array.from({ length: 9 }, (_, index) => ({
  key: `metric_${index}`,
  label: `Repository timing metric ${index + 1} (hours)`,
  format: 'number' as const,
}));
const wideDoc = {
  ...PRINT_GOV_DOC,
  columns: [{ key: 'repo', label: 'repository' }, ...metrics],
  rows: PRINT_GOV_DOC.rows.map((_, index) => ({
    repo: `repo-${String(index + 1).padStart(3, '0')}`,
    ...Object.fromEntries(metrics.map(({ key }, metric) => [key, index + metric])),
  })),
};

for (const { width, colorScheme } of [
  { width: 1280, colorScheme: 'light' },
  { width: 1280, colorScheme: 'dark' },
  { width: 390, colorScheme: 'light' },
] as const) {
  test(`first column stays visible at ${width}px in ${colorScheme} mode`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme });
    await page.route('**/data/api/v1/hiero-ledger/roles.json', (route) =>
      route.fulfill({ json: wideDoc }),
    );
    await page.goto('./#tab=Governance');

    const section = page.locator('#roles');
    const scroller = section.locator('[data-slot="table-container"]');
    const header = scroller.locator('thead th').first();
    await expect(header).toBeVisible();
    await expect(scroller.locator('tbody tr[data-index]').first()).toBeVisible();
    await scroller.scrollIntoViewIfNeeded();

    const observe = () =>
      scroller.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        const head = element.querySelector('thead th')!;
        const headerBounds = head.getBoundingClientRect();
        const row = [...element.querySelectorAll('tbody tr[data-index]')].find((candidate) => {
          const rect = candidate.getBoundingClientRect();
          return rect.top >= headerBounds.bottom && rect.bottom <= bounds.bottom;
        });
        const first = row?.querySelector('td');
        const last = row?.querySelector('td:last-child');
        const left = bounds.left + element.clientLeft;
        const hit = (cell: Element | null | undefined) => {
          if (!cell) return false;
          const rect = cell.getBoundingClientRect();
          return cell.contains(
            document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2),
          );
        };
        return {
          scrollLeft: element.scrollLeft,
          scrollTop: element.scrollTop,
          overflow: element.scrollWidth - element.clientWidth,
          headerPinned: Math.abs(headerBounds.left - left) <= 1,
          headerAtTop: Math.abs(headerBounds.top - bounds.top - element.clientTop) <= 1,
          headerColor: getComputedStyle(head).backgroundColor,
          rowColor: first ? getComputedStyle(first).backgroundColor : null,
          rowPinned: Boolean(first && Math.abs(first.getBoundingClientRect().left - left) <= 1),
          headerOnTop: hit(head),
          rowOnTop: hit(first),
          lastVisible: Boolean(
            last &&
            last.getBoundingClientRect().right <= left + element.clientWidth + 1 &&
            last.getBoundingClientRect().right > headerBounds.right,
          ),
        };
      });

    expect((await observe()).overflow).toBeGreaterThan(0);
    // Check actual geometry and hit testing, rather than the presence of CSS classes.
    await scroller.evaluate((element) => {
      element.scrollLeft = element.scrollWidth;
      element.scrollTop = 900;
    });
    await expect.poll(observe).toMatchObject({
      headerPinned: true,
      headerAtTop: true,
      rowPinned: true,
      headerOnTop: true,
      rowOnTop: true,
      lastVisible: true,
    });
    const scrolled = await observe();
    expect(scrolled.scrollLeft).toBeGreaterThan(0);
    expect(scrolled.scrollTop).toBeGreaterThan(0);
    // The pinned cells must be opaque in either palette.
    expect(scrolled.headerColor).toMatch(/^rgb\(/);
    expect(scrolled.rowColor).toMatch(/^rgb\(/);
    await header.getByRole('button', { name: 'repository', exact: true }).click();
    await expect(header).toHaveAttribute('aria-sort', 'ascending');

    await section.getByRole('textbox', { name: 'Filter rows' }).fill('repo-001');
    await expect(scroller.locator('tbody tr[data-index]')).toHaveCount(1);
    await expect(scroller.getByRole('cell', { name: 'repo-001', exact: true })).toBeVisible();
    await page.emulateMedia({ media: 'print' });
    await expect(header).toHaveCSS('position', 'static');
    await expect(scroller.locator('tbody td').first()).toHaveCSS('position', 'static');
  });
}
