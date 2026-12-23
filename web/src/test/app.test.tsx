/**
 * App-level behaviour against the fixture manifest: macro tabs, per-macro org
 * tabs, metric tiles, glossary, section groups, and the table chrome
 * (sorting, filtering, period tabs, the action link).
 */

import type { ReactNode } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { stubApi } from './stubApi';

beforeEach(() => {
  vi.unstubAllGlobals();
  stubApi();
});

const chooseOrg = (org: string) =>
  userEvent.selectOptions(screen.getByRole('combobox', { name: 'Organisation' }), org);

const openGovernance = async () => {
  render(<App />);
  await screen.findByRole('button', { name: 'Governance' });
  await userEvent.click(screen.getByRole('button', { name: 'Governance' }));
  return await screen.findByText('Role holders');
};

describe('App shell', () => {
  it('heads each tab with its manifest summary, or a generic line when it has none', async () => {
    await openGovernance();
    expect(screen.getByText('Who holds which role, and where.')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Contributors' }));
    expect(
      await screen.findByText('Explore activity and insights across the Hiero ecosystem.'),
    ).toBeInTheDocument();
  });

  it('renders a macro tab per manifest macro and switches between them', async () => {
    render(<App />);

    expect(await screen.findByRole('button', { name: 'Governance' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Contributors' })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Governance' }));
    expect(await screen.findByText('Role holders')).toBeInTheDocument();
    expect(screen.getByText('Maintainer pipeline')).toBeInTheDocument();
  });

  it('keeps the org filter global and sticky, explaining tabs the org lacks', async () => {
    render(<App />);

    // The org filter is present on every tab.
    await userEvent.click(await screen.findByRole('button', { name: 'Contributors' }));
    expect(await screen.findByRole('option', { name: 'hiero-hackers' })).toBeInTheDocument();

    // Select hiero-hackers, then open Governance: the selection sticks, and
    // the tab explains why this org has no governance content.
    await chooseOrg('hiero-hackers');
    await screen.findByText('erin');
    await userEvent.click(screen.getByRole('button', { name: 'Governance' }));
    expect(await screen.findByText(/need a published governance config/)).toBeInTheDocument();
    expect(screen.queryByText('Role holders')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Organisation' })).toHaveValue('hiero-hackers');

    // Switching back to hiero-ledger restores the tab's content.
    await chooseOrg('hiero-ledger');
    expect(await screen.findByText('Role holders')).toBeInTheDocument();
  });

  it('switching org swaps the rendered rows', async () => {
    render(<App />);
    await userEvent.click(await screen.findByRole('button', { name: 'Contributors' }));
    expect(await screen.findByText('alice')).toBeInTheDocument();

    await chooseOrg('hiero-hackers');
    expect(await screen.findByText('erin')).toBeInTheDocument();
    expect(screen.queryByText('alice')).not.toBeInTheDocument();
  });

  it('renders metric tiles, the glossary, group headers, and both footers', async () => {
    await openGovernance();

    expect(screen.getByText('maintainers')).toBeInTheDocument();
    expect(screen.getByText('103')).toBeInTheDocument();
    expect(screen.getByText('How to read this — what each column means')).toBeInTheDocument();
    // Each group appears in the sidebar and as its header; the sidebar entry is a button because a
    // fragment link would clobber the tab/org hash state.
    const toc = screen.getByRole('navigation', { name: 'Dashboard' });
    expect(within(toc).getByRole('button', { name: 'Pipeline charts' })).toBeInTheDocument();
    expect(screen.getAllByText('Pipeline charts')).toHaveLength(2);
    expect(screen.queryByText('Charts')).not.toBeInTheDocument();
    expect(screen.getAllByText('Roles & teams')).toHaveLength(2);
    expect(screen.getByText(/Work in progress/)).toBeInTheDocument();
    // The footer is the general "something looks wrong" route: only the
    // affiliations table carries a contextual correction link, so pointing
    // readers at "a table's link" left most tabs with no way to report.
    expect(screen.getByRole('link', { name: 'Open an issue' })).toHaveAttribute(
      'href',
      'https://example.test/issues',
    );
    expect(screen.getByText('2026-07-25 21:00 UTC').closest('p')).toHaveTextContent(
      'Data as of 2026-07-25 21:00 UTC',
    );
    expect(screen.getByText('Code abc1234')).toBeInTheDocument();
  });
});

describe('Section tables', () => {
  it('sorts by a clicked column header', async () => {
    await openGovernance();
    const table = screen.getByRole('table');

    // Numeric columns sort descending first (TanStack default), then toggle.
    await userEvent.click(within(table).getByText('count'));
    let users = within(table)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getByRole('link'));
    ['alice', 'bob', 'carol'].forEach((name, index) =>
      expect(users[index]).toHaveAccessibleName(name),
    );

    await userEvent.click(within(table).getByText(/count/));
    users = within(table)
      .getAllByRole('row')
      .slice(1)
      .map((row) => within(row).getByRole('link'));
    ['carol', 'bob', 'alice'].forEach((name, index) =>
      expect(users[index]).toHaveAccessibleName(name),
    );
  });

  it('filters rows and shows the shown-of-total badge', async () => {
    await openGovernance();

    await userEvent.type(screen.getByRole('textbox', { name: 'Filter rows' }), 'ali');
    expect(screen.getByText('1 of 3')).toBeInTheDocument();
    expect(screen.queryByText('bob')).not.toBeInTheDocument();
  });

  it('period tabs swap the row set', async () => {
    await openGovernance();
    expect(screen.getByText('bob')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('radio', { name: '1 month' }));
    expect(screen.queryByText('bob')).not.toBeInTheDocument();
    expect(screen.getByText('alice')).toBeInTheDocument();
    expect(screen.getAllByText('1 row')).toHaveLength(2); // header badge and toolbar

    await userEvent.click(screen.getByRole('radio', { name: 'All time' }));
    expect(screen.getByText('bob')).toBeInTheDocument();
  });

  it('formats number columns with separators and tabular figures', async () => {
    await openGovernance();

    const cell = screen.getByText('2,490'); // 2490 renders with a separator
    // `data-numeric` is what earns a column right alignment and tabular digits.
    expect(cell.closest('td')).toHaveAttribute('data-numeric');
    const table = screen.getByRole('table');
    expect(within(table).getByText('count').closest('th')).toHaveAttribute('data-numeric');
  });

  it('offers the period windows shortest-first, with all time last', async () => {
    await openGovernance();

    const tabs = within(screen.getByRole('radiogroup', { name: 'Time range' })).getAllByRole(
      'radio',
    );

    expect(tabs.map((tab) => tab.textContent)).toEqual(['1 month', 'All time']);
  });

  it('renders date formats, the freshness badge, and the action link', async () => {
    await openGovernance();

    expect(screen.getByText('2026-07-20')).toBeInTheDocument(); // date format trims time
    expect(screen.getByText(/Data as of 2026-07-25 10:00/)).toBeInTheDocument();
    const action = screen.getByRole('link', { name: 'Suggest a correction' });
    expect(action).toHaveAttribute('href', 'https://example.test/correct');
  });
});

describe('Charts', () => {
  it('keeps variant tabs and loads each tab’s own chart data', async () => {
    await openGovernance();
    expect(screen.getByRole('radio', { name: 'By year' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('radio', { name: 'By month' }));
    const figure = screen.getByRole('figure', {
      name: 'Unique active contributors by role — By month',
    });
    expect(within(figure).getByRole('radio', { name: 'By month' })).toBeChecked();
    expect(
      await within(figure).findByText('How to read this and how it is measured'),
    ).toBeVisible();
    expect(
      vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith('pipeline_monthly.json')),
    ).toBe(true);
    await userEvent.click(within(figure).getByText('How to read this and how it is measured'));
    expect(within(figure).getByText('How to read this chart.')).toBeVisible();
    expect(within(figure).getByText('Step two.')).toBeVisible();
  });
});

describe('Organisation diversity card (#435)', () => {
  const openDiversity = async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Diversity' });
    await userEvent.click(screen.getByRole('button', { name: 'Diversity' }));
    return await screen.findByText('Organisation diversity');
  };

  // A figure is named "<title> — <variant>", or just its title when it has one view.
  const figureNamed = (title: string) =>
    screen.getByRole('figure', { name: new RegExp(`^${title}( —|$)`) });
  const chartVariant = (title: string) => figureNamed(title).getAttribute('aria-label');

  it('gives the card one role axis, so every role-tabbed chart switches together', async () => {
    await openDiversity();

    // One tab row for the card, not one per chart: three charts, two of which
    // share the axis, must not be able to disagree about the active role.
    const axes = screen.getAllByRole('radiogroup', { name: 'Organisation diversity view' });
    expect(axes).toHaveLength(1);
    expect(chartVariant('Role-holders by organisation')).toContain('Maintainers');
    expect(chartVariant('Single-employer repos by org')).toContain('Maintainers');

    await userEvent.click(within(axes[0]).getByRole('radio', { name: 'Committers' }));

    expect(chartVariant('Role-holders by organisation')).toContain('Committers');
    expect(chartVariant('Single-employer repos by org')).toContain('Committers');
    // The chart with no role axis is untouched by the card's tabs, and its one
    // view is named once rather than "<title> — <title>".
    expect(chartVariant('Single-employer teams by org')).toBe('Single-employer teams by org');
  });

  // Out-of-range tabs clamp to the last one; anything else falls back to the first.
  it.each([
    ['-1', 'Maintainers'],
    ['x', 'Maintainers'],
    ['99', 'Committers'],
    ['1,-4', 'Committers'],
  ])('opens a hand-edited link with card tab %s on %s', async (tab, expected) => {
    window.location.hash = `org-diversity.tab=${tab}`;
    await openDiversity();

    const axis = screen.getByRole('radiogroup', { name: 'Organisation diversity view' });
    expect(within(axis).getByRole('radio', { name: expected })).toBeChecked();
    expect(chartVariant('Role-holders by organisation')).toContain(expected);
  });

  it('leads an odd run of half-width charts with a two-row chart', async () => {
    await openDiversity();
    // Three half-width charts: the first spans two rows, the others stack beside it.
    expect(figureNamed('Role-holders by organisation')).toHaveClass('lg:row-span-2');
    expect(figureNamed('Single-employer teams by org')).not.toHaveClass('lg:row-span-2');
  });

  it('leaves a chart with its own variant set on its own tabs', async () => {
    // The period-tabbed pipeline card shares no axis with anything, so its
    // tabs stay under the figure and keep their own state.
    await openGovernance();

    expect(
      screen.queryByRole('radiogroup', { name: 'Maintainer pipeline view' }),
    ).not.toBeInTheDocument();
    const own = screen.getByRole('radiogroup', {
      name: 'Unique active contributors by role view',
    });
    expect(within(own).getByRole('radio', { name: 'By year' })).toBeChecked();
  });

  it('shows the active tab’s note and methodology', async () => {
    await openDiversity();
    const axis = screen.getByRole('radiogroup', { name: 'Organisation diversity view' });
    await userEvent.click(within(axis).getByRole('radio', { name: 'Committers' }));
    const figure = screen.getByRole('figure', {
      name: 'Role-holders by organisation — Committers',
    });
    await userEvent.click(
      await within(figure).findByText('How to read this and how it is measured'),
    );
    expect(within(figure).getByText('The committer bench by employer.')).toBeVisible();
    expect(within(figure).getByText('Count committers.')).toBeVisible();
    expect(within(figure).queryByText('The maintainer bench by employer.')).not.toBeInTheDocument();
  });

  it('downloads the active tab’s companion CSV', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    vi.stubGlobal(
      'URL',
      Object.assign(Object.create(URL), {
        createObjectURL: () => 'blob:test',
        revokeObjectURL: () => {},
      }),
    );
    await openDiversity();
    const axis = screen.getByRole('radiogroup', { name: 'Organisation diversity view' });
    const card = screen.getByRole('region', { name: 'Organisation diversity' });

    await userEvent.click(within(axis).getByRole('radio', { name: 'Committers' }));
    // The card's own button leads its header; each loaded chart adds its own after it.
    await userEvent.click(within(card).getAllByRole('button', { name: 'Download CSV' })[0]);

    await vi.waitFor(() =>
      expect(
        vi
          .mocked(fetch)
          .mock.calls.some(([url]) => String(url).endsWith('committer_affiliations.csv')),
      ).toBe(true),
    );
    expect(
      vi
        .mocked(fetch)
        .mock.calls.some(([url]) => String(url).endsWith('maintainer_affiliations.csv')),
    ).toBe(false);
  });
});

describe('Role-tabbed tables (#435)', () => {
  const openDiversity = async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Diversity' });
    await userEvent.click(screen.getByRole('button', { name: 'Diversity' }));
    return await screen.findByText('Organisation affiliations — reference');
  };

  it('renders one tabbed card instead of two stacked ones', async () => {
    await openDiversity();

    // The absorbed section is not a card of its own any more…
    expect(screen.queryByText('Committer affiliations — reference')).not.toBeInTheDocument();
    // …and its document is never fetched: its rows travel inside this card.
    expect(
      vi
        .mocked(fetch)
        .mock.calls.some(([url]) => String(url).endsWith('committeraffiliations.json')),
    ).toBe(false);

    const roles = screen.getByRole('radiogroup', { name: 'Role' });
    expect(within(roles).getByRole('radio', { name: 'Maintainers' })).toBeChecked();
    expect(screen.getByText('alice')).toBeInTheDocument();
    expect(screen.queryByText('dave')).not.toBeInTheDocument();
  });

  it('swaps rows, columns and the freshness stamp with the tab', async () => {
    await openDiversity();
    const roles = screen.getByRole('radiogroup', { name: 'Role' });
    const table = screen.getByRole('table');

    expect(within(table).getByText('maintainer')).toBeInTheDocument();

    await userEvent.click(within(roles).getByRole('radio', { name: 'Committers' }));

    // The count column is named for the role it counts, so the tabs differ in
    // shape and not only in their rows.
    expect(within(screen.getByRole('table')).getByText('committer')).toBeInTheDocument();
    expect(within(screen.getByRole('table')).queryByText('maintainer')).not.toBeInTheDocument();
    expect(screen.getByText('dave')).toBeInTheDocument();
    expect(screen.queryByText('alice')).not.toBeInTheDocument();
    expect(screen.getByText(/Data as of 2026-07-26 10:00/)).toBeInTheDocument();
    expect(screen.getByText(/whose highest role anywhere is committer/)).toBeInTheDocument();
  });

  it('keeps period tabs and role tabs distinguishable', async () => {
    // Role tabs are not PeriodTabs: they carry no "All time" null state, and
    // the two axes have to stay tellable apart on a table that has both.
    await openDiversity();

    expect(
      within(screen.getByRole('radiogroup', { name: 'Role' })).getAllByRole('radio'),
    ).toHaveLength(2);
    expect(screen.queryByRole('radiogroup', { name: 'Time range' })).not.toBeInTheDocument();
  });

  it('resolves a deep link to an absorbed section, with its tab active', async () => {
    // `#widget=committeraffiliations` predates the merge and must still land:
    // on the card that absorbed it, scrolled to and with that tab active.
    const scrolled: Element[] = [];
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      scrolled.push(this);
    });
    window.location.hash = 'tab=Diversity&widget=committeraffiliations';
    render(<App />);

    const card = await screen.findByText('Organisation affiliations — reference');
    expect(card).toBeInTheDocument();
    await screen.findByText('dave');
    await vi.waitFor(() => expect(scrolled.map((el) => el.id)).toContain('affiliations'));
    expect(
      within(screen.getByRole('radiogroup', { name: 'Role' })).getByRole('radio', {
        name: 'Committers',
      }),
    ).toBeChecked();
    expect(screen.queryByText('alice')).not.toBeInTheDocument();
  });
});

describe('Per-tab explainers', () => {
  it("each tab shows its own explainer and no other tab's", async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Governance' });

    await userEvent.click(screen.getByRole('button', { name: 'Governance' }));
    await screen.findByText('Role holders');
    expect(screen.getByText('How to read this — what each column means')).toBeInTheDocument();
    expect(
      screen.queryByText('How to read this tab — what the numbers mean'),
    ).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'HIPs' }));
    await screen.findByText('Implementation coverage matrix');
    expect(screen.getByText('How to read this tab — what the numbers mean')).toBeInTheDocument();
    expect(screen.queryByText('How to read this — what each column means')).not.toBeInTheDocument();
  });
});

describe('Cell formats', () => {
  it('renders a presence column as a labelled chip, not a bare tick', async () => {
    const { FormattedCell } = await import('../components/FormattedCell');
    const { container } = render(
      <>
        <FormattedCell value={true} format="presence" />
        <FormattedCell value={false} format="presence" />
      </>,
    );

    expect(container.textContent).toBe('presentmissing');
    // The tone (not only the word) distinguishes the two states.
    expect(container.querySelector('[data-variant="ok"]')).toHaveTextContent('present');
    expect(container.querySelector('[data-variant="neutral"]')).toHaveTextContent('missing');
  });
});

describe('KPI tiles', () => {
  it('expands an annotated tile into its note and derivation steps', async () => {
    render(<App />);
    await userEvent.click(await screen.findByRole('button', { name: 'Governance' }));
    await screen.findByText('Role holders');

    // A tile with an annotation is a button; one without stays inert.
    const tile = screen.getByRole('button', { name: /maintainers 103/ });
    await userEvent.click(tile);

    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText('People whose highest role anywhere is maintainer.'),
    ).toBeInTheDocument();
    expect(within(dialog).getByText('Step-by-step methodology')).toBeInTheDocument();
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(3);

    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /quiet teams 2/ })).not.toBeInTheDocument();
  });
});

describe('Resilience', () => {
  it('renders what loaded and names what did not, instead of blanking the tab', async () => {
    // The tab's only table 404s; its charts and tiles must survive it.
    vi.unstubAllGlobals();
    const { MANIFEST } = await import('./fixtures');
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (String(url).endsWith('manifest.json')) return new Response(JSON.stringify(MANIFEST));
        if (String(url).endsWith('roles.json')) return new Response('gone', { status: 404 });
        return new Response('{}', { status: 200 });
      }),
    );

    render(<App />);
    await userEvent.click(await screen.findByRole('button', { name: 'Governance' }));

    // The failure is named rather than silent or fatal…
    expect(await screen.findByText(/Could not load/)).toBeInTheDocument();
    expect(screen.getByText(/Role holders/)).toBeInTheDocument();
    // …while the rest of the tab still renders.
    expect(screen.getByText('Maintainer pipeline')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /maintainers 103/ })).toBeInTheDocument();
  });
});

describe('Section groups', () => {
  it('gives colliding group names distinct keys and anchors', async () => {
    const { SectionGroups, GroupStrip } = await import('../components/SectionGroups');
    const { tocEntries } = await import('../toc');
    // Distinct names that slug identically, plus an outright repeat.
    const groups: [string, ReactNode][] = [
      ['Roles & teams', <p key="a">a</p>],
      ['Roles  teams', <p key="b">b</p>],
      ['Roles & teams', <p key="c">c</p>],
    ];
    const { container } = render(<SectionGroups groups={groups} />);

    const ids = [...container.querySelectorAll('[id^="grp-"]')].map((el) => el.id);
    expect(new Set(ids).size).toBe(3); // no duplicate DOM ids
    expect(tocEntries(groups).map((entry) => entry.id)).toEqual(ids);

    // Every entry scrolls its own group, even under name collisions.
    render(<GroupStrip entries={tocEntries(groups)} />);
    const scrolled: Element[] = [];
    const spy = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
    ) {
      scrolled.push(this);
    });
    const strip = screen.getByRole('navigation', { name: 'Jump to' });
    for (const button of within(strip).getAllByRole('button')) {
      await userEvent.click(button);
    }
    spy.mockRestore();
    expect(scrolled.map((el) => el.id)).toEqual(ids);
  });

  it('jumping to a group keeps the active tab and the hash state (#342)', async () => {
    await openGovernance();
    expect(window.location.hash).toContain('tab=Governance');

    const toc = screen.getByRole('navigation', { name: 'Dashboard' });
    await userEvent.click(within(toc).getByRole('button', { name: 'Roles & teams' }));

    // The jump must not clobber the hash the app stores its state in: the
    // Governance content is still on screen and the hash still names the tab.
    expect(screen.getByText('Role holders')).toBeInTheDocument();
    expect(window.location.hash).toContain('tab=Governance');
    expect(window.location.hash).not.toContain('grp-');
  });
});

describe('Loading, empty-filter, and error states (#343)', () => {
  it('shows the header and an initial-load placeholder before the manifest arrives', async () => {
    vi.unstubAllGlobals();
    let resolveManifest!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      resolveManifest = resolve;
    });
    const { MANIFEST } = await import('./fixtures');
    stubApi({ 'manifest.json': () => pending });

    render(<App />);

    expect(within(screen.getByRole('banner')).getByText('Hiero analytics')).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Loading dashboard' })).toBeInTheDocument();

    resolveManifest(new Response(JSON.stringify(MANIFEST)));
    expect(await screen.findByRole('button', { name: 'Governance' })).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: 'Loading dashboard' })).not.toBeInTheDocument();
  });

  it('shows a tab-switch skeleton while a section is still fetching', async () => {
    vi.unstubAllGlobals();
    let resolveRoles!: (response: Response) => void;
    const pendingRoles = new Promise<Response>((resolve) => {
      resolveRoles = resolve;
    });
    const { GOV_DOC } = await import('./fixtures');
    stubApi({ 'roles.json': () => pendingRoles });

    render(<App />);
    await userEvent.click(await screen.findByRole('button', { name: 'Governance' }));

    expect(screen.getByRole('status', { name: 'Loading tab' })).toBeInTheDocument();
    expect(screen.queryByText('Role holders')).not.toBeInTheDocument();

    resolveRoles(new Response(JSON.stringify(GOV_DOC)));
    expect(await screen.findByText('Role holders')).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: 'Loading tab' })).not.toBeInTheDocument();
  });

  it('shows a no-matches message when a filter excludes every row, and clears it', async () => {
    await openGovernance();

    await userEvent.type(
      screen.getByRole('textbox', { name: 'Filter rows' }),
      'nobody-has-this-name',
    );
    expect(await screen.findByText(/No rows match/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'clear the filter?' })).toBeInTheDocument();
    expect(screen.queryByText('alice')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'clear the filter?' }));
    expect(await screen.findByText('alice')).toBeInTheDocument();
    expect(screen.queryByText(/No rows match/)).not.toBeInTheDocument();
  });

  it('shows a fatal error with a retry button when the manifest fails to load', async () => {
    vi.unstubAllGlobals();
    const { MANIFEST } = await import('./fixtures');
    let attempt = 0;
    stubApi({
      'manifest.json': () => {
        attempt += 1;
        return attempt === 1
          ? new Response('nope', { status: 500 })
          : new Response(JSON.stringify(MANIFEST));
      },
    });

    render(<App />);

    expect(within(screen.getByRole('banner')).getByText('Hiero analytics')).toBeInTheDocument();
    expect(await screen.findByText(/Failed to load the dashboard data/)).toBeInTheDocument();
    expect(screen.getByText('Error details')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('button', { name: 'Governance' })).toBeInTheDocument();
    expect(screen.queryByText(/Failed to load the dashboard data/)).not.toBeInTheDocument();
  });
});
