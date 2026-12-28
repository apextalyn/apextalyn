"""Collect the public GitHub data used by the profile."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from http.client import HTTPException
from math import ceil
from time import sleep, time
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

_API = "https://api.github.com"
WEB = "https://github.com"
_VERSION = "2026-03-10"
_PER_PAGE = 100
_MAX_PAGES = 3
_SEARCH_LIMIT = 1000
_COMMIT_PAGES = 8  # Leave two of ten anonymous search requests for PR and issue totals.
_OWNED_REPO_PAGES = 10
_EVIDENCE_REPO_LOOKUPS = 8
_GITHUB_JSON = "application/vnd.github+json"
_DOWNLOAD_PAGE_BUDGET = 24  # Public release and release-asset pages per repository.
_COMMIT_SHA = re.compile(r"[0-9a-f]{40}\Z")
_MAX_BODY = 8 * 1024 * 1024
_MAX_RATE_LIMIT_WAIT = 90
_ABSENT = object()
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z")
_REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
_TOPIC = re.compile(r"[a-z0-9][a-z0-9-]{0,49}\Z")
_LINK_REL = re.compile(r'<[^>]+>\s*;\s*rel="([^"]+)"')


_CONTRIBUTION_NUMBER = r"(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})"
_CALENDAR_HEADING = re.compile(rf"({_CONTRIBUTION_NUMBER}) contributions? in the last year")
_CALENDAR_TOOLTIP = re.compile(
    rf"(No|{_CONTRIBUTION_NUMBER}) contributions? on ([A-Z][a-z]+) ([0-9]{{1,2}})(?:st|nd|rd|th)\."
)
_MONTHS = ("January February March April May June July August September October November December"
           .split())


class CollectError(RuntimeError):
    """The snapshot could not be collected reliably."""


class RateLimitError(CollectError):
    """GitHub's request limit prevented collection."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_HTTP = build_opener(ProxyHandler({}), _NoRedirect())


def _rate_limit_delay(error):
    if error.code not in (403, 429):
        return None
    retry_after = error.headers.get("Retry-After", "").strip()
    delay = max(1, int(retry_after)) if retry_after.isascii() and retry_after.isdecimal() else None
    if error.headers.get("X-RateLimit-Remaining") == "0":
        reset = error.headers.get("X-RateLimit-Reset", "").strip()
        if reset.isascii() and reset.isdecimal():
            return max(delay or 1, ceil(int(reset) - time()))
        if delay is None:
            return _MAX_RATE_LIMIT_WAIT + 1  # There is no confirmed reset time.
    if delay is not None:
        return delay
    if error.code == 429 or b"secondary rate limit" in error.read(8192).lower():
        return 60
    return None


def _open_github(request):
    for attempt in range(2):
        try:
            return _HTTP.open(request, timeout=12)
        except HTTPError as error:
            try:
                delay = _rate_limit_delay(error)
            finally:
                error.close()
            if delay is None:
                raise
            if attempt:
                raise RateLimitError(f"GitHub rate limit (HTTP {error.code}) persisted after a retry "
                                     f"for {request.selector}") from None
            if delay > _MAX_RATE_LIMIT_WAIT:
                raise RateLimitError(f"GitHub rate limit (HTTP {error.code}) for {request.selector}; "
                                     "retry deferred beyond the wait budget") from None
            sleep(delay)


def _api_json(path, *, token=None, allow_404=False, accept=_GITHUB_JSON):
    headers = {
        "Accept": accept,
        "User-Agent": "apextalyn-profile",
        "X-GitHub-Api-Version": _VERSION,
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(_API + path, headers=headers, method="GET")
    try:
        with _open_github(request) as response:
            if response.status != 200:
                raise CollectError(f"GitHub returned HTTP {response.status} for {path}")
            content_type = response.headers.get_content_type()
            if content_type != "application/json" and not content_type.endswith("+json"):
                raise CollectError(f"GitHub did not return JSON for {path}")
            body = response.read(_MAX_BODY + 1)
            if len(body) > _MAX_BODY:
                raise CollectError(f"GitHub response is too large for {path}")
            return json.loads(body), response.headers.get("Link")
    except HTTPError as exc:
        if allow_404 and exc.code == 404:
            return _ABSENT, None
        raise CollectError(f"GitHub returned HTTP {exc.code} for {path}") from None
    except (OSError, HTTPException, UnicodeError, json.JSONDecodeError):
        raise CollectError(f"Could not read the GitHub response for {path}") from None


class _ProfileCalendar(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cells = {}
        self.tooltips = {}
        self.heading = None
        self.saw_table = self.in_table = False
        self.capture = None

    def handle_starttag(self, tag, attrs):
        info = dict(attrs)
        classes = (info.get("class") or "").split()
        if tag == "h2" and info.get("id") == "js-contribution-activity-description":
            if self.heading is not None or self.capture is not None:
                raise CollectError("Duplicate GitHub contribution calendar heading")
            self.heading = []
            self.capture = (tag, self.heading)
        elif tag == "table" and "ContributionCalendar-grid" in classes:
            if self.saw_table:
                raise CollectError("Duplicate GitHub contribution calendar")
            self.saw_table = self.in_table = True
        elif self.in_table and tag == "td" and "ContributionCalendar-day" in classes:
            key = info.get("id")
            if not key or key in self.cells:
                raise CollectError("Missing or repeated GitHub contribution day ID")
            self.cells[key] = info.get("data-date")
        elif self.in_table and tag == "tool-tip":
            key = info.get("for")
            if not key or key in self.tooltips or self.capture is not None:
                raise CollectError("Missing, repeated or nested GitHub contribution tooltip")
            self.tooltips[key] = []
            self.capture = (tag, self.tooltips[key])

    def handle_endtag(self, tag):
        if self.capture is not None and self.capture[0] == tag:
            self.capture = None
        if tag == "table" and self.in_table:
            if self.capture is not None:
                raise CollectError("Unclosed GitHub contribution tooltip")
            self.in_table = False

    def handle_data(self, data):
        if self.capture is not None:
            self.capture[1].append(data)


def parse_contributions(html: str, today: date) -> dict:
    """Read exact daily counts from the anonymous default profile calendar."""
    calendar = _ProfileCalendar()
    calendar.feed(html)
    calendar.close()
    heading = _CALENDAR_HEADING.fullmatch(" ".join("".join(calendar.heading or []).split()))
    if (not heading or calendar.in_table or calendar.capture is not None
            or not calendar.cells or calendar.cells.keys() != calendar.tooltips.keys()):
        raise CollectError("Missing or incomplete GitHub contribution calendar")

    counts = {}
    for key, raw_date in calendar.cells.items():
        try:
            day = date.fromisoformat(raw_date)
        except (TypeError, ValueError):
            raise CollectError("Invalid date in the GitHub contribution calendar") from None
        label = " ".join("".join(calendar.tooltips[key]).split())
        tip = _CALENDAR_TOOLTIP.fullmatch(label)
        if (day.isoformat() != raw_date or day in counts or not tip
                or tip[2] != _MONTHS[day.month - 1] or int(tip[3]) != day.day):
            raise CollectError("Invalid or mismatched GitHub contribution day")
        counts[day] = 0 if tip[1] == "No" else int(tip[1].replace(",", ""))

    # GitHub's raw grid and heading include the leading partial week's padding.
    day_in_prior_year = 28 if (today.month, today.day) == (2, 29) else today.day
    start = today.replace(year=today.year - 1, day=day_in_prior_year) + timedelta(days=1)
    first = min(counts)
    if (not 0 <= (start - first).days <= 7 or max(counts) != today
            or len(counts) != (today - first).days + 1
            or sum(counts.values()) != int(heading[1].replace(",", ""))):
        raise CollectError("GitHub contribution calendar has inconsistent dates or totals")

    days = [counts[start + timedelta(days=n)] for n in range((today - start).days + 1)]
    return {"start": start.isoformat(), "end": today.isoformat(), "days": days}


def _profile_contributions(login, today):
    request = Request(f"{WEB}/users/{login}/contributions", method="GET", headers={
        "Accept": "text/html",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "User-Agent": "apextalyn-profile",
    })
    try:
        # The public HTML is deliberately requested without authentication.
        with _open_github(request) as response:
            if response.status != 200 or response.headers.get_content_type() != "text/html":
                raise CollectError("GitHub did not return the public contribution calendar")
            body = response.read(_MAX_BODY + 1)
            if len(body) > _MAX_BODY:
                raise CollectError("The GitHub contribution calendar response is too large")
            html = body.decode("utf-8")
    except HTTPError as exc:
        raise CollectError(f"GitHub contribution calendar returned HTTP {exc.code}") from None
    except (OSError, HTTPException, UnicodeError):
        raise CollectError("Could not read the public GitHub contribution calendar") from None
    return parse_contributions(html, today)


def _object(value, context):
    if not isinstance(value, dict):
        raise CollectError(f"Expected an object for {context}")
    return value


def valid_count(value):
    return type(value) is int and value >= 0


def _count(record, key, context):
    value = record.get(key)
    if not valid_count(value):
        raise CollectError(f"Invalid {key} for {context}")
    return value


def _day(value, context):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise CollectError(f"Invalid UTC timestamp for {context}")
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        raise CollectError(f"Invalid UTC timestamp for {context}") from None


def valid_login(name):
    return isinstance(name, str) and _LOGIN.fullmatch(name) is not None


def _valid_repo_name(name):
    return isinstance(name, str) and name not in (".", "..") and _REPO.fullmatch(name) is not None


def repository_parts(slug):
    if isinstance(slug, str):
        owner, _, name = slug.partition("/")
        if valid_login(owner) and _valid_repo_name(name):
            return owner, name
    return None


def valid_topics(topics):
    return (isinstance(topics, list) and len(topics) <= 20
            and all(isinstance(topic, str) and _TOPIC.fullmatch(topic) for topic in topics)
            and len(set(topics)) == len(topics))


def configured_projects(config):
    """Validate the account and index featured projects by case-insensitive repository name."""
    account = config.get("account") if isinstance(config, dict) else None
    if not valid_login(account):
        raise ValueError("Invalid GitHub account in profile config")
    projects = config.get("projects")
    if not isinstance(projects, list):
        raise ValueError("Expected a list of projects in profile config")
    featured = {}
    for entry in projects:
        slug = entry.get("repo") if isinstance(entry, dict) else None
        if not repository_parts(slug):
            raise ValueError("Invalid repository name in profile config")
        key = slug.casefold()
        if key in featured:
            raise ValueError("Duplicate repository in profile config")
        featured[key] = entry
    return account, featured


def _account(name, token=None):
    data = _object(_api_json(f"/users/{name}", token=token)[0], "the GitHub account")
    login = data.get("login")
    if not valid_login(login) or login.casefold() != name.casefold():
        raise CollectError("Public GitHub account did not match profile config")
    created = _day(data.get("created_at"), "the GitHub account")
    if created > datetime.now(UTC).date():
        raise CollectError("GitHub account creation date is in the future")
    return {"login": login, "created_at": created.isoformat(), **{
        key: _count(data, key, "the GitHub account")
        for key in ("public_repos", "followers", "following")
    }}


def valid_release_url(repo, tag, url):
    if (not isinstance(tag, str) or not tag.isprintable() or " " in tag
            or any(part in ("", ".", "..") for part in tag.split("/"))
            or not isinstance(url, str) or not url.isprintable() or " " in url):
        return False
    try:
        target = urlsplit(url)
        project, _, encoded = target.path.partition("/releases/tag/")
        return (f"{target.scheme}://{target.netloc}" == WEB and not target.query and not target.fragment
                and project.casefold() == f"/{repo}".casefold() and unquote(encoded, errors="strict") == tag)
    except ValueError:
        return False


def _latest_release(path, repo, *, token=None):
    record, _ = _api_json(f"{path}/releases/latest", allow_404=True, token=token)
    if record is _ABSENT:
        # GitHub's Latest endpoint excludes prereleases. Check the public list
        # before treating a missing Latest release as an empty release history.
        releases, link = _api_json(f"{path}/releases?per_page=1", token=token)
        if not isinstance(releases, list) or len(releases) > 1 or (not releases and link):
            raise CollectError(f"Invalid public releases for {repo}")
        if not releases:
            return None
        record = releases[0]
    release = _object(record, f"the latest public release of {repo}")
    tag = release.get("tag_name")
    url = release.get("html_url")
    if release.get("draft") is not False or not valid_release_url(repo, tag, url):
        raise CollectError(f"Invalid published release for {repo}")
    _day(release.get("published_at"), "the public release")
    return {"tag": tag, "url": url}


def _release_downloads(path, repo, today, *, token=None):
    """Count downloads of currently attached uploaded assets across all years."""
    remaining = _DOWNLOAD_PAGE_BUDGET

    def listing(route, kind, embedded=None):
        nonlocal remaining
        context = f"public {kind} for {repo}"
        result = {}
        page = 1
        while True:
            if embedded is not None:
                rows, link = embedded, None
            elif remaining:
                remaining -= 1
                rows, link = _api_json(f"{route}?per_page={_PER_PAGE}&page={page}", token=token)
            else:
                return None  # The configured page budget cannot prove a complete total.
            more = _has_next(link)
            if (not isinstance(rows, list) or len(rows) > _PER_PAGE
                    or (page > 1 and not rows) or (more and len(rows) != _PER_PAGE)):
                raise CollectError(f"Invalid page of {context}")
            for value in rows:
                record = _object(value, context)
                item_id = _count(record, "id", context)
                if not item_id or item_id in result:
                    raise CollectError(f"Invalid or repeated ID in {context}")
                result[item_id] = record
            if not more:
                return result
            page += 1

    releases = listing(f"{path}/releases", "releases")
    if releases is None:
        return None
    published = {}
    for release_id, release in releases.items():
        if release.get("draft") is True:
            continue
        if release.get("draft") is not False:
            raise CollectError(f"Invalid public release status for {repo}")
        if _day(release.get("published_at"), "a public release") > today:
            raise CollectError(f"GitHub returned a public release dated after the snapshot for {repo}")
        assets = release.get("assets")
        # Recheck missing lists and lists large enough to fill GitHub's default 30-item page.
        if isinstance(assets, list) and len(assets) >= 30:
            assets = None
        published[release_id] = assets
    if sum(assets is None for assets in published.values()) > remaining:
        return None

    seen = set()
    total = 0
    for release_id, embedded in published.items():
        assets = listing(f"{path}/releases/{release_id}/assets", "release assets", embedded)
        if assets is None:
            return None
        for asset_id, asset in assets.items():
            if asset_id in seen:
                raise CollectError(f"Repeated public release asset ID for {repo}")
            seen.add(asset_id)
            state = asset.get("state")
            if state in ("starter", "open"):
                continue  # These represent unfinished uploads, not downloadable files.
            if state != "uploaded":
                raise CollectError(f"Invalid public release asset state for {repo}")
            context = f"a public release asset for {repo}"
            created = _day(asset.get("created_at"), context)
            if created > today:
                raise CollectError(f"GitHub returned a public release asset dated after the snapshot for {repo}")
            downloads = _count(asset, "download_count", context)
            total += downloads
    return total


def _repository_languages(slug, *, token=None):
    langs = _object(_api_json(f"/repos/{slug}/languages", token=token)[0], f"languages for {slug}")
    for lang in langs:
        if not isinstance(lang, str) or not lang or not lang.isprintable():
            raise CollectError(f"Invalid language name for {slug}")
        _count(langs, lang, f"languages for {slug}")
    return dict(sorted(langs.items()))


def _project(slug, today=None, *, token=None):
    today = today or datetime.now(UTC).date()
    path = f"/repos/{slug}"
    data, _ = _api_json(path, allow_404=True, token=token)
    if data is _ABSENT:
        return None
    data = _object(data, f"the public repository {slug}")
    full_name = data.get("full_name")
    if (not repository_parts(full_name) or full_name.casefold() != slug.casefold()
            or data.get("private") is not False or data.get("visibility", "public") != "public"
            or type(data.get("archived")) is not bool):
        raise CollectError(f"Repository is not the expected public repository: {slug}")
    topics = data.get("topics")
    if not valid_topics(topics):
        raise CollectError(f"Invalid public topics for {slug}")
    return {
        "stars": _count(data, "stargazers_count", f"stars for {slug}"),
        "forks": _count(data, "forks_count", f"forks for {slug}"),
        "archived": data["archived"],
        "latest_release": _latest_release(path, slug, token=token),
        "languages": _repository_languages(slug, token=token),
        "topics": topics,
        "downloads": _release_downloads(path, slug, today, token=token),
    }


def _public_repository_id(value):
    repo = _object(value, "a public repository")
    if repo.get("private") is not False or repo.get("visibility", "public") != "public":
        raise CollectError("GitHub returned a repository outside the public scope")
    repo_id = _count(repo, "id", "a public repository")
    if not repo_id:
        raise CollectError("Invalid public repository ID")
    return repo_id


def _has_next(link):
    relations = _LINK_REL.findall(link) if link else []
    if (link and not relations) or relations.count("next") > 1:
        raise CollectError("Invalid GitHub pagination metadata")
    return "next" in relations


def _owned_repositories(login, expected_repos, *, token=None):
    repo_ids = {}
    exclusions = {}
    seen = set()
    stars = 0
    for page in range(1, _OWNED_REPO_PAGES + 1):
        params = urlencode({"type": "owner", "sort": "full_name", "direction": "asc",
                            "per_page": _PER_PAGE, "page": page})
        rows, link = _api_json(f"/users/{login}/repos?{params}", token=token)
        more = _has_next(link)
        if (not isinstance(rows, list) or len(rows) > _PER_PAGE
                or (page > 1 and not rows) or (more and len(rows) != _PER_PAGE)):
            raise CollectError("Invalid page of owned public repositories")
        for value in rows:
            repo_id = _public_repository_id(value)
            owner = _object(value.get("owner"), "a public repository owner").get("login")
            if not valid_login(owner) or owner.casefold() != login.casefold():
                raise CollectError("GitHub returned a repository outside the owned scope")
            name = value.get("name")
            if not _valid_repo_name(name):
                raise CollectError("Invalid owned public repository name")
            slug = f"{login}/{name}".casefold()
            if repo_id in seen or slug in repo_ids:
                raise CollectError("The owned repository list changed during pagination")
            seen.add(repo_id)
            repo_ids[slug] = repo_id
            fork = value.get("fork")
            mirror = value.get("mirror_url", _ABSENT)
            if type(fork) is not bool or (mirror is not None and (not isinstance(mirror, str) or not mirror)):
                raise CollectError(f"Invalid fork or mirror metadata for {slug}")
            if fork or mirror is not None:
                exclusions[slug] = "fork" if fork else "mirror"
            stars += _count(value, "stargazers_count", "an owned public repository")
        if not more:
            if len(seen) != expected_repos:
                raise CollectError("GitHub account and owned public repository totals disagree")
            return stars, repo_ids, exclusions
    raise CollectError("Public repository list exceeds the collection page budget")


def _search_page(kind, query, *, per_page=1, page=1, sort="created"):
    params = urlencode({"q": query, "per_page": per_page, "page": page,
                        "sort": sort, "order": "asc"})
    payload, link = _api_json(f"/search/{kind}?{params}")
    value = _object(payload, "a public GitHub search result")
    if value.get("incomplete_results") is not False:
        raise CollectError("GitHub search results are incomplete")
    total = _count(value, "total_count", "a public GitHub search result")
    available = min(total, _SEARCH_LIMIT)
    offset = (page - 1) * per_page
    items = value.get("items")
    if (not isinstance(items, list) or len(items) != min(per_page, max(0, available - offset))
            or _has_next(link) != (offset + len(items) < available)):
        raise CollectError("GitHub search pagination did not match its reported total")
    return total, items


def _check_author(value, key, login):
    author = _object(value.get(key), "an indexed GitHub author").get("login")
    if not valid_login(author) or author.casefold() != login.casefold():
        raise CollectError("A public GitHub search result did not match the author scope")


def _authored_issues(login, first, today, *, pull_requests, contribution_slugs):
    kind = "pr" if pull_requests else "issue"
    total, rows = _search_page("issues", f"author:{login} is:public is:{kind} created:{first}..{today}",
                               per_page=_PER_PAGE)
    seen = set()
    for value in rows:
        record = _object(value, "an indexed issue or pull request")
        _check_author(record, "user", login)
        item_id = _count(record, "id", "an indexed issue or pull request")
        if not item_id or item_id in seen:
            raise CollectError("GitHub issue or PR search returned an invalid or repeated ID")
        seen.add(item_id)
        pr = record.get("pull_request")
        if (pull_requests and not isinstance(pr, dict)) or (not pull_requests and pr is not None):
            raise CollectError("A public GitHub search result did not match the issue or PR scope")
        if not first <= _day(record.get("created_at"), "an indexed issue or pull request") <= today:
            raise CollectError("GitHub issue or PR search did not match the account lifetime")
        # Validate the repository name before using it in a public API route.
        url = record.get("repository_url")
        prefix = _API + "/repos/"
        slug = url.removeprefix(prefix) if isinstance(url, str) and url.startswith(prefix) else ""
        if not repository_parts(slug):
            raise CollectError("Invalid repository in GitHub issue or PR search")
        contribution_slugs.add(slug.casefold())
    # total_count covers all pages; the preview page only supplies verified repo evidence.
    return total if total < _SEARCH_LIMIT else None


def _add_authored_repositories(slugs, repo_ids, contributions, *, token=None):
    lookups = 0
    for slug in sorted(slugs):
        if slug not in repo_ids:
            if lookups >= _EVIDENCE_REPO_LOOKUPS:
                continue  # This is evidence for an explicitly incomplete lower bound.
            lookups += 1
            payload, _ = _api_json(f"/repos/{slug}", allow_404=True, token=token)
            if payload is _ABSENT:
                continue  # A repository can disappear between search and lookup.
            repo = _object(payload, "a public issue or PR repository")
            name = repo.get("full_name")
            if not isinstance(name, str) or name.casefold() != slug:
                raise CollectError("GitHub issue or PR repository did not match the public search result")
            repo_ids[slug] = _public_repository_id(repo)
        contributions.add(repo_ids[slug])


def _unique_commits(login, first, today, *, canonical_repos=(), contribution_repos=None):
    query = f"author:{login} is:public author-date:{first}T00:00:00Z..{today}T23:59:59Z"
    total, rows = _search_page("commits", query, per_page=_PER_PAGE, sort="author-date")
    if total > _COMMIT_PAGES * _PER_PAGE:
        # total_count counts indexed rows, not distinct commits across repositories.
        return None

    seen = set()
    repo_by_sha = {}
    for page in range(1, (total + _PER_PAGE - 1) // _PER_PAGE + 1):
        if page > 1:
            count, rows = _search_page("commits", query, per_page=_PER_PAGE,
                                       page=page, sort="author-date")
            if count != total:
                raise CollectError("GitHub commit search changed during pagination")
        for value in rows:
            record = _object(value, "an indexed public commit")
            _check_author(record, "author", login)
            repo_id = _public_repository_id(record.get("repository"))
            sha = record.get("sha")
            raw_commit = _object(record.get("commit"), "an indexed commit")
            author = _object(raw_commit.get("author"), "an indexed commit author")
            try:
                stamp = datetime.fromisoformat(author.get("date"))
                if stamp.utcoffset() is None:
                    raise ValueError
            except (TypeError, ValueError):
                raise CollectError("Invalid author timestamp in GitHub commit search") from None
            if (not isinstance(sha, str) or not _COMMIT_SHA.fullmatch(sha)
                    or not first <= stamp.astimezone(UTC).date() <= today):
                raise CollectError("GitHub commit search did not match the account lifetime")
            key = (repo_id, sha)
            if key in seen:
                raise CollectError("GitHub commit search repeated a row during pagination")
            seen.add(key)
            repo_by_sha[sha] = None if sha in repo_by_sha else repo_id
    if contribution_repos is not None:
        # A detached/mirrored copy doesn't prove activity in another repository.
        contribution_repos.update(repo_id for repo_id in repo_by_sha.values()
                                  if repo_id in canonical_repos)
    return len(repo_by_sha)


def _contribution_repo(event):
    kind = event.get("type")
    if not isinstance(kind, str) or not kind:
        raise CollectError("Invalid event type in GitHub public Events")
    if kind not in ("PushEvent", "PullRequestEvent", "IssuesEvent"):
        return None
    payload = _object(event.get("payload"), "a public contribution event")
    if kind == "PushEvent":
        ref = payload.get("ref")
        if not isinstance(ref, str) or not ref:
            raise CollectError("Missing push ref in GitHub public Events")
        if not ref.startswith("refs/heads/") or ref == "refs/heads/":
            return None
        head = payload.get("head")
        if head is None:
            return None
        if not isinstance(head, str) or not _COMMIT_SHA.fullmatch(head):
            raise CollectError("Invalid push head in GitHub public Events")
        if not head.strip("0"):
            return None
    else:
        action = payload.get("action")
        if not isinstance(action, str) or not action:
            raise CollectError("Missing action in GitHub public Events")
        if action != "opened":
            return None
    repo = _object(event.get("repo"), "a public event repository")
    repo_id = _count(repo, "id", "a public event repository")
    if not repo_id:
        raise CollectError("Invalid public event repository ID")
    return repo_id


def _event_repositories(login, token, *, first, today):
    """Collect public repository evidence from the available Events feed."""
    repositories = set()
    seen = {}
    for page in range(1, _MAX_PAGES + 1):
        route = f"/users/{login}/events/public?per_page={_PER_PAGE}&page={page}"
        events, link = _api_json(route, token=token)
        if not isinstance(events, list) or len(events) > _PER_PAGE:
            raise CollectError("Invalid page in the GitHub public Events feed")
        for record in events:
            event = _object(record, "a public event")
            actor = _object(event.get("actor"), "a public event actor").get("login")
            event_id = event.get("id")
            if (event.get("public") is not True or not valid_login(actor)
                    or actor.casefold() != login.casefold()
                    or not isinstance(event_id, str) or not event_id):
                raise CollectError("GitHub Events response did not match the public account scope")
            stamp = event.get("created_at")
            day = _day(stamp, "a public event")
            repo_id = _contribution_repo(event) if first <= day <= today else None
            evidence = (stamp, repo_id)
            if event_id in seen:
                if seen[event_id] != evidence:
                    raise CollectError("Conflicting events in the GitHub public Events feed")
                continue  # A moving feed can overlap between pages.
            seen[event_id] = evidence
            if repo_id is not None:
                repositories.add(repo_id)
        # The Link header supplies the continuation indicator, not a URL we follow.
        relations = _LINK_REL.findall(link) if link else []
        if link and not relations:
            raise CollectError("Invalid pagination metadata in the GitHub Events feed")
        if "next" not in relations:
            break
        if not events:
            raise CollectError("An empty GitHub Events page advertised another page")
    # The feed is limited to recent events, so this is evidence for a lower bound.
    return repositories


def _stats(account, token, *, today=None):
    today = today or datetime.now(UTC).date()
    login = account["login"]
    first = date.fromisoformat(account["created_at"])
    if first > today:
        raise CollectError("The Stats window ends before the GitHub account was created")
    contribution_repos = _event_repositories(login, token, first=first, today=today)
    contribution_slugs = set()
    stars, repo_ids, exclusions = _owned_repositories(login, account["public_repos"], token=token)
    originals = {slug: rid for slug, rid in repo_ids.items() if slug not in exclusions}
    commits = _unique_commits(login, first, today, canonical_repos=set(originals.values()),
                              contribution_repos=contribution_repos)
    prs = _authored_issues(login, first, today, pull_requests=True, contribution_slugs=contribution_slugs)
    issues = _authored_issues(login, first, today, pull_requests=False, contribution_slugs=contribution_slugs)
    _add_authored_repositories(contribution_slugs, repo_ids, contribution_repos, token=token)
    stats = {
        "start": first.isoformat(), "end": today.isoformat(),
        "stars": stars, "commits": commits, "prs": prs, "issues": issues,
        "contributed_to": len(contribution_repos) or None,
    }
    return stats, tuple(originals), exclusions


def collect(config: dict, token: str | None = None, *, workflow_repo: str | None = None) -> dict:
    """Return one complete snapshot or raise CollectError; never write files.

    Only set workflow_repo with the built-in token for that repository.
    Search and the contribution calendar always use anonymous requests.
    """
    if token is not None and (not isinstance(token, str) or not token
                              or any(not 33 <= ord(c) <= 126 for c in token)):
        raise CollectError("Invalid GitHub token")
    today = datetime.now(UTC).date()
    try:
        name, featured = configured_projects(config)
    except ValueError as error:
        raise CollectError(str(error)) from error

    def project_token(slug):
        # GITHUB_TOKEN cannot read private data outside its workflow repository.
        return token if workflow_repo and slug.casefold() != workflow_repo.casefold() else None

    account = _account(name, token)
    projects = {}
    for entry in featured.values():
        slug = entry["repo"]
        project = _project(slug, today, token=project_token(slug))
        if project is not None:
            projects[slug] = project
    stats, originals, exclusions = _stats(account, token, today=today)
    featured_languages = {slug.casefold(): facts["languages"] for slug, facts in projects.items()}
    # The owned list has verified public visibility, including for the workflow repository.
    owned_languages = {
        slug: featured_languages[slug] if slug in featured_languages
        else _repository_languages(slug, token=token if workflow_repo else None)
        for slug in originals
    }
    contributions = _profile_contributions(name, today)
    return {"account": account, "projects": projects, "stats": stats,
            "contributions": contributions, "owned_languages": owned_languages,
            "language_exclusions": exclusions}
