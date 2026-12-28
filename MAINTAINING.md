# Maintaining the profile

## Editing and checks

Python 3.11 or later is enough to update or check the profile. Run these commands
from the repository root:

```sh
python -B scripts/refresh.py --refresh
python -B scripts/refresh.py --check
python -B -m unittest discover -s tests
```

`--refresh` reads public GitHub data and updates the saved snapshot and cards.
`--check` is read-only and uses the saved snapshot without networking.
[Check profile](.github/workflows/check.yml) runs the tests and `--check` on
pushes and pull requests with read-only access.
For local refreshes, an optional `PROFILE_READ_TOKEN` increases the request
limit for the account, public repository list, public Events and repository
metadata used to verify issue and PR evidence. Scope it to the public profile
repository. Local project requests, language counts, Search and the contribution
calendar remain anonymous.

Both write modes check existing SVGs for the generator marker or an exact
legacy match before changing any files. They stage changes and keep backups
under `.refresh-*/`. Failed output writes or removals trigger rollback.
If recovery fails, the error identifies the backup directory. If final
cleanup fails after a successful update, the command exits nonzero and
reports the temporary directory. The updated files stay in place.
A hard interruption can leave partial changes. Run `--check` before using
the outputs after an interruption.

Use `--render` to regenerate the layout from that snapshot after editing copy or
styling. Edit `profile.json` to change the generated README. The collector and
renderer share the project, login, topic, count and release link checks in
[`scripts/collect.py`](scripts/collect.py). Projects share
rows of two equal cards that wrap on narrow screens, like the Stats cards.
A single available project gets a full-width card and a compact mobile variant.
Add projects in `profile.json`, keep raster images in `assets/source/`, and
describe them in `image_alt`. Record sources and credits below. The generated README,
the SVG cards under `assets/generated/`, and the snapshot at
`data/public.json` are committed so GitHub can serve the profile as soon as
the branch updates.

## Local previews

With Chromium and PowerShell 7 installed, render the light and dark previews:

```sh
python -B scripts/preview.py
```

The default width is 1280 px. Use `--width 390` for the compact layout.
Both screenshots are written to the ignored `previews/` directory.

## Automatic updates

[Refresh profile data](.github/workflows/refresh.yml) is scheduled daily for 00:00
Moscow time (21:00 UTC on the previous day). GitHub may delay or drop scheduled
runs during high load. It also supports manual runs from the
Actions tab. The job runs the offline tests before fetching profile data. It
uses `GITHUB_TOKEN` with `contents: write` to verify the public default branch
and publish changed generated outputs as `github-actions[bot]`. The collector
receives this [repository-scoped token](https://docs.github.com/en/actions/concepts/security/github_token)
as `PROFILE_ACTIONS_TOKEN`. Keep that variable reserved for the built-in token.
The collector uses it for featured projects outside the workflow repository,
where it has no private access. It also uses it for language requests after
the public repository list confirms ownership and visibility, including for
the profile repository. If the workflow repository is itself a featured
project, the collector fetches that card's data anonymously. Search and the
calendar stay anonymous. Repository settings allow `actions/checkout` and
`actions/setup-python`.

## Statistics and rendering

The profile card reads the
[anonymous GitHub profile calendar](https://github.com/users/apextalyn/contributions):
one exact UTC value per displayed day, not the Events feed. The generator
checks the whole source grid and total before taking the current calendar year.
Both the counter and plot use January 1 through the snapshot date. The curve
passes through the exact monthly totals and stays within the values of the
adjacent months. The axis shows January to December, but future months are not
plotted and the latest month may be partial. Last contribution shows the most recent date with a
nonzero count in the full public calendar, including the previous year when
applicable. These are counts GitHub shows publicly; a profile may
include anonymized totals if its owner enables them. The generator does not
authenticate to the page or fetch private repository details. The public Users
API supplies the join date and current public repository count. The Activity
card shows how many of those repositories are forks when the account owns any.
This is a current count, independent of the annual calendar.

Project counts use current public repository totals, not the current calendar
year. Stars and forks use GitHub's repository counters. A fork of another
project increases the account's repository count. Only forks of the featured
project affect its own Forks counter. Downloads sum [GitHub download counters](https://docs.github.com/en/rest/releases/assets#list-release-assets)
on currently available uploaded assets on published releases across all years.
Deleted files, source archives, clones, unique users and Mod Portal downloads
are not counted. A verified zero is shown; unavailable or incomplete totals
are omitted. [Repository traffic](https://docs.github.com/en/rest/metrics/traffic#get-page-views)
requires separate access, so the public cards do not show views or watchers.

The repo's public topics provide the badges. If configuration selects topics,
only matching public topics are shown; otherwise the card picks from verified
topics up to its layout limit. The card footer shows the primary language by
source bytes and the latest verified release when available. The system's
reduced-motion preference selects still versions. Archived projects and local
PNG previews are still. The SVGs use the page's color scheme, and the compact
Activity layout is selected independently based on viewport width. Each project
shows its status once. When the viewer allows motion, a highlight follows
the top edge of active cards, the Activity curve and both donut charts on
a nine-second loop.

GitHub Stats covers the account's creation date through the Stats snapshot
in UTC, separately from the calendar-year Activity chart and current project counters.
Its donut compares the five displayed counts: stars, commits, pull requests,
issues, and repositories contributed to. Positive counts determine sector
sizes. Zero and unavailable counts remain in the list.
[Stars](https://docs.github.com/en/rest/repos/repos#list-repositories-for-a-user)
are the current stars on all owned public repositories; stars that were
removed and repositories that are no longer public are not included. PRs and
issues are separate totals for authored public items in GitHub Search. Commits
are unique SHA values that GitHub attributes to the account on indexed public
default branches. Copied SHAs count once. A pull request from a fork counts
as soon as GitHub indexes it, even while the commits are on an unindexed branch.

Contributed to uses ≥ to show a verified minimum of distinct public repository IDs:
indexed authored pull requests or issues on the first result page for each
type, indexed authored commits found only in an owned non-fork/non-mirror,
or direct public branch pushes, opened pull requests or opened issues visible
in the recent Events feed. Public repository lookups for PR and issue evidence
are bounded. A copied commit alone is not evidence of activity in another repo.
Two PRs against the same upstream repository contribute two PRs and one
repository. Creating a fork alone adds no repository to this measure.
The sources are deduplicated. With no evidence the card shows Unavailable.

[GitHub Search](https://docs.github.com/en/rest/search/search) exposes indexed
public records with search and pagination limits; [public Events](https://docs.github.com/en/rest/activity/events)
provide recent evidence only, not a lifetime event log. When the available
pages cannot verify a count, it is Unavailable. For a rate-limited request,
the collector retries once if the required wait is at most 90 seconds. It
honors GitHub's retry or reset headers and waits one minute for a secondary
limit without a retry header. A persistent rate limit, including during
language collection, stops the refresh before publication. The last complete
snapshot and cards remain together. A configured repository returning HTTP
404 is omitted from the next snapshot. No private data is fetched.

## Assets and credits

The cards use transparent 512 × 512 PNG exports of the project logos.

- [Aether Architect](assets/source/aether-architect-logo.png) · [SVG source](https://github.com/apextalyn/aether-architect/blob/main/assets/logo.svg)
- [Ashenmere ASCII](assets/source/ashenmere.png) · [SVG source](https://github.com/apextalyn/ashenmere-ascii/blob/main/assets/logo.svg)
  by [apextalyn](https://github.com/apextalyn), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  See the [project notice](https://github.com/apextalyn/ashenmere-ascii/blob/main/NOTICE.md).

When a logo changes, replace its local PNG, update `image_alt` in
`profile.json`, and run `python -B scripts/refresh.py --render`.
Routine statistics refreshes reuse the saved PNGs.

Set `image_fit` to `contain` in `profile.json` to show a logo at its original
proportions without a crop or frame. Set `accent` to `blue` or `gold` to match
the product in both themes. Omit it to use the profile accent.

Top Languages sums [GitHub's language byte counts](https://docs.github.com/en/rest/repos/repos#list-repository-languages)
across owned public repositories, excluding forks and mirrors. This includes
repositories outside the Projects section. The counts cover all authors.
Each public repository must appear exactly once in the snapshot, either in
`owned_languages` (including empty maps) or in `language_exclusions` with
reason `fork` or `mirror`. An eligible featured project reuses the same counts
for both cards. A featured fork keeps its own language label without adding
the upstream code to Top Languages.
The charts use blue for commits and gold for the top language.
Inline bars show the same shares as the donut charts.
The language legend and the project language markers share the same colors
in each theme. The grouped Other segment uses a neutral color.
