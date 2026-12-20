"""Offline checks for the generated profile and its expandable project list."""

import calendar
import copy
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import xml.etree.ElementTree as ET

from scripts import refresh, render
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
        def api(route, **kwargs):
            return payloads[route], None
        with patch.object(github, "_api_json", side_effect=api), patch.object(github, "_latest_release", return_value=None):
            data = github._project(slug, date(2026, 1, 2))
        self.assertEqual((data["stars"], data["forks"], data["downloads"]), (45, 8, 203))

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
                self.assertEqual(set(refresh.obsolete_cards({})), {f"{refresh.CARD_DIR}/{valid.name}"})
                self.assertEqual(refresh.obsolete_cards({f"{refresh.CARD_DIR}/{valid.name}": b""}), {})
                valid.write_bytes(b"<svg/>")
                with self.assertRaisesRegex(ValueError, "unrecognized SVG"):
                    refresh.obsolete_cards({})
                self.assertEqual(unrelated.read_bytes(), b"<svg/>")
                self.assertTrue(valid.is_file())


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
                         "type": "PushEvent", "repo": {"id": 13},
                         "payload": {"head": "f" * 40, "ref": "refs/heads/main"}}
                watch = {**event, "id": "42", "type": "WatchEvent", "repo": {"id": 99}}
                return [event, watch], None
            if parts.path == f"/users/{login}/repos":
                return [primary, second], None
            if parts.path == "/repos/fixture-org/public":
                return external, None
            if parts.path == "/search/commits":
                self.assertEqual(query["q"], [f"author:{login} is:public author-date:{first}T00:00:00Z..{today}T23:59:59Z"])
                items = [commit("a", primary, old), commit("b", primary, old),
                         commit("b", mirror, old), commit("c", second, fresh)]
            elif parts.path == "/search/issues":
                pr = "is:pr" in query["q"][0]
                self.assertTrue(query["q"][0].endswith(f"created:{first}..{today}"))
                self.assertTrue(f"author:{login} is:public" in query["q"][0])
                items = [item(101, external, pr=True)] if pr else [item(102, external), item(103, second)]
            else:
                self.fail(f"unexpected API call (lifetime stars do not fetch timestamps): {route}")
            return {"total_count": len(items), "incomplete_results": False, "items": items}, None

        with patch.object(github, "_api_json", side_effect=api) as api_calls:
            activity, stats = github._activity_and_stats(
                {"login": login, "created_at": first, "public_repos": 2}, None, today=today)
        self.assertEqual(stats, {"start": first, "end": str(today), "stars": 5,
                                 "commits": 3, "prs": 1, "issues": 2, "contributed_to": 3})
        self.assertEqual(sum(activity["days"]), 2)
        self.assertEqual(sum(c.args[0] == "/repos/fixture-org/public" for c in api_calls.call_args_list), 1)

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
        with patch("sys.argv", ["refresh.py", "--refresh"]), patch("sys.stderr", new_callable=StringIO) as stderr:
            with patch.object(refresh, "collect", side_effect=CollectError("GitHub returned HTTP 429")):
                with patch.object(refresh, "atomic_write") as write:
                    with self.assertRaises(SystemExit) as stopped:
                        refresh.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("HTTP 429", stderr.getvalue())
        write.assert_not_called()


class Profile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = refresh.read_json(refresh.CONFIG)
        cls.snapshot = refresh.read_json(refresh.SNAPSHOT)

    def test_saved_outputs_are_current_and_inert(self):
        files = refresh.outputs(self.config, self.snapshot)
        self.assertEqual(refresh.outputs(self.config, self.snapshot), files)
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

    def test_only_stats_card_changes_when_public_stats_change(self):
        snapshot = copy.deepcopy(self.snapshot)
        later = date.fromisoformat(self.snapshot["stats"]["end"]) + timedelta(days=40)
        snapshot["stats"].update(end=str(later), stars=17, commits=3, prs=0,
                                 issues=None, contributed_to=2)
        baseline = refresh.outputs(self.config, self.snapshot)
        changed = refresh.outputs(self.config, snapshot)
        stats_files = {"assets/generated/stats.svg"}
        self.assertEqual(changed.keys(), baseline.keys())
        for path, contents in baseline.items():
            if path not in stats_files | {"README.md"}:
                self.assertEqual(contents, changed[path], path)
        for path in stats_files:
            svg = ET.fromstring(changed[path])
            labels = [node.text for node in svg.iter("{http://www.w3.org/2000/svg}text")]
            expected = ["Stars", "Commits", "PRs", "Issues", "Contributed to"]
            self.assertEqual([label for label in labels if label in expected], expected)
            self.assertTrue({"17", "3", "0", "Unavailable", "2"}.issubset(labels))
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
        snapshot["activity"]["end"] = as_of.isoformat()
        out = refresh.outputs(self.config, snapshot)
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
        snapshot["activity"]["end"] = end.isoformat()
        ns = "{http://www.w3.org/2000/svg}"
        files = refresh.outputs(self.config, snapshot)
        for name in ("activity.svg", "activity-compact.svg"):
            card = ET.fromstring(files[f"assets/generated/{name}"])
            labels = [node.text for node in card.iter(ns+"text")]
            joined = next(i for i, label in enumerate(labels) if label.startswith("Joined "))
            self.assertEqual(labels[joined+1], "Last contribution · Dec 31 2026")
        days[-5] = 0
        self.assertNotIn(b"Last contribution", refresh.outputs(self.config, snapshot)["README.md"])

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
        self.assertIn(
            f'<picture><source media="{render.COMPACT_MEDIA}" srcset="{compact}">'
            f'<img src="{folder}/activity.svg" alt=',
            readme,
        )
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

    def test_all_language_marks_use_one_github_linguist_palette(self):
        config, snapshot = copy.deepcopy(self.config), copy.deepcopy(self.snapshot)
        repo = config["projects"][0]["repo"]
        snapshot["projects"][repo].update(
            languages={"Rust": 400, "Lua": 300, "Python": 200, "Fixture": 100}, archived=False,
        )
        out = refresh.outputs(config, snapshot)
        ns = "{http://www.w3.org/2000/svg}"
        for theme, neutral in (("dark", "#A9B2BD"), ("light", "#574943")):
            svg = ET.fromstring(out["assets/generated/languages.svg"]).find(f'.//{ns}g[@class="{theme}-palette"]')
            sectors = svg.findall(f'.//{ns}path[@class="language-share"]')
            swatches = svg.findall(f'.//{ns}rect[@x="40"]')
            palette = render.PALETTES[theme]
            native = {"Rust": "#DEA584", "Lua": "#000080", "Python": "#3572A5"}
            lua = render._language_color("Lua", native, palette)
            canonical = {render._language_color(name, native, palette) for name in native}
            self.assertEqual({x.get("fill") for x in sectors}, canonical | {neutral})
            if theme == "dark":
                self.assertNotEqual(lua, "#000080")
                self.assertGreaterEqual(render._contrast(lua, palette["paper"]), 3)
            else:
                self.assertEqual(lua, "#000080")
            self.assertEqual([x.get("fill") for x in sectors], [x.get("fill") for x in swatches])
            for element in sectors + swatches:
                if element.get("fill") == lua:
                    self.assertIsNone(element.get("stroke"))
            for variant in ("", "-still"):
                stem = f"project-1-{repo.split('/')[1].lower()}-compact{variant}"
                project = ET.fromstring(out[f"assets/generated/{stem}.svg"])
                dot = project.find(f'.//{ns}circle[@r="6"]')
                self.assertEqual(dot.get("fill"), "#DEA584")
                self.assertIsNone(dot.get("stroke"))
        snapshot["projects"][repo]["languages"] = {"Lua": 100}
        out = refresh.outputs(config, snapshot)
        for theme in ("light", "dark"):
            stem = f"project-1-{repo.split('/')[1].lower()}-compact"
            project = ET.fromstring(out[f"assets/generated/{stem}.svg"])
            dot = project.find(f'.//{ns}g[@class="{theme}-palette"]/{ns}circle[@r="6"]')
            legend = ET.fromstring(out["assets/generated/languages.svg"]).find(f'.//{ns}g[@class="{theme}-palette"]')
            self.assertEqual(dot.get("fill"), legend.find(f'.//{ns}rect[@x="40"]').get("fill"))
            self.assertIsNone(dot.get("stroke"))

    def test_logo_and_donut_share_width_and_center_without_recoloring_the_logo(self):
        config, snapshot = copy.deepcopy(self.config), copy.deepcopy(self.snapshot)
        repo = config["projects"][0]["repo"]
        snapshot["projects"][repo]["languages"] = {"Lua": 100}
        out = refresh.outputs(config, snapshot)
        ns = "{http://www.w3.org/2000/svg}"
        for theme, mark_color in (("dark", "white"), ("light", "black")):
            stats = ET.fromstring(out["assets/generated/stats.svg"]).find(f'.//{ns}g[@class="{theme}-palette"]')
            mark = stats.find(f'.//{ns}svg[@viewBox="0 0 98 96"]')
            source = ET.parse(refresh.ROOT / f"assets/source/github-mark-{theme}.svg").getroot()
            self.assertEqual(mark.find(ns+"path").get("d"), source.find(".//"+ns+"path").get("d"))
            self.assertEqual(mark.find(ns+"path").get("fill"), mark_color)
            chart = ET.fromstring(out["assets/generated/languages.svg"]).find(f'.//{ns}g[@class="{theme}-palette"]')
            ring = chart.find(f'.//{ns}circle[@class="language-share"]')
            width = float(mark.get("width"))
            height = float(mark.get("height"))
            self.assertEqual(width, 2*float(ring.get("r"))+float(ring.get("stroke-width")))
            self.assertAlmostEqual(height/width, 96/98, places=5)
            self.assertEqual(float(mark.get("x"))+width/2, float(ring.get("cx")))
            painted_middle = float(mark.get("y")) + width*94.926/98/2
            self.assertAlmostEqual(painted_middle, float(ring.get("cy")), places=3)
            self.assertEqual(ring.get("stroke"), render._language_color("Lua", {"Lua": "#000080"}, render.PALETTES[theme]))
            self.assertEqual(len(chart.findall(f'.//{ns}circle')), 1)  # No Lua halo in a one-language wheel.

    def test_unavailable_project_is_not_listed(self):
        config = copy.deepcopy(self.config)
        sample = dict(config["projects"][0])
        sample["repo"] = config["account"] + "/unavailable-fixture"
        sample["title"] = "Unavailable fixture"
        config["projects"].append(sample)
        output = refresh.outputs(config, self.snapshot)
        self.assertNotIn(b"unavailable-fixture", output["README.md"])
        self.assertNotIn(b"Unavailable fixture", b"".join(output.values()))
        self.assertFalse(any("unavailable-fixture" in path for path in output))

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
        self.assertIn(b'translateX(-112px)', moving)
        self.assertIn(b'7s linear infinite', moving)
        self.assertRegex(moving, rb'<text [^>]+font-size="12"[^>]*>Active</text>')
        self.assertIn(b'prefers-reduced-motion: reduce', moving)
        animation = next(line for line in moving.splitlines(keepends=True) if b'@keyframes' in line)
        self.assertEqual(moving.replace(animation, b"", 1), still)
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
        self.assertNotIn(b'@keyframes', outputs[f"{stem}-compact-still.svg"])
        snapshot["projects"][repo].update(downloads=None, stars=None, archived=True)
        archived = refresh.outputs(config, snapshot)
        self.assertNotIn(f"{prefix}-still.svg", archived)
        self.assertNotIn(b'@keyframes', archived[f"{prefix}.svg"])
        self.assertNotIn(b'class="repo-metric-download"', archived[f"{prefix}.svg"])
        self.assertNotIn(b'class="repo-metric-star"', archived[f"{prefix}.svg"])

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
                                         ("491", "54", "179", "128") if "-wide" in name else ("210", "119", "108", "74"))
                        self.assertEqual(image.get("preserveAspectRatio"), "xMidYMid meet")
                        self.assertIsNone(image.get("clip-path"))
                        self.assertTrue(image.get("href").startswith("data:image/png;base64,"))
                    metrics = svg.findall(f'.//{ns}g[@class="repo-metric-star"]/{ns}text')
                    labels = [node for node in svg.iter(ns+"text")
                              if node.text == "Lua" or node.text.startswith("Release ")]
                    self.assertTrue(metrics and labels)
                    self.assertEqual(len({node.get("y") for node in metrics + labels}), 1)

    def test_future_second_project_has_its_own_link_and_card(self):
        config, snapshot = copy.deepcopy(self.config), copy.deepcopy(self.snapshot)
        project = dict(config["projects"][0])
        if project["repo"] not in snapshot["projects"]:
            self.skipTest("the primary project is not present in the saved public snapshot")
        data = copy.deepcopy(snapshot["projects"][project["repo"]])
        data["latest_release"] = None
        project["repo"] = config["account"] + "/project-layout-fixture"
        project["title"] = "Layout fixture"
        project.pop("image_fit", None)
        config["projects"].append(project)
        snapshot["projects"][project["repo"]] = data
        output = refresh.outputs(config, snapshot)
        readme = output["README.md"]
        self.assertIn(b"https://github.com/" + project["repo"].encode(), readme)
        self.assertIn(b"https://github.com/" + config["projects"][0]["repo"].encode(), readme)
        markers = (b"## Projects", b"project-1-",
                   b"project-2-", b"## Activity", b"activity.svg", b"stats.svg", b"languages.svg")
        offsets = [readme.index(marker) for marker in markers]
        self.assertEqual(offsets, sorted(set(offsets)))
        svg = ET.fromstring(output["assets/generated/project-2-project-layout-fixture.svg"])
        image = svg.find(".//{http://www.w3.org/2000/svg}image")
        self.assertEqual(image.get("preserveAspectRatio"), "xMidYMid slice")
        self.assertEqual(image.get("clip-path"), "url(#thumbnail)")
