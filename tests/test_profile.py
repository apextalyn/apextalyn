"""Offline checks for the generated profile and its expandable project list."""

import calendar
import copy
from datetime import date, timedelta
from email.message import Message
from io import BytesIO, StringIO
from pathlib import Path
import struct
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.response import addinfourl
import xml.etree.ElementTree as ET

from scripts import preview, refresh, render
from scripts import collect as github
from scripts.collect import CollectError, parse_contributions


def calendar_fixture(days):
    heading = sum(days.values())
    parts = [f'<h2 id="js-contribution-activity-description">{heading} contributions in the last year</h2>',
             '<table class="ContributionCalendar-grid"><tbody><tr>']
    for i, (day, count) in enumerate(days.items()):
        n = day.day
        ending = "th" if 11 <= n <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        amount = "No" if not count else str(count)
        word = "contribution" if count == 1 else "contributions"
        parts.append(f'<td class="ContributionCalendar-day" id="day-{i}" data-date="{day}" data-level="4"></td>'
                     f'<tool-tip for="day-{i}">{amount} {word} on {calendar.month_name[day.month]} {n}{ending}.</tool-tip>')
    return "".join(parts) + "</tr></tbody></table>"


class Sources(unittest.TestCase):
    @staticmethod
    def rate_response(code, headers, body=b""):
        message = Message()
        for key, value in headers.items():
            message[key] = value
        return HTTPError("https://api.github.com/search/issues", code, "Forbidden", message, BytesIO(body))

    def test_api_retries_short_primary_and_secondary_limits(self):
        for code, headers, body, delay in (
            (429, {"Retry-After": "7"}, b"", 7),
            (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1030"}, b"", 30),
            (403, {"X-RateLimit-Remaining": "3"}, b'{"message":"Secondary rate limit"}', 60),
        ):
            with self.subTest(code=code, headers=headers):
                error = self.rate_response(code, headers, body)
                success_headers = Message()
                success_headers["Content-Type"] = "application/json"
                success = addinfourl(BytesIO(b'{"total_count": 0}'), success_headers, error.url, 200)
                with (patch.object(github._HTTP, "open", side_effect=[error, success]) as open_request,
                      patch.object(github, "sleep") as wait, patch.object(github, "time", return_value=1000)):
                    self.assertEqual(github._api_json("/search/issues"), ({"total_count": 0}, None))
                wait.assert_called_once_with(delay)
                self.assertEqual(open_request.call_count, 2)
                self.assertTrue(error.fp.closed)

    def test_api_does_not_retry_forbidden_or_wait_through_long_limits(self):
        for headers, body, expected in (
            ({"X-RateLimit-Remaining": "3"}, b'{"message":"Forbidden"}', "returned HTTP 403"),
            ({"Retry-After": "600"}, b"", "retry deferred"),
            ({"X-RateLimit-Remaining": "0"}, b"", "retry deferred"),
        ):
            with self.subTest(headers=headers):
                error = self.rate_response(403, headers, body)
                with (patch.object(github._HTTP, "open", side_effect=error) as open_request,
                      patch.object(github, "sleep") as wait):
                    with self.assertRaisesRegex(CollectError, expected):
                        github._api_json("/search/issues")
                open_request.assert_called_once()
                wait.assert_not_called()

    def test_api_stops_after_the_retry_is_rate_limited(self):
        errors = [self.rate_response(429, {"Retry-After": "5"}) for _ in range(2)]
        with (patch.object(github._HTTP, "open", side_effect=errors) as open_request,
              patch.object(github, "sleep") as wait):
            with self.assertRaisesRegex(CollectError, "persisted after a retry"):
                github._api_json("/search/issues")
        self.assertEqual(open_request.call_count, 2)
        wait.assert_called_once_with(5)

    def test_calendar_keeps_exact_days_and_drops_week_padding(self):
        start, end = date(2023, 3, 1), date(2024, 2, 29)
        padding = start - timedelta(days=1)
        days = {padding + timedelta(days=n): 0 for n in range((end-padding).days+1)}
        days[padding], days[start], days[end] = 90, 1, 4
        profile = parse_contributions(calendar_fixture(days), end)
        self.assertEqual((profile["start"], profile["end"]), (start.isoformat(), end.isoformat()))
        self.assertEqual(len(profile["days"]), 366)
        self.assertEqual(sum(profile["days"]), 5)
        self.assertEqual((profile["days"][0], profile["days"][-1]), (1, 4))
        del days[start]
        with self.assertRaises(CollectError):
            parse_contributions(calendar_fixture(days), end)

    def test_project_counts_do_not_reset_in_january(self):
        slug = "example/older-project"
        path = f"/repos/{slug}"
        payloads = {
            path: {"full_name": slug, "private": False, "archived": False,
                   "topics": [], "created_at": "2022-01-01T00:00:00Z",
                   "stargazers_count": 45, "forks_count": 8},
            path + "/languages": {"Lua": 12},
            path + "/releases?per_page=100&page=1": [
                {"id": 10, "draft": False, "published_at": "2025-12-30T00:00:00Z"},
                {"id": 11, "draft": False, "published_at": "2026-01-01T00:00:00Z"},
            ],
            path + "/releases/10/assets?per_page=100&page=1": [
                {"id": 100, "state": "uploaded", "created_at": "2025-12-30T00:00:00Z", "download_count": 200}],
            path + "/releases/11/assets?per_page=100&page=1": [
                {"id": 101, "state": "uploaded", "created_at": "2026-01-01T00:00:00Z", "download_count": 3}],
        }
        payloads[path + "/releases/latest"] = github._ABSENT
        payloads[path + "/releases?per_page=1"] = []

        config = {"account": "example", "projects": [{"repo": slug}]}
        for workflow_repo, expected in ((None, None), (slug.upper(), None), ("example/example", "fixture-token")):
            with (self.subTest(workflow_repo=workflow_repo),
                  patch.object(github, "datetime", wraps=github.datetime) as clock,
                  patch.object(github, "_api_json", side_effect=lambda route, **kw: (payloads[route], None)) as api,
                  patch.object(github, "_account", return_value={}),
                  patch.object(github, "_stats", return_value=({}, (slug,), {})),
                  patch.object(github, "_profile_contributions", return_value=None)):
                clock.now.return_value = github.datetime(2026, 1, 2)
                data = github.collect(config, token="fixture-token", workflow_repo=workflow_repo)["projects"][slug]
                self.assertEqual((data["stars"], data["forks"], data["downloads"]), (45, 8, 203))
                self.assertCountEqual([call.args[0] for call in api.call_args_list], payloads.keys())
                for call in api.call_args_list:
                    self.assertEqual(call.kwargs.get("token"), expected, call.args[0])

    def test_missing_public_project_is_omitted_but_other_errors_propagate(self):
        config = {"account": "example", "projects": [{"repo": "example/missing"}]}
        with (patch.object(github, "_account", return_value={}),
              patch.object(github, "_stats", return_value=({}, (), {})),
              patch.object(github, "_profile_contributions", return_value={}),
              patch.object(github._HTTP, "open", side_effect=self.rate_response(404, {})) as request):
            self.assertEqual(github.collect(config)["projects"], {})
            request.assert_called_once()
            self.assertEqual(request.call_args.args[0].full_url, "https://api.github.com/repos/example/missing")
        with patch.object(github, "_api_json", side_effect=CollectError("GitHub unavailable")):
            with self.assertRaisesRegex(CollectError, "unavailable"):
                github._project("example/missing")

    def test_release_downloads_distinguish_empty_from_incomplete(self):
        release = {"id": 10, "draft": False, "published_at": "2026-01-01T00:00:00Z"}
        for pages in ([([], None)], [([release], None), ([], None)],
                      [([release], None), ([{"id": 20, "state": "open"}], None)]):
            with self.subTest(pages=pages), patch.object(github, "_api_json", side_effect=pages):
                self.assertEqual(github._release_downloads("/repos/example/repo", "example/repo",
                                                           date(2026, 1, 2)), 0)
        with (patch.object(github, "_DOWNLOAD_PAGE_BUDGET", 1),
              patch.object(github, "_api_json", return_value=([release], None))):
            self.assertIsNone(github._release_downloads("/repos/example/repo", "example/repo",
                                                       date(2026, 1, 2)))

    def test_downloads_use_embedded_assets_across_release_pages(self):
        stamp = "2026-01-01T00:00:00Z"
        releases = [
            {"id": i, "draft": False, "published_at": stamp,
             "assets": [{"id": i, "state": "uploaded", "created_at": stamp, "download_count": 2}]}
            for i in range(1, 102)
        ]
        pages = [(releases[:100], '<page2>; rel="next"'), (releases[100:] + [{"id": 102, "draft": True}], None)]
        with patch.object(github, "_api_json", side_effect=pages) as api:
            self.assertEqual(github._release_downloads("/repos/example/repo", "example/repo",
                                                       date(2026, 1, 2)), 202)
            self.assertEqual(api.call_count, 2)

    def test_downloads_recheck_a_full_asset_page_without_publishing_a_partial_sum(self):
        stamp = "2026-01-01T00:00:00Z"
        assets = [{"id": i, "state": "uploaded", "created_at": stamp, "download_count": 1}
                  for i in range(1, 102)]
        release = {"id": 10, "draft": False, "published_at": stamp, "assets": assets[:30]}
        pages = [([release], None), (assets[:100], '<page2>; rel="next"'), (assets[100:], None)]
        for budget, expected in ((2, None), (3, 101)):
            with (self.subTest(budget=budget), patch.object(github, "_DOWNLOAD_PAGE_BUDGET", budget),
                  patch.object(github, "_api_json", side_effect=pages) as api):
                self.assertEqual(github._release_downloads("/repos/example/repo", "example/repo",
                                                           date(2026, 1, 2)), expected)
                self.assertEqual(api.call_count, budget)

    def test_cleanup_recognizes_only_its_generated_files(self):
        with tempfile.TemporaryDirectory(prefix=".profile-test-", dir=refresh.ROOT) as folder:
            root = Path(folder)
            generated = root / refresh.CARD_DIR
            generated.mkdir(parents=True)
            valid = generated / "project-1-old-dark.svg"
            valid.write_bytes(refresh.CARD_MARKER + b"<svg/>")
            unrelated = generated / "user-note.svg"
            unrelated.write_bytes(b"<svg/>")
            with patch.object(refresh, "ROOT", root):
                name = f"{refresh.CARD_DIR}/{valid.name}"
                self.assertEqual(refresh.current_outputs({}), {name: valid.read_bytes()})
                valid.write_bytes(b"<svg/>")
                for planned in ({}, {name: refresh.CARD_MARKER + b"<svg/>"}):
                    with self.assertRaisesRegex(ValueError, "unrecognized SVG"):
                        refresh.current_outputs(planned)
                self.assertEqual(valid.read_bytes(), b"<svg/>")
                self.assertEqual(unrelated.read_bytes(), b"<svg/>")

    def test_failed_publication_restores_replaced_created_and_obsolete_files(self):
        card = refresh.CARD_MARKER + b"<svg/>"
        original = {"README.md": b"old", refresh.SNAPSHOT: b"old",
                    "assets/generated/activity.svg": card, "assets/generated/stats.svg": card,
                    "assets/generated/stats-still.svg": card}
        planned = {"README.md": b"new", refresh.SNAPSHOT: b"new",
                   "assets/generated/activity.svg": card + b"\n", "assets/generated/languages.svg": card}
        for operation, target in (("replace", refresh.SNAPSHOT), ("unlink", "assets/generated/stats.svg")):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for name, blob in original.items():
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / name).write_bytes(blob)
                method = getattr(Path, operation)

                def fail(path, *args, **kwargs):
                    if (args[0] if operation == "replace" else path) == root / target:
                        raise PermissionError("locked output")
                    return method(path, *args, **kwargs)

                with patch.object(refresh, "ROOT", root), patch.object(Path, operation, fail):
                    with self.assertRaisesRegex(PermissionError, "locked output"):
                        refresh.publish(planned, refresh.current_outputs(planned), original.keys() | planned.keys())
                self.assertEqual({p.relative_to(root).as_posix(): p.read_bytes()
                                  for p in root.rglob("*") if p.is_file()}, original)
                self.assertFalse(list(root.glob(".refresh-*")))

    def test_failed_final_cleanup_reports_the_directory_and_keeps_updated_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            readme = root / "README.md"
            readme.write_bytes(b"old")
            with (patch.object(refresh, "ROOT", root),
                  patch.object(refresh.shutil, "rmtree", side_effect=PermissionError("locked"))):
                with self.assertRaisesRegex(RuntimeError, r"updated.*\.refresh-.*locked"):
                    refresh.publish({"README.md": b"new"}, {"README.md": b"old"}, {"README.md"})
            self.assertEqual(readme.read_bytes(), b"new")


class LifetimeStats(unittest.TestCase):
    def test_account_lifetime_includes_previous_year_and_deduplicates_repositories(self):
        login = "fixture-owner"
        first, today = "2025-12-05", date(2026, 1, 5)
        old, fresh = "2025-12-12T12:00:00Z", "2026-01-04T12:00:00Z"

        def repository(i, slug, stars=0):
            owner, name = slug.split("/")
            return {"id": i, "full_name": slug, "owner": {"login": owner}, "name": name,
                    "private": False, "visibility": "public", "fork": False, "mirror_url": None,
                    "stargazers_count": stars, "created_at": old}

        primary = repository(11, f"{login}/existing", 2)
        second = repository(12, f"{login}/other", 3)
        external = repository(13, "fixture-org/public")
        mirror = repository(14, "fixture-org/mirror")
        fork = dict(repository(15, f"{login}/public", 1), fork=True)
        owned_mirror = dict(repository(16, f"{login}/copy"), mirror_url="https://example.org/copy")

        def commit(char, repo, stamp):
            return {"author": {"login": login}, "repository": repo, "sha": char * 40,
                    "commit": {"author": {"date": stamp}}}

        def item(i, repo, pr=False):
            return {"id": i, "user": {"login": login}, "created_at": old,
                    "repository_url": "https://api.github.com/repos/" + repo["full_name"],
                    **({"pull_request": {}} if pr else {})}

        def api(route, **kw):
            parts = urlsplit(route)
            query = parse_qs(parts.query)
            self.assertIsNone(kw.get("token"))
            if parts.path.endswith("/events/public"):
                event = {"id": "41", "public": True, "actor": {"login": login}, "created_at": fresh,
                         "type": "PushEvent", "repo": {"id": 11},
                         "payload": {"head": "f" * 40, "ref": "refs/heads/main"}}
                watch = {**event, "id": "42", "type": "WatchEvent", "repo": {"id": 99}}
                fork_event = {**event, "id": "43", "type": "ForkEvent", "repo": {"id": 98}}
                return [event, watch, fork_event], None
            if parts.path == f"/users/{login}/repos":
                return [primary, second, fork, owned_mirror], None
            if parts.path == "/repos/fixture-org/public":
                return external, None
            if parts.path == "/search/commits":
                self.assertEqual(query["q"], [f"author:{login} is:public author-date:{first}T00:00:00Z..{today}T23:59:59Z"])
                items = [commit("a", primary, old), commit("b", primary, old),
                         commit("b", mirror, old), commit("c", second, fresh),
                         commit("d", fork, fresh), commit("e", owned_mirror, fresh)]
            elif parts.path == "/search/issues":
                pr = "is:pr" in query["q"][0]
                self.assertTrue(query["q"][0].endswith(f"created:{first}..{today}"))
                self.assertTrue(f"author:{login} is:public" in query["q"][0])
                items = ([item(101, external, pr=True), item(104, external, pr=True)] if pr
                         else [item(102, external), item(103, second)])
            else:
                self.fail(f"unexpected API call (lifetime stars do not fetch timestamps): {route}")
            return {"total_count": len(items), "incomplete_results": False, "items": items}, None

        with patch.object(github, "_api_json", side_effect=api) as api_calls:
            stats, originals, exclusions = github._stats(
                {"login": login, "created_at": first, "public_repos": 4}, None, today=today)
        self.assertEqual(set(originals), {primary["full_name"], second["full_name"]})
        self.assertEqual(exclusions, {fork["full_name"]: "fork", owned_mirror["full_name"]: "mirror"})
        self.assertEqual(stats, {"start": first, "end": str(today), "stars": 6,
                                 "commits": 5, "prs": 2, "issues": 2, "contributed_to": 3})
        self.assertEqual(sum(c.args[0] == "/repos/fixture-org/public" for c in api_calls.call_args_list), 1)

    def test_only_actions_authenticates_verified_public_language_requests(self):
        login = "fixture-owner"
        repos = [{"id": i, "name": f"repo-{i}", "owner": {"login": login},
                  "private": False, "visibility": "public", "fork": False, "mirror_url": None,
                  "stargazers_count": 0} for i in range(1, 61)]
        requests = []

        def api(path, **kwargs):
            token = kwargs.get("token")
            requests.append((path, token))
            if path == f"/users/{login}":
                return {"login": login, "created_at": "2020-01-01T00:00:00Z",
                        "public_repos": len(repos), "followers": 0, "following": 0}, None
            if path.startswith(f"/users/{login}/repos?"):
                return repos, None
            if path.startswith(f"/users/{login}/events/public?"):
                return [], None
            if path.startswith("/search/"):
                return {"total_count": 0, "incomplete_results": False, "items": []}, None
            if path.endswith("/languages"):
                return {"Lua": 10}, None
            self.fail(f"unexpected route: {path}")

        with (patch.object(github, "_api_json", side_effect=api),
              patch.object(github, "_profile_contributions", return_value=None)):
            snapshot = github.collect({"account": login, "projects": []}, token="fixture-token")
        self.assertEqual(len(snapshot["owned_languages"]), 60)
        for path, token in requests:
            expected = "fixture-token" if path.startswith("/users/") else None
            self.assertEqual(token, expected, path)

        requests.clear()
        repos[1]["fork"] = True
        repos[2]["mirror_url"] = "https://example.org/mirror"
        with (patch.object(github, "_api_json", side_effect=api),
              patch.object(github, "_profile_contributions", return_value=None)):
            snapshot = github.collect({"account": login, "projects": []}, token="fixture-token",
                                      workflow_repo=f"{login}/repo-1")
        self.assertEqual(len(snapshot["owned_languages"]), 58)
        self.assertEqual(snapshot["language_exclusions"], {f"{login}/repo-2": "fork", f"{login}/repo-3": "mirror"})
        self.assertEqual([(path, token) for path, token in requests if path.endswith("/languages")],
                         [(f"/repos/{slug}/languages", "fixture-token") for slug in snapshot["owned_languages"]])

        requests.clear()
        repos[0]["private"] = True
        with (patch.object(github, "_api_json", side_effect=api),
              patch.object(github, "_profile_contributions", return_value=None)):
            with self.assertRaisesRegex(CollectError, "outside the public scope"):
                github.collect({"account": login, "projects": []}, token="fixture-token")
        self.assertFalse(any(path.endswith("/languages") for path, _ in requests))

    def test_incomplete_ownership_data_cannot_be_used_as_language_coverage(self):
        repo = {"id": 1, "name": "sample", "private": False, "owner": {"login": "owner"},
                "stargazers_count": 0}
        for flags in ({"fork": False}, {"mirror_url": None}, {"fork": 0, "mirror_url": None}):
            with self.subTest(flags=flags), patch.object(github, "_api_json", return_value=([repo | flags], None)):
                with self.assertRaisesRegex(CollectError, "fork or mirror"):
                    github._owned_repositories("owner", 1)

    def test_language_rate_limit_stops_refresh_before_publication(self):
        with (patch("sys.argv", ["refresh.py", "--refresh"]), patch("sys.stderr", new_callable=StringIO) as stderr,
              patch.dict("os.environ", {}, clear=True), patch.object(refresh, "publish") as write,
              patch.object(refresh, "read_json", return_value={"account": "owner", "projects": []}),
              patch.object(github, "_account", return_value={}),
              patch.object(github, "_stats", return_value=({}, ("owner/one", "owner/two"), {})),
              patch.object(github, "_repository_languages",
                           side_effect=[{"Lua": 100}, github.RateLimitError("GitHub rate limit")]),
              patch.object(github, "_profile_contributions", return_value=None)):
            with self.assertRaises(SystemExit) as stopped:
                refresh.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("GitHub rate limit", stderr.getvalue())
        write.assert_not_called()

    def test_event_repositories_deduplicate_overlapping_pages(self):
        event = {"id": "1", "public": True, "actor": {"login": "owner"},
                 "created_at": "2026-01-03T12:00:00Z", "type": "PushEvent",
                 "repo": {"id": 10}, "payload": {"ref": "refs/heads/main", "head": "a" * 40}}
        second = {**event, "id": "2", "repo": {"id": 20}}
        with patch.object(github, "_api_json", side_effect=[
            ([event], '<https://api.github.com/next>; rel="next"'), ([event, second], None),
        ]):
            self.assertEqual(github._event_repositories("owner", None, first=date(2026, 1, 1),
                                                        today=date(2026, 1, 4)), {10, 20})
        with patch.object(github, "_api_json", side_effect=[
            ([event], '<https://api.github.com/next>; rel="next"'), ([{**event, "repo": {"id": 20}}], None),
        ]):
            with self.assertRaisesRegex(CollectError, "Conflicting events"):
                github._event_repositories("owner", None, first=date(2026, 1, 1), today=date(2026, 1, 4))

    def test_search_caps_and_incomplete_results_do_not_fake_totals(self):
        first, today = date(2025, 12, 5), date(2026, 1, 4)
        limit = github._COMMIT_PAGES * github._PER_PAGE
        with patch.object(github, "_search_page", return_value=(limit+1, [{}]*github._PER_PAGE)):
            self.assertIsNone(github._unique_commits("fixture-owner", first, today))
        row = {"user": {"login": "fixture-owner"}, "created_at": "2025-12-10T00:00:00Z",
               "repository_url": "https://api.github.com/repos/fixture-org/public"}
        proof = set()
        with patch.object(github, "_search_page", return_value=(github._SEARCH_LIMIT,
                          [{**row, "id": i+1} for i in range(github._PER_PAGE)])):
            self.assertIsNone(github._authored_issues("fixture-owner", first, today,
                                                      pull_requests=False, contribution_slugs=proof))
        self.assertEqual(proof, {"fixture-org/public"})
        for payload in ({"incomplete_results": True, "total_count": 0, "items": []},
                        {"incomplete_results": False, "total_count": 1, "items": []}):
            with patch.object(github, "_api_json", return_value=(payload, None)):
                with self.assertRaises(CollectError):
                    github._search_page("issues", "public fixture")

    def test_rate_limit_retains_last_files(self):
        with (patch("sys.argv", ["refresh.py", "--refresh"]), patch("sys.stderr", new_callable=StringIO) as stderr,
              patch.dict("os.environ", {"PROFILE_READ_TOKEN": "fixture-token"}, clear=True)):
            with patch.object(refresh, "collect", side_effect=CollectError("GitHub returned HTTP 429")) as collect:
                with patch.object(refresh, "publish") as write:
                    with self.assertRaises(SystemExit) as stopped:
                        refresh.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("HTTP 429", stderr.getvalue())
        write.assert_not_called()
        collect.assert_called_once_with(refresh.read_json(refresh.CONFIG), token="fixture-token")


class Preview(unittest.TestCase):
    def test_capture_accepts_three_cards_and_rejects_an_unloaded_image(self):
        width, height = 390, 600
        png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">2I", width, height)
        with tempfile.TemporaryDirectory(prefix=".profile-test-", dir=refresh.ROOT) as folder:
            scratch = Path(folder)
            (scratch / "profile-light.png").write_bytes(png)
            for loaded in (3, 2):
                dom = f'<html data-preview-width="{width}" data-preview-height="{height}" data-preview-images="{loaded}/3">'.encode()
                results = [CompletedProcess([], 0, stdout=dom), CompletedProcess([], 0)]
                with self.subTest(loaded=loaded), patch.object(preview.subprocess, "run", side_effect=results):
                    if loaded == 3:
                        self.assertEqual(preview.capture("chrome", width, {}, scratch, "", "light"), (png, height))
                    else:
                        with self.assertRaisesRegex(RuntimeError, "did not load every profile image"):
                            preview.capture("chrome", width, {}, scratch, "", "light")

            dom = f'<html data-preview-width="500" data-preview-height="{height}" data-preview-images="3/3">'.encode()
            with patch.object(preview.subprocess, "run", return_value=CompletedProcess([], 0, stdout=dom)):
                with self.assertRaisesRegex(RuntimeError, "requested viewport width"):
                    preview.capture("chrome", width, {}, scratch, "", "light")


class Profile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repo = "example/project"
        cls.config = {"account": "example", "projects": [{
            "repo": repo, "title": "Project", "summary": "Example project", "tags": ["factorio"],
            "image": "assets/source/aether-architect-logo.png", "image_alt": "Project logo", "image_fit": "contain",
        }]}
        cls.snapshot = {
            "account": {"login": "example", "created_at": "2025-12-05", "public_repos": 1},
            "projects": {repo: {"archived": False, "stars": 2, "forks": 0, "downloads": 3,
                                "topics": ["factorio"], "languages": {"Lua": 100, "Python": 10},
                                "latest_release": {"tag": "v1.0", "url": f"https://github.com/{repo}/releases/tag/v1.0"}}},
            "owned_languages": {repo: {"Lua": 100, "Python": 10}},
            "stats": {"start": "2025-12-05", "end": "2026-12-21", "stars": 2, "commits": 4,
                      "prs": 0, "issues": 0, "contributed_to": 1},
            "contributions": {"start": "2025-12-22", "end": "2026-12-21", "days": [0]*364 + [1]},
        }

    def test_refresh_and_check_in_an_empty_checkout(self):
        config = copy.deepcopy(self.config)
        for project in config["projects"]:
            project["image"] = ""
        with tempfile.TemporaryDirectory(prefix=".profile-test-", dir=refresh.ROOT) as folder:
            root = Path(folder)
            (root / refresh.CONFIG).write_bytes(refresh.json_bytes(config))
            with (patch.object(refresh, "ROOT", root),
                  patch.object(refresh, "collect", return_value=self.snapshot) as collect,
                  patch("sys.stdout", new_callable=StringIO),
                  patch.dict("os.environ", {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "example/example",
                                            "PROFILE_ACTIONS_TOKEN": "fixture-token"})):
                with patch("sys.argv", ["refresh.py", "--refresh"]):
                    refresh.main()
                with patch("sys.argv", ["refresh.py", "--check"]):
                    refresh.main()
            collect.assert_called_once_with(config, token="fixture-token", workflow_repo="example/example")
            self.assertEqual((root / refresh.SNAPSHOT).read_bytes(), refresh.json_bytes(self.snapshot))
            self.assertIn(b"1 contribution in 2026", (root / "README.md").read_bytes())

    def test_saved_outputs_are_current_and_inert(self):
        config = refresh.read_json(refresh.CONFIG)
        snapshot = refresh.read_json(refresh.SNAPSHOT)
        files = refresh.outputs(config, snapshot)
        self.assertEqual(refresh.outputs(config, snapshot), files)
        self.assertIn("README.md", files)
        for name, contents in files.items():
            with self.subTest(path=name):
                self.assertEqual((refresh.ROOT / name).read_bytes(), contents)
                if name.endswith(".svg"):
                    root = ET.fromstring(contents)
                    self.assertTrue(root.tag.endswith("}svg"))
                    self.assertTrue(contents.startswith(refresh.CARD_MARKER))
                    self.assertFalse(any(
                        el.tag.rsplit("}", 1)[-1] in {"script", "foreignObject"} for el in root.iter()
                    ))

    def test_invalid_project_names_fail_before_fetch_and_during_offline_checks(self):
        for slug in ("owner-/repo", "-owner/repo", "owner/..", "owner/name/extra", "a" * 40 + "/repo",
                     "Example/Project", None):
            config = copy.deepcopy(self.config)
            config["projects"].append({"repo": slug})
            with self.subTest(slug=slug), patch.object(github, "_account", side_effect=AssertionError):
                with self.assertRaises(CollectError):
                    github.collect(config)
                with self.assertRaises(ValueError):
                    refresh.outputs(config, self.snapshot)

    def test_only_a_list_can_configure_an_empty_profile(self):
        snapshot = {**self.snapshot, "projects": {}}
        for projects in ({}, "", None):
            config = {**self.config, "projects": projects}
            with self.subTest(projects=projects), patch.object(github, "_account", side_effect=AssertionError):
                with self.assertRaises(CollectError):
                    github.collect(config)
                with self.assertRaises(ValueError):
                    refresh.outputs(config, snapshot)
        self.assertIn("README.md", refresh.outputs({**self.config, "projects": []}, snapshot))

    def test_public_topics_follow_the_same_rules_in_both_paths(self):
        slug = "example/project"
        for fields in ({}, {"topics": None}, {"topics": [[]]}, {"topics": ["-tag"]},
                       {"topics": ["x", "x"]}, {"topics": ["a" * 51]}, {"topics": [str(i) for i in range(21)]}):
            data = {"full_name": slug, "private": False, "archived": False, **fields}
            snapshot = copy.deepcopy(self.snapshot)
            del snapshot["projects"][slug]["topics"]
            snapshot["projects"][slug].update(fields)
            with self.subTest(fields=fields), patch.object(github, "_api_json", return_value=(data, None)):
                with self.assertRaisesRegex(CollectError, "topics"):
                    github._project(slug)
                with self.assertRaisesRegex(ValueError, "topics"):
                    refresh.outputs(self.config, snapshot)

    def test_release_links_validate_the_same_repo_and_tag_in_both_paths(self):
        slug = "example/project"
        prefix = f"https://github.com/{slug}/releases/tag/"
        data = {"tag_name": "v1.0", "published_at": "2026-01-01T00:00:00Z", "draft": False}
        with patch.object(github, "_api_json", return_value=(data, None)):
            for url in (prefix + "v1.\n0", prefix.replace("/tag/", "/%74ag/") + "v1.0",
                        prefix + "v1.0?draft", prefix + "v1.1", prefix.replace("example", "other") + "v1.0"):
                with self.subTest(url=url):
                    data["html_url"] = url
                    with self.assertRaises(CollectError):
                        github._latest_release(f"/repos/{slug}", slug)
                    with self.assertRaises(ValueError):
                        render._released_url(slug, {"tag": "v1.0", "url": url})
            data.update(tag_name="build/v1+2", html_url=prefix + "build%2Fv1%2B2")
            release = github._latest_release(f"/repos/{slug}", slug)
            self.assertEqual(render._released_url(slug, release), ("build/v1+2", prefix + "build/v1%2B2"))

    def test_snapshot_rejects_unlisted_and_duplicate_projects(self):
        for slug in ("example/other", "Example/Project"):
            snapshot = copy.deepcopy(self.snapshot)
            snapshot["projects"][slug] = snapshot["projects"]["example/project"]
            with self.subTest(slug=slug), self.assertRaisesRegex(ValueError, "unlisted or duplicate"):
                refresh.outputs(self.config, snapshot)

    def test_repository_case_can_change_without_refreshing(self):
        config = copy.deepcopy(self.config)
        config["projects"][0]["repo"] = "Example/Project"
        self.assertIn(b"https://github.com/Example/Project", refresh.outputs(config, self.snapshot)["README.md"])

    def test_only_stats_card_changes_when_public_stats_change(self):
        snapshot = copy.deepcopy(self.snapshot)
        later = date.fromisoformat(self.snapshot["stats"]["end"]) + timedelta(days=40)
        snapshot["stats"].update(end=str(later), stars=17, commits=3, prs=0,
                                 issues=None, contributed_to=2)
        baseline = refresh.outputs(self.config, self.snapshot)
        changed = refresh.outputs(self.config, snapshot)
        stats_files = {f"assets/generated/stats{suffix}.svg" for suffix in ("", "-still")}
        self.assertEqual(changed.keys(), baseline.keys())
        for path, contents in baseline.items():
            if path not in stats_files | {"README.md"}:
                self.assertEqual(contents, changed[path], path)
        for path in stats_files:
            svg = ET.fromstring(changed[path])
            labels = [node.text for node in svg.iter("{http://www.w3.org/2000/svg}text")]
            expected = ["Stars", "Commits", "PRs", "Issues", "Contributed to"]
            self.assertEqual([label for label in labels if label in expected], expected)
            self.assertTrue({"17", "3", "0", "Unavailable", "≥ 2"}.issubset(labels))
            self.assertFalse(any("YTD" in label or "UTC" in label for label in labels))
        self.assertIn(b"at least 2", changed["README.md"])
        self.assertIn(b"Unavailable", changed["README.md"])
        self.assertIn(f"All-time public GitHub stats, {self.snapshot['account']['created_at']} through {later} UTC".encode(),
                      changed["README.md"])

    def test_calendar_year_drops_previous_and_does_not_plot_future_months(self):
        snapshot = copy.deepcopy(self.snapshot)
        as_of = date(2027, 3, 15)
        first = as_of - timedelta(days=364)
        january = date(as_of.year, 1, 1)
        days = [0]*365
        days[(january-first).days-1] = 90
        days[(january-first).days] = 2
        days[(date(2027, 3, 1)-first).days] = 3
        snapshot["contributions"] = {"start": first.isoformat(), "end": as_of.isoformat(), "days": days}
        out = refresh.outputs(self.config, snapshot)
        for stem in ("activity", "activity-compact"):
            self.assertIn(b"<animateTransform", out[f"assets/generated/{stem}.svg"])
            self.assertNotIn(b"<animateTransform", out[f"assets/generated/{stem}-still.svg"])
        self.assertEqual(out["assets/generated/stats.svg"],
                         refresh.outputs(self.config, self.snapshot)["assets/generated/stats.svg"])
        activity = ET.fromstring(out["assets/generated/activity.svg"])
        ns = "{http://www.w3.org/2000/svg}"
        description = activity.find(ns + "desc").text
        self.assertIn("5 contributions in 2027", description)
        self.assertIn("Last contribution on 2027-03-01 UTC.", description)
        self.assertIn("2027-01-01 through 2027-03-15 UTC", description)
        self.assertIn("2027-01: 2, 2027-02: 0, 2027-03: 3", description)
        self.assertIn(snapshot["account"]["created_at"], description)
        self.assertNotIn("2027-04:", description)
        self.assertNotIn("2026-12:", description)
        path = activity.find(f'.//{ns}path[@class="contributions-line"]').get("d")
        start, *curves = [tuple(map(float, piece.split())) for piece in path[1:].split("C")]
        points = [start, *(curve[-2:] for curve in curves)]
        x, y = zip(*points)
        self.assertEqual(len(x), 3)  # Jan, Feb, Mar only; April through December stay blank.
        self.assertEqual(y, (86.667, 160, 50))  # The curve passes through the values 2, 0, and 3.
        for curve, y0, y1 in zip(curves, y, y[1:]):
            self.assertTrue(all(min(y0, y1) <= control <= max(y0, y1)
                                for control in (curve[1], curve[3])))
        axis = next(node.get("d") for node in activity.findall(f"{ns}g/{ns}path")
                    if node.get("d", "").startswith(f"M{x[0]:g} ") and "H" in node.get("d", ""))
        rail_end = float(axis.split("H", 1)[1].split("V", 1)[0])
        self.assertAlmostEqual((x[-1] - x[0]) / (rail_end - x[0]), 2/11, places=5)

    def test_last_contribution_can_be_from_the_previous_year(self):
        snapshot = copy.deepcopy(self.snapshot)
        end = date(2027, 1, 4)
        days = [0]*365
        days[-5] = 3  # December 31
        snapshot["contributions"] = {
            "start": (end-timedelta(days=364)).isoformat(), "end": end.isoformat(), "days": days,
        }
        ns = "{http://www.w3.org/2000/svg}"
        files = refresh.outputs(self.config, snapshot)
        for name in ("activity.svg", "activity-compact.svg"):
            card = ET.fromstring(files[f"assets/generated/{name}"])
            labels = [node.text for node in card.iter(ns+"text")]
            self.assertIn("0 contributions in 2027", labels)
            joined = next(i for i, label in enumerate(labels) if label.startswith("Joined "))
            self.assertEqual(labels[joined+1], "Last contribution · Dec 31 2026")
        days[-5] = 0
        self.assertNotIn(b"Last contribution", refresh.outputs(self.config, snapshot)["README.md"])

    def test_unavailable_calendar_uses_stats_snapshot_year(self):
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["contributions"] = None
        snapshot["stats"]["end"] = "2027-01-04"
        result = refresh.outputs(self.config, snapshot)
        self.assertIn(b"2027 contributions: Unavailable", result["README.md"])

    def test_calendar_month_ticks_are_centered_and_even_in_both_sizes(self):
        files = refresh.outputs(self.config, self.snapshot)
        ns = "{http://www.w3.org/2000/svg}"
        for name in ("activity", "activity-compact"):
            svg = ET.fromstring(files[f"assets/generated/{name}.svg"])
            if self.snapshot["contributions"] is None:
                self.assertFalse(svg.findall(f'.//{ns}text[@class="month-label"]'))
                continue
            labels = svg.findall(f'.//{ns}text[@class="month-label"]')
            ticks = svg.findall(f'.//{ns}path[@class="month-tick"]')
            self.assertEqual([x.text for x in labels], "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())
            self.assertEqual(len(ticks), 12)
            coords = [float(x.get("x")) for x in labels]
            step = (coords[-1]-coords[0]) / 11
            self.assertGreater(step, max(render._width(label.text, 10) for label in labels))
            for i, (label, tick) in enumerate(zip(labels, ticks)):
                self.assertEqual(label.get("text-anchor"), "middle")
                self.assertTrue(tick.get("d").startswith(f'M{label.get("x")} '))
                self.assertAlmostEqual(coords[i], coords[0]+i*step, delta=.01)

    def test_activity_selects_size_independently_of_theme(self):
        files = refresh.outputs(self.config, self.snapshot)
        readme = files["README.md"].decode("utf-8")
        folder = refresh.CARD_DIR
        compact = f"{folder}/activity-compact.svg"
        self.assertIn(f'<source media="{render.COMPACT_MEDIA}" srcset="{compact}">', readme)
        self.assertIn(f'media="{render.COMPACT_MEDIA} and (prefers-reduced-motion: reduce)" '
                      f'srcset="{folder}/activity-compact-still.svg"', readme)
        self.assertIn(f'media="(prefers-reduced-motion: reduce)" srcset="{folder}/activity-still.svg"', readme)
        self.assertNotIn(f"{folder}/activity-compact-dark.svg", files)
        self.assertNotIn("contributing-ov-file", readme)
        self.assertNotIn("prefers-color-scheme", readme)
        ns = "{http://www.w3.org/2000/svg}"
        for path, data in files.items():
            if path.endswith(".svg"):
                with self.subTest(path=path):
                    svg = ET.fromstring(data)
                    css = svg.find(f"{ns}style").text
                    self.assertIn("@media (prefers-color-scheme: dark)", css)
                    self.assertIn(f"--paper:{render.PALETTES['dark']['paper']};", css)
                    self.assertEqual(svg.find(f"{ns}rect").get("fill"), render.THEME["paper"])

    def test_owned_languages_must_cover_distinct_owned_repositories(self):
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["account"]["public_repos"] = 2
        counts = self.snapshot["owned_languages"]["example/project"]
        for invalid in ({"example/project": counts}, {"example/project": counts, "Example/Project": counts},
                        {"example/project": counts, "other/repo": {}}, {"example/project": {}, "example/two": {}}):
            snapshot["owned_languages"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                refresh.outputs(self.config, snapshot)
        snapshot["owned_languages"] = {"Example/Project": counts, "example/two": {}}
        self.assertIn(b"1 of 2 owned public repositories", refresh.outputs(self.config, snapshot)["README.md"])
        snapshot["owned_languages"] = None
        self.assertIn(b"No language data", refresh.outputs(self.config, snapshot)["README.md"])

    def test_featured_fork_keeps_its_own_language_and_forks_outside_account_totals(self):
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["account"]["public_repos"] = 3
        snapshot["projects"]["example/project"]["forks"] = 8
        snapshot["language_exclusions"] = {"Example/Project": "fork", "example/copy": "mirror"}
        snapshot["owned_languages"] = {"example/original": {"Rust": 20}}
        files = refresh.outputs(self.config, snapshot)
        self.assertIn(b"Forks: 8", files["README.md"])
        self.assertIn(b"Primary language by source bytes: Lua", files["README.md"])
        for stem in ("activity", "activity-compact"):
            for suffix in ("", "-still"):
                self.assertIn(b">3 public repos (1 fork)</text>", files[f"assets/generated/{stem}{suffix}.svg"])
        for suffix in ("", "-still"):
            chart = files[f"assets/generated/languages{suffix}.svg"]
            self.assertIn(b"excluding forks and mirrors", chart)
            self.assertIn(b"Rust: 100.0%", chart)
            self.assertNotIn(b"Lua", chart)

    def test_exclusions_must_be_disjoint_owned_repositories_with_a_known_reason(self):
        snapshot = copy.deepcopy(self.snapshot)
        snapshot["account"]["public_repos"] = 2
        for invalid in ({"EXAMPLE/Project": "fork"}, {"other/copy": "mirror"},
                        {"example/copy": "unknown"}, {}, None):
            snapshot["language_exclusions"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                refresh.outputs(self.config, snapshot)

    def test_language_marks_share_the_chart_palette(self):
        config, snapshot = copy.deepcopy(self.config), copy.deepcopy(self.snapshot)
        repo = config["projects"][0]["repo"]
        snapshot["projects"][repo].update(
            languages={"Rust": 400, "Lua": 300, "Python": 200, "Fixture": 100}, archived=False,
        )
        snapshot["account"]["public_repos"] = 2
        snapshot["owned_languages"] = {
            repo: snapshot["projects"][repo]["languages"],
            f'{config["account"]}/not-featured': {"Python": 150},
        }
        out = refresh.outputs(config, snapshot)
        ns = "{http://www.w3.org/2000/svg}"
        chart = ET.fromstring(out["assets/generated/languages.svg"])
        self.assertIn("Python: 30.4% (350 bytes)", chart.find(ns+"desc").text)
        self.assertIn("2 of 2 owned public repositories", chart.find(ns+"desc").text)
        self.assertNotIn(b"not-featured", out["README.md"])
        sectors = chart.findall(f'.//{ns}g[@class="donut"]/{ns}path')
        swatches = chart.findall(f'.//{ns}circle[@r="4"]')
        colors = list(render.LANGUAGE_COLORS[:4])
        self.assertEqual([x.get("fill") for x in sectors], colors)
        self.assertEqual([x.get("fill") for x in swatches], colors)
        for name, data in out.items():
            if name.startswith("assets/generated/project-"):
                project = ET.fromstring(data)
                dot = project.find(f'.//{ns}circle[@r="6"]')
                self.assertEqual(dot.get("fill"), colors[0])

    def test_stats_donut_compares_all_displayed_counts(self):
        snapshot = copy.deepcopy(self.snapshot)
        repo = self.config["projects"][0]["repo"]
        snapshot["projects"][repo]["languages"] = {"Lua": 100}
        snapshot["owned_languages"] = {repo: {"Lua": 100}}
        snapshot["stats"].update(stars=0, commits=10, prs=0, issues=0, contributed_to=None)
        ns = "{http://www.w3.org/2000/svg}"
        donut = f'.//{ns}g[@class="donut"]'
        out = refresh.outputs(self.config, snapshot)
        stats = ET.fromstring(out["assets/generated/stats.svg"]).find(donut)
        languages = ET.fromstring(out["assets/generated/languages.svg"]).find(donut)
        left_ring = stats.find(ns+"circle")
        right_ring = languages.find(ns+"circle")
        for field in ("cx", "cy", "r", "stroke-width"):
            self.assertEqual(left_ring.get(field), right_ring.get(field))
        self.assertEqual(left_ring.get("stroke"), render.STATS_COLORS["commit"])
        self.assertEqual(right_ring.get("stroke"), render.LANGUAGE_COLORS[0])
        self.assertIsNone(stats.find(ns+"text"))
        self.assertIsNone(languages.find(ns+"text"))
        for stem in ("stats", "languages"):
            self.assertIn(b"<animateTransform", out[f"assets/generated/{stem}.svg"])
            self.assertNotIn(b"<animateTransform", out[f"assets/generated/{stem}-still.svg"])
            self.assertIn(f'media="(prefers-reduced-motion: reduce)" srcset="assets/generated/{stem}-still.svg"'.encode(),
                          out["README.md"])

        snapshot["stats"].update(stars=4, prs=3, issues=2, contributed_to=1)
        out = refresh.outputs(self.config, snapshot)
        stats = ET.fromstring(out["assets/generated/stats.svg"]).find(donut)
        self.assertIsNone(stats.find(ns+"text"))
        self.assertEqual([path.get("fill") for path in stats.findall(ns+"path")],
                         list(render.STATS_COLORS.values()))

    def test_nearly_full_donut_sector_uses_two_arcs(self):
        body = "".join(render._donut([(10_000_000, "red"), (1, "blue")], motion=False))
        svg = ET.fromstring(f"<svg>{body}</svg>")
        dominant = svg.find(".//path").get("d")
        self.assertEqual(dominant.count("A44 44"), 2)
        self.assertEqual(dominant.count("A26 26"), 2)

    def test_unavailable_project_is_not_listed(self):
        config = copy.deepcopy(self.config)
        sample = dict(config["projects"][0])
        sample["repo"] = config["account"] + "/unavailable-fixture"
        sample["title"] = "Unavailable fixture"
        config["projects"].insert(0, sample)
        output = refresh.outputs(config, self.snapshot)
        self.assertNotIn(b"unavailable-fixture", output["README.md"])
        self.assertNotIn(b"Unavailable fixture", b"".join(output.values()))
        self.assertFalse(any("unavailable-fixture" in path for path in output))
        self.assertIn(b"project-1-project-wide.svg", output["README.md"])
        self.assertIn(b"project-1-project-compact.svg", output["README.md"])

    def test_verified_project_badges_and_static_motion_fallback(self):
        config, snapshot = copy.deepcopy(self.config), copy.deepcopy(self.snapshot)
        source = config["projects"][0]
        repo = source["repo"]
        snapshot["projects"][repo].update(topics=["factorio"], downloads=0, archived=False)
        source["tags"] = ["factorio", "unverified-fixture-topic"]
        stem = "assets/generated/project-1-" + repo.split("/")[1].lower()
        prefix = f"{stem}-wide"
        outputs = refresh.outputs(config, snapshot)
        moving = outputs[f"{prefix}.svg"]
        still = outputs[f"{prefix}-still.svg"]
        self.assertRegex(moving, rb'<text [^>]+font-size="12"[^>]*>Active</text>')
        ns = "{http://www.w3.org/2000/svg}"
        for variant in ("wide", "compact"):
            animated = ET.fromstring(outputs[f"{stem}-{variant}.svg"])
            static = ET.fromstring(outputs[f"{stem}-{variant}-still.svg"])
            labels = [node.text for node in animated.iter(ns+"text")]
            self.assertEqual(labels.count("Active"), 1)
            self.assertIsNotNone(animated.find(f".//{ns}animateTransform"))
            self.assertIn("prefers-reduced-motion: no-preference", ET.tostring(animated, encoding="unicode"))
            tile = animated.find(f".//{ns}g[@clip-path='url(#tile)']")
            for child in list(tile):
                if child.tag in {ns+"style", ns+"defs"} or child.get("class") == "sheen":
                    tile.remove(child)
            self.assertEqual(ET.tostring(animated), ET.tostring(static))
        self.assertIn(b'class="repo-metric-download"', still)
        self.assertIn(b'published release assets: 0</title>', still)
        labels = ET.fromstring(still).iter("{http://www.w3.org/2000/svg}text")
        self.assertFalse(any("YTD" in label.text or "UTC" in label.text for label in labels if label.text))
        self.assertIn(b'>factorio</text>', still)
        self.assertNotIn(b'unverified-fixture-topic', still)
        readme = outputs["README.md"]
        self.assertIn(f'<source media="(prefers-reduced-motion: reduce)" srcset="{prefix}-still.svg">'.encode(), readme)
        self.assertIn(f'<img src="{prefix}.svg"'.encode(), readme)
        compact_still = f'media="{render.COMPACT_MEDIA} and (prefers-reduced-motion: reduce)" srcset="{stem}-compact-still.svg"'
        compact_moving = f'media="{render.COMPACT_MEDIA}" srcset="{stem}-compact.svg"'
        self.assertLess(readme.index(compact_still.encode()), readme.index(compact_moving.encode()))
        self.assertNotIn(b'<animateTransform', outputs[f"{stem}-compact-still.svg"])
        snapshot["projects"][repo].update(downloads=None, stars=None, archived=True)
        archived = refresh.outputs(config, snapshot)
        self.assertNotIn(f"{prefix}-still.svg", archived)
        self.assertIn(b">Archived</text>", archived[f"{prefix}.svg"])
        self.assertNotIn(b">Active</text>", archived[f"{prefix}.svg"])
        self.assertNotIn(b'<animateTransform', archived[f"{prefix}.svg"])
        self.assertNotIn(b'class="repo-metric-download"', archived[f"{prefix}.svg"])
        self.assertNotIn(b'class="repo-metric-star"', archived[f"{prefix}.svg"])

    def test_project_accent_is_shared_by_animated_and_still_cards(self):
        config = copy.deepcopy(self.config)
        project = config["projects"][0]
        for accent in ("blue", "gold"):
            project["accent"] = accent
            for name, card in refresh.outputs(config, self.snapshot).items():
                if "/project-" in name:
                    title = next(t for t in ET.fromstring(card).findall(".//{*}text") if t.text == project["title"])
                    self.assertEqual(title.get("fill"), render.THEME[accent])
        project["accent"] = "url(#other)"
        with self.assertRaisesRegex(ValueError, "accent"):
            refresh.outputs(config, self.snapshot)

    def test_native_card_aspects_and_thumbnail_boundary(self):
        files = refresh.outputs(self.config, self.snapshot)
        ns = "{http://www.w3.org/2000/svg}"
        root = refresh.CARD_DIR
        projects = [name for name in files if name.startswith(f"{root}/project-")]
        self.assertTrue(projects)
        for name, dimensions in [(n, ("700", "224") if "-wide" in n else ("348", "234")) for n in projects] + [
            (f"{root}/activity.svg", ("700", "200")),
            (f"{root}/activity-compact.svg", ("348", "256")),
            (f"{root}/stats.svg", ("348", "200")),
            (f"{root}/languages.svg", ("348", "200")),
        ]:
            with self.subTest(path=name):
                svg = ET.fromstring(files[name])
                self.assertEqual((svg.get("width"), svg.get("height")), dimensions)
                if name in projects:
                    image = svg.find(f".//{ns}image")
                    if image is not None:
                        self.assertEqual(tuple(image.get(n) for n in ("x", "y", "width", "height")),
                                         ("560", "54", "128", "128") if "-wide" in name else ("258", "33", "60", "60"))
                        self.assertEqual(image.get("preserveAspectRatio"), "xMidYMid meet")
                        self.assertIsNone(image.get("clip-path"))
                        self.assertTrue(image.get("href").startswith("data:image/png;base64,"))
                    metrics = svg.findall(f'.//{ns}g[@class="repo-metric-star"]/{ns}text')
                    labels = [node for node in svg.iter(ns+"text")
                              if node.text == "Lua" or node.text.startswith("Release ")]
                    self.assertTrue(metrics and labels)
                    self.assertEqual(len({node.get("y") for node in metrics + labels}), 1)

    def test_two_projects_share_a_row_with_equal_cards_and_separate_links(self):
        config, snapshot = copy.deepcopy(self.config), copy.deepcopy(self.snapshot)
        project = dict(config["projects"][0])
        data = copy.deepcopy(snapshot["projects"][project["repo"]])
        data.update(latest_release=None, languages={"Rust": 200}, topics=["ascii-art", "windows"])
        project["repo"] = config["account"] + "/project-layout-fixture"
        project["title"] = "Layout fixture"
        project["tags"] = data["topics"]
        project.pop("image_fit", None)
        config["projects"].append(project)
        snapshot["projects"][project["repo"]] = data
        snapshot["account"]["public_repos"] += 1
        snapshot["owned_languages"][project["repo"]] = data["languages"]
        output = refresh.outputs(config, snapshot)
        readme = output["README.md"]
        projects = readme.partition(b"## Activity")[0].decode("utf-8")
        self.assertEqual(projects.count('<p align="center">'), 1)
        self.assertNotIn("-wide.svg", projects)
        links = [line for line in projects.splitlines() if line.startswith("<a ")]
        self.assertEqual(len(links), 2)
        for i, (source, link) in enumerate(zip(config["projects"], links), 1):
            repo = source["repo"]
            stem = f"{refresh.CARD_DIR}/project-{i}-{repo.split('/')[1]}"
            self.assertIn(f'<a href="https://github.com/{repo}">', link)
            self.assertIn(f'<img src="{stem}.svg" width="348" alt="{source["title"]}.', link)
            self.assertIn(f'media="(prefers-reduced-motion: reduce)" srcset="{stem}-still.svg"', link)
            for suffix in ("", "-still"):
                svg = ET.fromstring(output[f"{stem}{suffix}.svg"])
                self.assertEqual((svg.get("width"), svg.get("height")), ("348", "234"))
                self.assertEqual(svg.find("{*}title").text, source["title"])
                self.assertEqual(svg.find(".//{*}animateTransform") is not None, suffix == "")
                tags = svg.findall('.//{*}g[@class="repo-topics"]/{*}text')
                self.assertEqual([tag.text for tag in tags], source["tags"])
        self.assertIn("Topics: ascii-art, windows. Primary language by source bytes: Rust.", links[1])
        markers = (b"## Projects", b"project-1-",
                   b"project-2-", b"## Activity", b"activity.svg", b"## Stats", b"stats.svg", b"languages.svg")
        offsets = [readme.index(marker) for marker in markers]
        self.assertEqual(offsets, sorted(set(offsets)))
        svg = ET.fromstring(output["assets/generated/project-2-project-layout-fixture.svg"])
        image = svg.find(".//{http://www.w3.org/2000/svg}image")
        self.assertEqual(image.get("preserveAspectRatio"), "xMidYMid slice")
        self.assertEqual(image.get("clip-path"), "url(#thumbnail)")
