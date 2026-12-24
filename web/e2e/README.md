# Browser verification

```sh
npm ci
npx playwright install chromium
npm run test:e2e
```

The suite builds the app, stages `dist` and the typed component-test API
fixtures under `.e2e/site`, then serves them at `/analytics/`. Every browser
request must remain on that local server, except the GitHub avatar images the
dashboard loads by design (see `web/README.md`), which `browser.ts` answers
locally with a placeholder pixel. No live API, credentials, Python pipeline, or
duplicate JSON fixtures are needed.

| Spec                 | Covers                                                                                        | Runs in CI                     |
| -------------------- | --------------------------------------------------------------------------------------------- | ------------------------------ |
| `smoke.spec.ts`      | The built app boots offline under `/analytics/` and its macro pages, charts and tables render | Yes (`npm run test:e2e:smoke`) |
| `print.spec.ts`      | Print layout of tables and charts, including pagination and row limits                        | No                             |
| `chartPrint.spec.ts` | Printing a single chart through the print preview, per paper size                             | No                             |
| `entities.spec.ts`   | Opening entity detail views and stepping through them with browser history                    | No                             |

The print cases derive larger tables, a
slideshow and its interactive chart datasets from the shared fixtures to exercise
virtualisation, wrapping, chart readiness and explicit row limits.

`npm run build` also typechecks these tests and their fixtures. Vitest is scoped
to `src` so the two runners do not collect each other's files. This follows the
shared-fixture staging approach agreed in issue #332; CI runs the smoke spec as a
job in the existing `test.yml` workflow.

For a local Firefox compatibility check:

```sh
npx playwright install firefox
npm run test:e2e:firefox
```

Chromium produces a `governance.pdf` in its test-results directory for visual
review of running footers and page boundaries. Firefox supports print-media
checks but Playwright cannot export its native PDF. Charts are drawn from small
synthetic datasets: printed chart legibility must also be reviewed with real
dashboard data, as described in the print notes.
