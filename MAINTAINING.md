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
Use `--render` to regenerate the layout from that snapshot after editing copy or
styling. Edit `profile.json` rather than the generated README. The first
available project gets the full-width card and a compact mobile variant.
Add projects in `profile.json` and keep their original images and credits in
`assets/source/` and `image_alt`, respectively. The generated README,
the SVG cards under `assets/generated/`, and the snapshot at
`data/public.json` are committed so GitHub can serve the profile as soon as
the branch updates.

## Local previews

With Chromium and PowerShell 7 installed, render the light and dark previews:

```sh
python -B scripts/preview.py
```

Use `--width 390` to preview a narrow layout. Both screenshots are written to
the ignored `previews/` directory.

## Automatic updates

[Refresh profile data](.github/workflows/refresh.yml) runs daily at 00:00 Moscow
time (21:00 UTC on the previous day). It also supports manual runs from the
Actions tab. The job uses `GITHUB_TOKEN` with `contents: write` and commits
changed generated outputs as `github-actions[bot]`. Repository settings allow
`actions/checkout` and `actions/setup-python`.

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
API supplies the join date and current public repository count, which are not
annual activity metrics.

Project counts use current public repository totals, not the current calendar
year. Stars and forks use GitHub's repository counters (removed stars and forks
are not retained). Downloads sum [GitHub download counters](https://docs.github.com/en/rest/releases/assets#list-release-assets)
on currently available uploaded assets on published releases across all years.
Deleted files, source archives, clones, unique users and Mod Portal downloads
are not counted. A verified zero is shown; unavailable or incomplete totals
are omitted. [Repository traffic](https://docs.github.com/en/rest/metrics/traffic#get-page-views)
requires separate access, so the public cards do not show views or watchers.

The repo's public topics provide the badges. If configuration selects topics,
only matching public topics are shown; otherwise the card picks from verified
topics up to its layout limit. The card footer shows the primary language by
source bytes and the latest verified release when available. The Active ribbon
repeats every seven seconds. The system's
reduced-motion preference selects a still version. Archived projects and local
PNG previews are still. The SVGs use the page's color scheme, and the compact
Activity layout is selected independently based on viewport width.

GitHub Stats covers the account's creation date through the Stats snapshot
in UTC, separately from the calendar-year Activity chart and current project counters.
[Stars](https://docs.github.com/en/rest/repos/repos#list-repositories-for-a-user)
are the current stars on all owned public repositories; stars that were
removed and repositories that are no longer public are not included. PRs and
issues are separate totals for authored public items in GitHub Search. Commits
are unique SHA values that GitHub attributes to the account on indexed public
default branches; copied SHAs count once and unindexed branches are not included.

Contributed to shows a verified minimum of distinct public repository IDs:
indexed authored pull requests or issues on the first result page for each
type, indexed authored commits found only in an owned non-fork/non-mirror,
or direct public branch pushes, opened pull requests or opened issues visible
in the recent Events feed. Public repository lookups for PR and issue evidence
are bounded. A copied commit alone is not evidence of activity in another repo.
The sources are deduplicated, and no evidence is shown as Unavailable, not zero.

[GitHub Search](https://docs.github.com/en/rest/search/search) exposes indexed
public records with search and pagination limits; [public Events](https://docs.github.com/en/rest/activity/events)
provide recent evidence only, not a lifetime event log. When the available
pages cannot verify a count, it is Unavailable. Request errors (including rate
limits), incomplete search, calendar integrity or inconsistent pagination
retain the last valid snapshot. No private data is fetched.

## Assets and credits

The [Aether Architect logo](assets/source/aether-architect-logo.png) is the
project's own thumbnail. Set `image_fit` to `contain` in `profile.json` to
show a logo at its original proportions without a crop or frame.

Top Languages shows the source-byte split for featured public repositories.
Its donut, legend and project markers share colors derived from the bundled
[pinned GitHub Linguist definition](https://github.com/github-linguist/linguist/blob/ebda35ed17a8c60935e25f0a9845507b1417e479/lib/linguist/languages.yml).
Light mode uses the native colors unchanged; dark mode minimally lightens
colors below a 3:1 contrast ratio against the card background without adding
an outline to Lua. Languages without a defined color and the grouped Other segment use a neutral
color. The original license is in [the source assets](assets/source/linguist-license.txt).
The Stats panel links to the GitHub profile and uses the unmodified white and
black Invertocat marks from the [GitHub Brand Toolkit](https://brand.github.com/foundations/logo).
They identify GitHub data, not this profile or project as an official GitHub product.
