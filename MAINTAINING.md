# Maintaining the profile

## Editing and checks

Run the offline checks from the repository root with Python 3.11 or later.
They need only the standard library.

```sh
python -B -m unittest discover -s tests
python -B scripts/refresh.py --check
```

`--check` validates the saved snapshot and compares generated files byte for
byte without writing. [Check profile](.github/workflows/check.yml) runs both
commands on pushes and pull requests with read-only access.

### Updating the profile

Edit [profile.json](profile.json) for project order, text, tags, and image
descriptions. Keep raster images in [assets/source/](assets/source/) and record
their [sources and credits](#assets-and-credits). For layout and styling, edit
[scripts/render.py](scripts/render.py).

Choose one command, then rerun the offline checks. Keep the [README](README.md),
[SVG cards](assets/generated/), and [snapshot](data/public.json) together in
Git so GitHub can display the profile directly.

| Command | When to use it |
| --- | --- |
| `python -B scripts/refresh.py --render` | Rebuild the README and cards offline after changing text, tags, logos, layout, or project order. |
| `python -B scripts/refresh.py --refresh` | Fetch a new public snapshot and rebuild the profile after changing the account or project list, or to update statistics. |

### Public data requests

Local refreshes work anonymously. An optional `PROFILE_READ_TOKEN` scoped to
the public profile repository raises the request limit for account details,
owned repositories, public Events, and repository lookups for issues and
PRs. Project data, language counts, Search, and the calendar stay anonymous.

If GitHub returns HTTP 404 for a project, the collector omits it from the next snapshot.
On a rate limit, the collector retries once if the wait is at most 90 seconds.
It honors retry and reset headers and waits one minute for a secondary limit
without a retry header. A persistent limit, even during language collection,
stops the refresh and preserves the previous snapshot and cards.

### Recovering from an interrupted update

Both write modes verify the generator marker or an exact legacy match on
existing card SVGs before writing. They prepare files and backups in a
temporary `.refresh-*/` directory at the repository root.

- If a write or removal fails, the script rolls back the changes. If rollback
  fails, keep the recovery files in the directory named in the error.
- If only the final cleanup fails, the command exits nonzero and reports the
  temporary directory. The updated files stay in place.
- A hard interruption can leave partial changes. Run `--check` before using
  the outputs or removing backups.

## Local previews

To preview the README in both themes, use PowerShell 7 and a Chromium-based
browser (Chrome, Chromium, or Edge).

```sh
python -B scripts/preview.py
python -B scripts/preview.py --width 390
```

The default width is 1280 px. Use 390 px for the compact layout. Both commands replace
`profile-light.png` and `profile-dark.png` in the ignored `previews/` directory.
Save the first pair before comparing widths.

## Automatic updates

[Refresh profile data](.github/workflows/refresh.yml) is scheduled daily for 00:00
Moscow time (21:00 UTC on the previous day). GitHub may delay or drop scheduled
runs during high load. You can also start a run from the Actions tab. The job
runs the tests before fetching data, then checks the generated files and reruns
the tests before publishing.

The workflow uses `GITHUB_TOKEN` with `contents: write` to verify the public
default branch and publish changed generated outputs as `github-actions[bot]`.
Both workflows use `actions/checkout` and `actions/setup-python`.

Reserve `PROFILE_ACTIONS_TOKEN` for the built-in [repository-scoped token](https://docs.github.com/en/actions/concepts/security/github_token).
The collector uses it for featured projects outside the workflow repository,
where it has no private access, and for language requests after verifying
ownership and public visibility. This includes the profile repository's
languages. If the profile itself is featured, its card data is fetched
anonymously. Search and the calendar always stay anonymous.

## Statistics and rendering

The collector and renderer share the project, login, topic, count, and
release link checks in [scripts/collect.py](scripts/collect.py).

### Activity

The collector reads the [public GitHub profile calendar](https://github.com/users/apextalyn/contributions)
anonymously and verifies each UTC day and the overall total. Public counts
may include anonymized contributions if enabled. The collector never fetches
private repository details.

The counter and chart cover January 1 through the snapshot date. The curve
passes through each monthly total without overshooting adjacent values. The
axis spans the year, but future months stay blank and the latest month may be
partial. Last contribution uses the latest nonzero day in the full calendar,
even if it falls in the previous year.

The Users API supplies the join date and current public repository count.
The card also shows the current fork count when nonzero.

### Projects

Stars and forks use GitHub's current repository counters. Forking another
project increases the account's repository count. Only forks of the featured
project affect its own Forks counter.

Downloads sum [GitHub download counters](https://docs.github.com/en/rest/releases/assets#list-release-assets)
for available uploaded assets on published releases across all years.
Deleted files, source archives, clones, unique users, and Mod Portal downloads
are not counted. The card shows verified zeros and omits unavailable or
incomplete totals. [Repository traffic](https://docs.github.com/en/rest/metrics/traffic#get-page-views)
requires separate access. The cards omit views and watchers.

The card shows badges for public topics that match `tags` in `profile.json`.
Without a selection, it uses verified topics up to the layout limit. The
footer shows the primary language by source bytes and the latest verified
release when available.

### GitHub Stats

GitHub Stats spans account creation through the snapshot date in UTC. The
donut compares all five metrics. Only positive counts determine sector sizes.
Zero and unavailable counts remain in the list.

- [Stars](https://docs.github.com/en/rest/repos/repos#list-repositories-for-a-user)
  include only current stars on public repositories owned by the account.
- **Commits** include authored commits indexed on public default branches.
  Each SHA counts once, even across repositories.
- **PRs** and **Issues** count authored public items separately. A PR from a
  fork counts as soon as GitHub indexes it, even if its commits are on an unindexed branch.

**Contributed to** uses ≥ to show a verified minimum of distinct public
repositories. The collector deduplicates repository IDs across three sources.

- Authored pull requests and issues on the first page of each search, with a
  limited number of repository lookups.
- Authored commits indexed only in an owned repository that is neither a fork
  nor a mirror.
- Direct branch pushes, opened pull requests, and opened issues in the recent
  [public Events feed](https://docs.github.com/en/rest/activity/events).

Two PRs against one upstream count as two PRs and one repository. A fork or
copied commit alone adds no repository. The card shows Unavailable when
there is no evidence or [GitHub Search](https://docs.github.com/en/rest/search/search)
limits prevent verification of a total.

### Top Languages

Top Languages sums [GitHub's language byte counts](https://docs.github.com/en/rest/repos/repos#list-repository-languages)
for all authors across owned public repositories, including unfeatured
projects and excluding forks and mirrors. Each owned public repository must
appear exactly once in `owned_languages` (even for an empty map) or in
`language_exclusions` with reason `fork` or `mirror`. Eligible featured projects
reuse the same counts on both cards. Featured forks keep their own language
labels without adding upstream code to the totals.

### Layout and motion

Projects share rows of two equal cards that wrap on narrow screens, like the
Stats cards. A single available project gets a full-width card and a compact
mobile variant. The SVGs use the page's color scheme. The Activity card
selects its compact layout independently based on viewport width.

Each project shows its status once. When the viewer allows motion, a highlight
follows the top edge of active project cards, the Activity curve, and both
donut charts on a nine-second loop. Reduced motion selects the still versions.
Archived projects and local PNG previews are always still.

The charts use blue for commits and gold for the top language.
Inline bars show the same shares as the donut charts.
The language legend and the project language markers share the same colors
in each theme. The grouped Other segment uses a neutral color.

## Assets and credits

The cards use transparent 512 × 512 PNG exports of the project logos.

- [Aether Architect](assets/source/aether-architect-logo.png) · [SVG source](https://github.com/apextalyn/aether-architect/blob/main/assets/logo.svg)
- [Ashenmere ASCII](assets/source/ashenmere.png) · [SVG source](https://github.com/apextalyn/ashenmere-ascii/blob/main/assets/logo.svg)
  by [apextalyn](https://github.com/apextalyn), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  See the [project notice](https://github.com/apextalyn/ashenmere-ascii/blob/main/NOTICE.md).

When a logo changes, replace its PNG, update `image_alt` in `profile.json`,
and [render offline](#updating-the-profile). Routine refreshes reuse the PNGs.

Set `image_fit` to `contain` in `profile.json` to show a logo at its original
proportions without a crop or frame. Set `accent` to `blue` or `gold` to match
the product in both themes. Omit it to use the profile accent.
