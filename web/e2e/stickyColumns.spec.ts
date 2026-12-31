import type { Locator } from '@playwright/test';
import { PRINT_GOV_DOC, PRINT_MANIFEST } from './fixtures';
import { test, expect } from './browser';

// Keep table tests independent of the lazy chart above the roles table.
test.beforeEach(async ({ page }) => {
  const org = PRINT_MANIFEST.orgs['hiero-ledger'];
  await page.route('**/data/api/v1/manifest.json', (route) =>
    route.fulfill({
      json: {
        ...PRINT_MANIFEST,
        orgs: {
          ...PRINT_MANIFEST.orgs,
          'hiero-ledger': {
            ...org,
            chart_sections: org.chart_sections.filter((section) => section.id !== 'pipeline'),
          },
        },
      },
    }),
  );
});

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
        // Computed color-mix results may use color(srgb ...), not rgb(...).
        const context = document.createElement('canvas').getContext('2d')!;
        const opaque = (cell: Element | null | undefined) => {
          if (!cell) return false;
          context.clearRect(0, 0, 1, 1);
          context.fillStyle = 'transparent';
          context.fillStyle = getComputedStyle(cell).backgroundColor;
          context.fillRect(0, 0, 1, 1);
          return context.getImageData(0, 0, 1, 1).data[3] === 255;
        };
        return {
          scrollLeft: element.scrollLeft,
          scrollTop: element.scrollTop,
          overflow: element.scrollWidth - element.clientWidth,
          headerPinned: Math.abs(headerBounds.left - left) <= 1,
          headerAtTop: Math.abs(headerBounds.top - bounds.top - element.clientTop) <= 1,
          headerOpaque: opaque(head),
          rowOpaque: opaque(first),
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
    expect(scrolled.headerOpaque).toBe(true);
    expect(scrolled.rowOpaque).toBe(true);
    await header.getByRole('button', { name: 'repository', exact: true }).click();
    await expect(header).toHaveAttribute('aria-sort', 'ascending');

    await section.getByRole('textbox', { name: 'Filter rows' }).fill('repo-001');
    await expect(scroller.locator('tbody tr[data-index]')).toHaveCount(1);
    await expect(scroller.getByRole('cell', { name: 'repo-001', exact: true })).toBeVisible();
    await page.emulateMedia({ media: 'print' });
    await expect(header).toHaveCSS('position', 'static');
    await expect(scroller.locator('tbody td').first()).toHaveCSS('position', 'static');
    await expect(scroller.locator('tbody td').first()).toHaveCSS('box-shadow', 'none');
    await expect(scroller).toHaveCSS('scroll-padding-left', '0px');
  });
}

// Compare the opaque pinned cell with the actual row tint painted over the
// card, avoiding assumptions about browser-specific CSS color serialization.
function rowColors(row: Locator) {
  return row.evaluate((element) => {
    const first = element.querySelector('td')!;
    const firstStyle = getComputedStyle(first);
    const rowStyle = getComputedStyle(element);
    const context = document.createElement('canvas').getContext('2d')!;
    const pixel = (color: string, background?: string) => {
      context.clearRect(0, 0, 1, 1);
      if (background) {
        context.fillStyle = background;
        context.fillRect(0, 0, 1, 1);
      }
      context.fillStyle = color;
      context.fillRect(0, 0, 1, 1);
      return Array.from(context.getImageData(0, 0, 1, 1).data);
    };
    const expected = pixel(rowStyle.backgroundColor, rowStyle.getPropertyValue('--surface'));
    const actual = pixel(firstStyle.backgroundColor);
    return {
      actual,
      matchesRow:
        actual[3] === 255 && actual.every((value, index) => Math.abs(value - expected[index]) <= 2),
      hovered: element.matches(':hover'),
      divider: firstStyle.boxShadow.includes('inset'),
    };
  });
}

for (const colorScheme of ['light', 'dark'] as const) {
  for (const wide of [false, true]) {
    test(`pinned cell preserves zebra, hover and dividers in ${colorScheme} mode (${wide ? 'wide' : 'narrow'} table)`, async ({
      page,
    }) => {
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.emulateMedia({
        colorScheme,
        reducedMotion: 'reduce',
      });
      await page.route('**/data/api/v1/hiero-ledger/roles.json', (route) =>
        route.fulfill({
          json: {
            ...wideDoc,
            columns: wide ? wideDoc.columns : wideDoc.columns.slice(0, 2),
            rows: wideDoc.rows.slice(0, 4),
            row_count: 4,
          },
        }),
      );
      await page.goto('./#tab=Governance');
      const scroller = page.locator('#roles [data-slot="table-container"]');
      const rows = scroller.locator('tbody tr[data-index]');
      await expect(rows).toHaveCount(4);
      // Font loading can change table overflow while parallel workers are building pages.
      await page.evaluate(async () => {
        await document.fonts.ready;
      });
      await scroller.scrollIntoViewIfNeeded();
      await scroller.evaluate((element) => {
        element.scrollLeft = element.scrollWidth;
      });
      await expect.poll(() => scroller.evaluate((element) => element.scrollLeft > 0)).toBe(wide);
      await page.mouse.move(0, 0);
      const even = rows.nth(1);
      await expect
        .poll(() => rowColors(rows.first()))
        .toMatchObject({ matchesRow: true, divider: true });
      await expect
        .poll(() => rowColors(even))
        .toMatchObject({ matchesRow: true, hovered: false, divider: true });
      const plainColor = (await rowColors(rows.first())).actual;
      const stripedColor = (await rowColors(even)).actual;
      expect(stripedColor).not.toEqual(plainColor);
      await expect.poll(() => rowColors(rows.last())).toMatchObject({ divider: false });
      const pinned = even.locator('td').first();
      await expect
        .poll(async () => {
          await page.mouse.move(0, 0);

          const point = await pinned.evaluate((cell) => {
            const rect = cell.getBoundingClientRect();
            const x = rect.left + rect.width / 2;
            const y = rect.top + rect.height / 2;
            return {
              x,
              y,
              hit: cell.contains(document.elementFromPoint(x, y)),
            };
          });

          if (point.hit) {
            await page.mouse.move(point.x, point.y);
          }

          await page.evaluate(
            () => new Promise<void>((resolve) => requestAnimationFrame(() => resolve())),
          );

          const colors = await rowColors(even);

          return {
            ...colors,
            hit: point.hit,
            changed: colors.actual.some((value, index) => value !== stripedColor[index]),
          };
        })
        .toMatchObject({
          hit: true,
          hovered: true,
          matchesRow: true,
          changed: true,
        });
      // Moving away restores the zebra stripe, including on the pinned cell.
      await page.mouse.move(0, 0);
      await expect
        .poll(() => rowColors(even))
        .toMatchObject({ matchesRow: true, actual: stripedColor });
    });
  }
}

test('keyboard focus stays outside the pinned column, even for long repository names', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.route('**/data/api/v1/hiero-ledger/roles.json', (route) =>
    route.fulfill({
      json: {
        ...wideDoc,
        rows: wideDoc.rows.map((row, index) =>
          index === 0
            ? {
                ...row,
                repo: 'hiero-ledger/a-very-long-repository-name-for-focus-testing',
              }
            : row,
        ),
      },
    }),
  );
  await page.goto('./#tab=Governance');
  const section = page.locator('#roles');
  const scroller = section.locator('[data-slot="table-container"]');
  const header = scroller.locator('thead th').first();
  await expect(header).toBeVisible();
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
  await scroller.scrollIntoViewIfNeeded();
  const dimensions = () =>
    scroller.evaluate((element) => ({
      width: element.querySelector('thead th')!.getBoundingClientRect().width,
      padding: parseFloat(getComputedStyle(element).scrollPaddingLeft),
    }));
  // Prove this fixture exceeds the fixed 192px proposed in the review.
  await expect
    .poll(async () => {
      const { width, padding } = await dimensions();
      return width > 192 && padding >= width + 2 && padding < width + 3;
    })
    .toBe(true);
  const wideWidth = (await dimensions()).width;
  const buttons = scroller.locator('thead th').getByRole('button');
  await expect(buttons).toHaveCount(10);
  await scroller.evaluate((element) => {
    element.scrollLeft = element.scrollWidth;
  });
  await buttons.last().focus();
  const expectVisibleFocus = async (index: number) => {
    await expect(buttons.nth(index)).toBeFocused();
    // Keyboard navigation must reveal the entire button and its hit target,
    // not merely place it inside the scroll container behind the pinned cell.
    await expect
      .poll(() =>
        scroller.evaluate((element) => {
          const pinned = element.querySelector('thead th')!.getBoundingClientRect();
          const focused = document.activeElement!;
          const rect = focused.getBoundingClientRect();
          const right =
            element.getBoundingClientRect().left + element.clientLeft + element.clientWidth;
          const hit = document.elementFromPoint(
            rect.left + rect.width / 2,
            rect.top + rect.height / 2,
          );
          return {
            clearOfPinned: rect.left >= pinned.right - 1,
            insideRightEdge: rect.right <= right + 1,
            hitTarget: focused.contains(hit),
            focused: focused.textContent,
            focusedLeft: rect.left,
            focusedRight: rect.right,
            pinnedRight: pinned.right,
            containerRight: right,
            scrollLeft: element.scrollLeft,
          };
        }),
      )
      .toMatchObject({ clearOfPinned: true, insideRightEdge: true, hitTarget: true });
  };
  for (let index = 8; index >= 1; index--) {
    await page.keyboard.press('Shift+Tab');
    await expectVisibleFocus(index);
  }
  for (let index = 2; index <= 9; index++) {
    await page.keyboard.press('Tab');
    await expectVisibleFocus(index);
  }
  // A filter changes the first column's intrinsic width; the observer must
  // keep scroll padding current rather than reserve the old long-name width.
  await section.getByRole('textbox', { name: 'Filter rows' }).fill('repo-002');
  await expect(scroller.locator('tbody tr[data-index]')).toHaveCount(1);
  await expect
    .poll(async () => {
      const { width, padding } = await dimensions();
      return width < wideWidth && padding >= width + 2 && padding < width + 3;
    })
    .toBe(true);
});
