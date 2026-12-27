"""Render the Tangerine Graphite profile from a verified, local snapshot."""

from base64 import b64encode
from collections import Counter
from datetime import date, timedelta
from html import escape
from math import ceil, cos, sin, tau
from pathlib import Path, PurePosixPath
import re
from unicodedata import east_asian_width
from urllib.parse import quote, unquote, urlsplit

GITHUB = "https://github.com"
OUT = "assets/generated"
PROFILE_WIDTH = 700
# The GitHub profile sidebar and gutters leave a 700 px content column at 1134 px.
COMPACT_MEDIA = "(max-width: 1133px)"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
PAIR_CARD_WIDTH, PAIR_CARD_HEIGHT = (PROFILE_WIDTH - 4)//2, 200  # Native space between the inline cards.
DONUT_CENTER = (PAIR_CARD_WIDTH-80, 108)
DONUT_OUTER, DONUT_INNER = 44, 26
CARD_PAD = 30
CARD_RADIUS = 6
STATUS_HEIGHT = 24
ROW_GAP = 25.2
HANDLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
TOPIC = re.compile(r"[a-z0-9][a-z0-9-]{0,49}\Z")
INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
FONT = "Segoe UI, system-ui, -apple-system, BlinkMacSystemFont, sans-serif"
PALETTES = {
    "dark": {
        "paper": "#171A20", "ink": "#F3F4F7", "muted": "#BDC5CF",
        "rule": "#39404B", "track": "#29303A", "chip": "#252A32",
        "blue": "#7DDAFF", "gold": "#F1C697",
        "accent": "#DB8966", "accent_ink": "#DB8966",
        "copper": "#C98269", "ochre": "#C9A265", "olive": "#A4AE85",
        "slate": "#93A5B0", "mauve": "#A994AA", "rose": "#C58D9B", "sand": "#CAB190",
    },
    "light": {
        "paper": "#FAFBFC", "ink": "#1F2328", "muted": "#454E5A",
        "rule": "#D0D7DE", "track": "#E3E7EC", "chip": "#ECF0F4",
        "blue": "#116197", "gold": "#8C511F",
        "accent": "#DB8966", "accent_ink": "#A14C32",
        "copper": "#A05D46", "ochre": "#8A642D", "olive": "#606F4B",
        "slate": "#586D77", "mauve": "#795B7A", "rose": "#925E6F", "sand": "#826649",
    },
}
# SVG images inherit the GitHub page's color-scheme, including manually selected themes.
THEME = {
    role: light if light == PALETTES["dark"][role] else f"var(--{role},{light})"
    for role, light in PALETTES["light"].items()
}
THEME_STYLE = (
    '<style>@media (prefers-color-scheme: dark){'
    + 'svg{' + ''.join(f'--{role}:{PALETTES["dark"][role]};' for role in THEME
                       if THEME[role] != PALETTES["light"][role])
    + '}}</style>'
)
LANGUAGE_COLORS = tuple(THEME[role] for role in ("rose", "sand", "slate", "olive", "copper"))
STATS_COLORS = {
    icon: THEME[role] for icon, role in (
        ("star", "ochre"), ("commit", "copper"), ("pull", "slate"), ("issue", "mauve"), ("repo", "olive"),
    )
}
ICONS = {
    "repo": "M3 2.5h8.5v9H3V2.5Zm0 7h8.5M5 11.5v2l2-1.3 2 1.3v-2",
    "star": "M8 1.6l1.9 4.1 4.5 .5-3.3 3 .9 4.4-4-2.2-4 2.2 .9-4.4-3.3-3 4.5-.5Z",
    "fork": "M4 5.2v2a1.8 1.8 0 0 0 1.8 1.8h4.4A1.8 1.8 0 0 0 12 7.2v-2M8 9v2.3M5.5 3.8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Zm8 0a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0ZM9.5 13a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Z",
    "download": "M8 1.8v8.4m-3-3.1 3 3.1 3-3.1M2.5 10.8v2.7h11v-2.7",
    "commit": "M1.5 8h4m5 0h4m-4 0a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z",
    "pull": "M4 5v6M12 11V7a3 3 0 0 0-3-3H8m2-2L8 4l2 2M5.5 3.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Zm0 9a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Zm8 0a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Z",
    "issue": "M14 8a6 6 0 1 1-12 0 6 6 0 0 1 12 0ZM8 5v3.5m0 2.1v.15",
    "clock": "M14 8a6 6 0 1 1-12 0 6 6 0 0 1 12 0ZM8 4.5V8l2.5 1.5",
    "calendar": "M3 4h10v9H3zM5.5 2.5v3M10.5 2.5v3M3 7h10",
    "activity": "M1.5 8h3l2-4 3 8 2-4h3",
}


def _plain(value: str) -> str:
    if not isinstance(value, str) or INVALID_TEXT.search(value):
        raise ValueError("Expected text without control characters")
    return " ".join(value.split())


def _count(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("Snapshot counts must be non-negative integers")
    return value


def _repo_parts(repo: str) -> tuple[str, str]:
    owner, sep, name = repo.partition("/")
    if not sep or not HANDLE.fullmatch(owner) or not REPOSITORY.fullmatch(name) or name in {".", ".."}:
        raise ValueError("Expected a GitHub repository in owner/name form")
    return owner, name


def _released_url(repo: str, release: dict) -> tuple[str, str]:
    tag = _plain(release["tag"])
    url = release["url"]
    target = urlsplit(url)
    project, marker, tag_path = target.path.partition("/releases/tag/")
    if (
        not tag or not marker or target.scheme != "https" or target.netloc.lower() != "github.com"
        or project.casefold() != f"/{repo}".casefold() or unquote(tag_path) != tag
        or target.query or target.fragment or any(x in {"", ".", ".."} for x in tag.split("/"))
    ):
        raise ValueError("Expected a release URL for the verified GitHub repository")
    return tag, f"{GITHUB}/{repo}/releases/tag/{quote(tag, safe='/')}"


def _source(root: Path, path: PurePosixPath) -> Path:
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError("Expected a file inside the profile checkout")
    return resolved


def _thumbnail(root: Path, image: str, image_alt: str) -> tuple[str, str]:
    path = PurePosixPath(image)
    if path.is_absolute() or ".." in path.parts or "\\" in image:
        raise ValueError("Thumbnail must be a relative path to a local raster asset")
    payload = _source(root, path).read_bytes()
    suffix = path.suffix.lower()
    if suffix == ".png" and payload.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif suffix in {".jpg", ".jpeg"} and payload.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    elif suffix == ".gif" and payload[:6] in {b"GIF87a", b"GIF89a"}:
        kind = "gif"
    elif suffix == ".webp" and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        kind = "webp"
    else:
        raise ValueError("Thumbnail must be a supported raster file")
    alt = _plain(image_alt)
    if not alt:
        raise ValueError("A thumbnail needs descriptive alt text")
    return f"data:image/{kind};base64,{b64encode(payload).decode('ascii')}", alt


def _width(text: str, size: int) -> float:
    return size * sum(
        1 if east_asian_width(char) in {"W", "F"} else
        0.9 if char in "MW@%&" else
        0.34 if char in "ilI!.,:;| '’" else
        0.62 if char.isupper() else 0.56
        for char in text
    )


def _short(text: str, width: int, size: int) -> str:
    if _width(text, size) <= width:
        return text
    suffix = "…"
    end = 0
    used = _width(suffix, size)
    for char in text:
        used += _width(char, size)
        if used > width:
            break
        end += 1
    return text[:end].rstrip() + suffix


def _wrap(text: str, width: int, size: int, limit: int) -> list[str]:
    lines = []
    rest = text
    while rest:
        if _width(rest, size) <= width:
            lines.append(rest)
            break
        if len(lines) == limit - 1:
            lines.append(_short(rest, width, size))
            break
        end = len(_short(rest, width, size)) - 1
        line = rest[:end]
        if " " in line:
            line = line.rsplit(" ", 1)[0]
        lines.append(line)
        rest = rest[len(line):].lstrip()
    return lines


def _text(x: float, y: float, content: str, size: int, color: str, *,
          bold: bool = False, end: bool = False) -> str:
    weight = ' font-weight="600"' if bold else ''
    anchor = ' text-anchor="end"' if end else ''
    return f'<text x="{x:g}" y="{y:g}" font-size="{size}" fill="{color}"{weight}{anchor}>{escape(content)}</text>'


def _rect(x: float, y: float, w: float, h: float, color: str, radius: float = 0) -> str:
    return f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{radius:g}" fill="{color}"/>'


def _card(w: int, h: int, title: str, description: str, body: list[str]) -> bytes:
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        'role="img" aria-labelledby="card-title card-description">',
        f'<title id="card-title">{escape(title)}</title>',
        f'<desc id="card-description">{escape(description)}</desc>',
        THEME_STYLE,
        _rect(0, 0, w, h, THEME["paper"], CARD_RADIUS),
        f'<g font-family="{FONT}">',
        *body, '</g>',
        f'<rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="{CARD_RADIUS}" '
        f'fill="none" stroke="{THEME["rule"]}"/>',
        '</svg>',
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _icon(name: str, x: float, y: float, color: str, size: int = 14) -> str:
    return (f'<svg x="{x:g}" y="{y:g}" width="{size}" height="{size}" viewBox="0 0 16 16" aria-hidden="true">'
            f'<path d="{ICONS[name]}" fill="none" stroke="{color}" stroke-width="1.25" '
            'stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _sheen(left: float, right: float) -> str:
    width = (right-left)*0.32
    start = left-width-1
    end = right+1
    return (
        '<style>@media (prefers-reduced-motion: no-preference){.sheen{display:inline}}</style>'
        '<defs><linearGradient id="sheen" gradientUnits="userSpaceOnUse" '
        f'x1="0" x2="{width:g}" y1="0" y2="0" gradientTransform="translate({start:g} 0)">'
        '<stop offset="0" stop-color="#FFF2DC" stop-opacity="0"/>'
        '<stop offset="0.5" stop-color="#FFF2DC" stop-opacity="1"/>'
        '<stop offset="1" stop-color="#FFF2DC" stop-opacity="0"/>'
        '<animateTransform attributeName="gradientTransform" type="translate" '
        f'values="{start:g} 0;{start:g} 0;{end:g} 0;{end:g} 0" '
        'keyTimes="0;0.12;0.54;1" dur="9s" repeatCount="indefinite"/>'
        '</linearGradient></defs>'
    )


def _tape(width: int, archived: bool, theme: dict, *, motion: bool) -> list[str]:
    label = "Archived" if archived else "Active"
    band, ink = (theme["track"], theme["muted"]) if archived else (theme["chip"], theme["accent_ink"])
    repeats = max(1, width//112)
    step = width/repeats
    moving = motion and not archived
    items = [_rect(0, 0, width, STATUS_HEIGHT, band)]
    items.append('<g clip-path="url(#status-stripe)" aria-hidden="true">')
    if moving:
        items.extend([
            _sheen(0, width),
            f'<rect class="sheen" display="none" width="{width}" height="{STATUS_HEIGHT}" '
            'fill="url(#sheen)" opacity="0.16"/>',
            '<style>@media (prefers-reduced-motion: no-preference){'
            '.status-labels{animation:status-scroll 3s linear infinite}'
            '.status-seam{display:inline}}'
            f'@keyframes status-scroll{{to{{transform:translateX(-{step:g}px)}}}}</style>',
        ])
    labels_class = ' class="status-labels"' if moving else ""
    items.append(f'<g{labels_class} text-anchor="middle">')
    if moving:
        items.append(f'<circle class="status-seam" display="none" cx="0" cy="12" r="1.25" fill="{ink}"/>')
    for i in range(repeats):
        items.append(_text((i+0.5)*step, 16, label, 12, ink, bold=True))
        if i < repeats-1:
            items.append(f'<circle cx="{(i+1)*step:g}" cy="12" r="1.25" fill="{ink}"/>')
    if moving:
        items.extend([
            '<g class="status-seam" display="none">',
            f'<circle cx="{width}" cy="12" r="1.25" fill="{ink}"/>',
            _text(width+step/2, 16, label, 12, ink, bold=True),
            f'<circle cx="{width+step:g}" cy="12" r="1.25" fill="{ink}"/>',
            '</g>',
        ])
    items.extend(["</g>", "</g>"])
    return items


def _topic_tags(topics: list[str] | None, choices: list[str]) -> list[str]:
    if topics is None:
        return []
    if not isinstance(topics, list) or not all(isinstance(item, str) and TOPIC.fullmatch(item) for item in topics):
        raise ValueError("Invalid public GitHub repository topics")
    verified = set(topics)
    ordered = (
        list(dict.fromkeys(_plain(item).casefold() for item in choices))
        if choices else sorted(verified)
    )
    return [item for item in ordered if item in verified]


def _metric_value(count: int) -> str:
    for size, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k")):
        if count >= size:
            whole, digit = divmod((10*count+size//2)//size, 10)
            return f"{whole}.{digit}{suffix}" if digit else f"{whole}{suffix}"
    return str(count)


def _project_card(project: dict, language_color: str, description: str, *, motion: bool, wide: bool) -> bytes:
    width, height = (PROFILE_WIDTH, 224) if wide else (PAIR_CARD_WIDTH, 234)
    theme = {**THEME, "accent_ink": project["accent"]}
    thumb = project["thumbnail"]
    contain_image = project["image_fit"] == "contain"
    left = CARD_PAD
    title_y, title_size = (78, 31) if wide else (70, 23)
    summary_y, summary_size, summary_spacing = (112, 16, 22) if wide else (98, 13, 17)
    topics_y, footer_y = (153, 202) if wide else (139, 212)
    photo_x, photo_y, photo_h = (491, 54, 128) if wide else (210, 119, 74)
    if thumb and contain_image and not wide:
        photo_x, photo_y, photo_h = width - CARD_PAD - 60, 33, 60
        summary_y, summary_size, summary_spacing = 110, 14, 19
        topics_y = 151
    photo_w = width - CARD_PAD - photo_x
    elements = [
        f'<defs><clipPath id="tile"><rect width="{width}" height="{height}" rx="{CARD_RADIUS}"/></clipPath>'
        f'<clipPath id="status-stripe"><rect width="{width}" height="{STATUS_HEIGHT}"/></clipPath>'
        f'<clipPath id="thumbnail"><rect x="{photo_x}" y="{photo_y}" width="{photo_w}" height="{photo_h}" rx="6"/>'
        '</clipPath></defs>',
        '<g clip-path="url(#tile)">',
        *_tape(width, project["archived"], theme, motion=motion),
    ]
    right = width-left
    metrics = [
        ("star", "Current GitHub stars", project["stars"]),
        ("fork", "Current GitHub forks", project["forks"]),
        ("download", "Downloads of currently available published release assets", project["downloads"]),
    ]
    for icon, label, count in reversed(metrics):
        if count is None:
            continue
        value = _short(_metric_value(count), 42, 12)
        symbol_x = right-_width(value, 12)-20
        elements.extend([
            f'<g class="repo-metric-{icon}"><title>{label}: {count:,}</title>',
            _icon(icon, symbol_x, footer_y-12, theme["muted"], 16),
            _text(right, footer_y, value, 12, theme["muted"], end=True),
            '</g>',
        ])
        right = symbol_x-13

    limit = photo_x-15 if thumb else width-left
    title_limit = limit if wide or contain_image else width-left
    elements.append(_text(left, title_y, _short(project["title"], title_limit-left, title_size),
                          title_size, theme["accent_ink"], bold=True))
    summary_limit = limit if wide else width-left
    for i, line in enumerate(_wrap(project["summary"], summary_limit-left, summary_size, 2)):
        elements.append(_text(left, summary_y+summary_spacing*i, line, summary_size, theme["muted"]))

    if thumb:
        fit = 'meet' if contain_image else 'slice'
        clip = '' if contain_image else ' clip-path="url(#thumbnail)"'
        image_x, image_w = photo_x, photo_w
        if wide and contain_image:
            # Give the logo a slight optical overhang past the right-hand metrics.
            image_w = photo_h
            image_x = width - CARD_PAD - image_w + 18
        elements.append(
            f'<image href="{thumb[0]}" x="{image_x}" y="{photo_y}" width="{image_w}" height="{photo_h}" '
            f'preserveAspectRatio="xMidYMid {fit}"{clip} aria-hidden="true"/>'
        )
        if not contain_image:
            elements.append(f'<rect x="{photo_x}" y="{photo_y}" width="{photo_w}" height="{photo_h}" '
                            f'rx="6" fill="none" stroke="{theme["rule"]}"/>')

    size, gap = 11, 6
    remaining = limit-left
    chips = []
    # Topic syntax is lowercase ASCII; leave extra width for the widest system-font glyphs.
    for tag in project["tags"]:
        chip_width = 16 + ceil(size*sum(.94 if c in "mw" else .34 if c in "ijl" else
                                         .43 if c in "frt-" else .60 for c in tag))
        if chip_width > remaining:
            continue
        chips.append((tag, chip_width))
        remaining -= chip_width+gap
        if len(chips) == 3:
            break
    if chips:
        x = left
        elements.append('<g class="repo-topics" aria-hidden="true">')
        for tag, chip_width in chips:
            elements.extend([
                _rect(x, topics_y, chip_width, 20, theme["chip"], 10),
                f'<text x="{x+chip_width/2:g}" y="{topics_y+14}" text-anchor="middle" font-size="{size}" '
                f'fill="{theme["accent_ink"]}">{escape(tag)}</text>',
            ])
            x += chip_width+gap
        elements.append("</g>")

    language = project["language"]
    release = project["release"]
    release_x = left
    if language:
        language_x = left+18
        language_width = (right-language_x)//2 if release else right-language_x
        language_label = _short(language, language_width, 12)
        elements.extend([
            f'<circle cx="{left+6}" cy="{footer_y-4}" r="6" fill="{language_color}"/>',
            _text(language_x, footer_y, language_label, 12, theme["muted"]),
        ])
        release_x = language_x + _width(language_label, 12) + 18
    if release:
        label = _short(f"Release {release[0]}", int(right-release_x), 12)
        elements.append(_text(release_x, footer_y, label, 12, theme["muted"]))
    elements.append("</g>")
    return _card(width, height, project["title"], description, elements)


def _profile_data(
    account: str, info: dict, snapshot: dict, year: int,
) -> tuple[list[tuple[str, str]], list[tuple[str, int]], str]:
    window = snapshot.get("contributions")
    months = Counter()
    ytd = None
    last = None

    if window is not None:
        start, end = (date.fromisoformat(window[key]) for key in ("start", "end"))
        days = [_count(count) for count in window["days"]]
        if len(days) not in {365, 366} or (end-start).days+1 != len(days):
            raise ValueError("Contributions need a full dated 365- or 366-day window")
        january = date(year, 1, 1)
        if end.year != year or start > january:
            raise ValueError("The contribution calendar must cover the current UTC year to date")
        last = next((end - timedelta(days=i) for i, count in enumerate(reversed(days)) if count), None)
        ytd = sum(days[(january-start).days:])
        for i, count in enumerate(days[(january-start).days:]):
            day = january + timedelta(days=i)
            months[day.isoformat()[:7]] += count
        calendar = (
            f"GitHub contribution calendar for {year}, {january} through {end} UTC. "
            "Future months are not plotted, and the latest month may be partial. Dated monthly totals: "
            + ", ".join(f"{month}: {count:,}" for month, count in months.items()) + "."
        )
    else:
        calendar = "Annual contribution calendar unavailable."

    creation = info.get("created_at")
    if creation:
        created = date.fromisoformat(creation)
        when = f"Joined {MONTHS[created.month-1]} {created.year}"
        joined = f"Joined GitHub on {created.isoformat()}"
    else:
        when = joined = "Join date unavailable"
    public = _count(info["public_repos"])
    forks = sum(reason == "fork" for reason in snapshot.get("language_exclusions", {}).values())
    if forks:
        repositories = (f"{public:,} public {'repo' if public == 1 else 'repos'} "
                        f"({forks:,} {'fork' if forks == 1 else 'forks'})")
    else:
        repositories = f"{public:,} public {'repository' if public == 1 else 'repositories'}"
    rows = [
        ("activity", f"{ytd:,} contributions in {year}" if ytd is not None else f"{year} contributions: Unavailable"),
        ("repo", repositories),
        ("clock", when),
    ]
    description = f"{account}. {rows[0][1]}. Currently {rows[1][1]}. {joined}."
    if last:
        label = f"{MONTHS[last.month-1]} {last.day}"
        if last.year != year:
            label += f" {last.year}"
        rows.append(("calendar", f"Last contribution · {label}"))
        description += f" Last contribution on {last.isoformat()} UTC."
    description += f" {calendar}"
    return rows, list(months.items()), description


def _contribution_curve(points: list[tuple[float, float]]) -> str:
    # Use monotone tangents on the evenly spaced monthly points. Horizontal
    # tangents at a plateau or turning point prevent overshoot between months.
    deltas = [end[1]-start[1] for start, end in zip(points, points[1:])]
    tangents = [deltas[0]]
    for before, after in zip(deltas, deltas[1:]):
        tangents.append(2*before*after/(before+after) if before*after > 0 else 0)
    tangents.append(deltas[-1])

    x, y = points[0]
    segments = [f"M{x:.3f} {y:.3f}"]
    for i, ((x0, y0), (x1, y1)) in enumerate(zip(points, points[1:])):
        dx = (x1-x0)/3
        segments.append(f"C{x0+dx:.3f} {y0+tangents[i]/3:.3f} "
                        f"{x1-dx:.3f} {y1-tangents[i+1]/3:.3f} {x1:.3f} {y1:.3f}")
    return "".join(segments)


def _profile_card(
    account: str, rows: list[tuple[str, str]], months: list[tuple[str, int]],
    description: str, *, compact: bool, motion: bool,
) -> bytes:
    width, height = (PAIR_CARD_WIDTH, 234) if compact else (PROFILE_WIDTH, 200)
    left, top, baseline = (CARD_PAD, 144, 200) if compact else (265, 50, 160)
    right = width-CARD_PAD-34
    first_y, row_gap = (66, 22) if compact else (84, 28)
    extra_height = (len(rows)-3)*row_gap if compact else 0
    height += extra_height
    top += extra_height
    baseline += extra_height
    info_x = CARD_PAD+21
    limit = width-CARD_PAD-info_x if compact else left-info_x-16
    body = []
    theme = THEME
    body.append(_text(CARD_PAD, 40, _short(account, limit+21, 22), 22, theme["accent_ink"]))
    for i, (icon, label) in enumerate(rows):
        y = first_y+i*row_gap
        size = 13 if icon == "calendar" and not compact else 14
        line_limit = left-info_x-6 if size == 13 else limit
        body.extend([_icon(icon, CARD_PAD, y-14, theme["muted"], 16),
                     _text(info_x, y, _short(label, line_limit, size), size, theme["muted"])])

    if not months:
        body.append(_text(left, 137 if compact else 105, "Annual contributions unavailable", 13, theme["muted"]))
        return _card(width, height, f"{account} profile", description, body)

    body.append(_text(right, 133+extra_height if compact else 35, "GitHub contributions", 10, theme["muted"], end=True))
    peak = max(count for _, count in months)
    tick_target = 3 if compact else 9
    decade = 10**max(0, len(str(max(peak, 1)))-2)
    tick_step = next(step*decade for step in (1, 2, 5, 10, 20, 50, 100)
                     if step*decade*tick_target >= peak)
    ceiling = max(tick_step, ((peak+tick_step-1)//tick_step)*tick_step)

    def y_at(value: int) -> float:
        return baseline - (baseline-top)*value/ceiling

    body.append(f'<path d="M{left} {baseline}H{right}V{top}" fill="none" stroke="{theme["rule"]}"/>')
    for count in range(0, ceiling+1, tick_step):
        y = y_at(count)
        label = f"{count:,}"
        if _width(label, 10) > width-CARD_PAD-right-9:
            label = _metric_value(count)
        body.extend([f'<path d="M{right} {y:.2f}h5" stroke="{theme["rule"]}"/>',
                     _text(right+9, y+3, label, 10, theme["muted"])])

    step = (right-left)/(len(MONTHS)-1)
    points = [(left+(int(month[-2:])-1)*step, y_at(value)) for month, value in months]
    if peak and len(points) > 1:
        rail = _contribution_curve(points)
        body.extend([
            f'<defs><linearGradient id="activity-intensity" gradientUnits="userSpaceOnUse" '
            f'x1="0" x2="0" y1="{baseline}" y2="{top}">'
            f'<stop offset="0" stop-color="{theme["accent"]}" stop-opacity="0.10"/>'
            f'<stop offset="0.48" stop-color="{theme["accent"]}" stop-opacity="0.45"/>'
            f'<stop offset="1" stop-color="{theme["accent_ink"]}" stop-opacity="0.98"/>'
            '</linearGradient></defs>',
            f'<path class="contributions-area" d="{rail}V{baseline}H{points[0][0]:.3f}Z" fill="url(#activity-intensity)"/>',
            f'<path class="contributions-line" d="{rail}" fill="none" stroke="{theme["accent_ink"]}" stroke-width="1"/>',
        ])
    elif peak:
        x, y = points[0]
        body.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="2" fill="{theme["accent_ink"]}"/>')

    if motion and peak and len(points) > 1:
        body.extend([
            _sheen(points[0][0], points[-1][0]),
            '<g class="sheen" display="none" aria-hidden="true">',
            f'<path d="{rail}V{baseline}H{points[0][0]:.3f}Z" fill="url(#sheen)" opacity="0.24"/>',
            f'<path d="{rail}" fill="none" stroke="url(#sheen)" stroke-width="1.7" opacity="0.72"/>',
            '</g>',
        ])
    for index, label in enumerate(MONTHS):
        x = left+index*step
        body.extend([f'<path class="month-tick" d="M{x:.2f} {baseline}v5" stroke="{theme["rule"]}"/>',
                     f'<text class="month-label" x="{x:.2f}" y="{baseline+16}" font-size="10" '
                     f'fill="{theme["muted"]}" text-anchor="middle">{label}</text>'])
    return _card(width, height, f"{account} profile", description, body)


def _stats_rows(data: dict, created: str) -> list[tuple[str, int | None, str]]:
    if not isinstance(data, dict) or set(data) != {"start", "end", "stars", "commits", "prs", "issues", "contributed_to"}:
        raise ValueError("Snapshot all-time stats are missing or invalid; refresh the public snapshot")
    first, end = (date.fromisoformat(data[key]) for key in ("start", "end"))
    if first.isoformat() != data["start"] or data["start"] != created or end.isoformat() != data["end"] or end < first:
        raise ValueError("Stats must cover the UTC window from account creation to the snapshot")

    fields = (
        ("stars", "Stars", "currently retained stars on owned public repositories, not historical star events"),
        ("commits", "Commits", "unique GitHub-indexed authored commit SHAs on public default branches"),
        ("prs", "PRs", "indexed authored public pull requests; not reviews"),
        ("issues", "Issues", "indexed authored public issues; not pull requests"),
        ("contributed_to", "Contributed to",
         "verified lower bound, not a complete total: distinct public repositories supported by indexed "
         "authored PRs or issues, unmirrored authored commits on owned non-forks, or direct public branch pushes, "
         "opened PRs or opened issues in the available Events feed"),
    )
    if data["contributed_to"] == 0:
        raise ValueError("A contribution lower bound needs positive evidence or must be unavailable")
    return [(label, None if data[key] is None else _count(data[key]), scope) for key, label, scope in fields]


def _stats_value(value: int | None) -> str:
    return "Unavailable" if value is None else f"{value:,}"


def _share_bar(x: int, y: float, share: float, color: str) -> str:
    width = 142
    return (
        '<g aria-hidden="true">'
        + _rect(x, y, width, 2.5, THEME["track"], 1.25)
        + (_rect(x, y, width*share, 2.5, color, 1.25) if share else "")
        + '</g>'
    )


def _donut(slices: list[tuple[int, str]], *, motion: bool) -> list[str]:
    slices = [(value, color) for value, color in slices if value > 0]
    cx, cy = DONUT_CENTER
    outer, inner = DONUT_OUTER, DONUT_INNER
    radius = (outer+inner)/2
    body = ['<g class="donut" aria-hidden="true">']
    if len(slices) <= 1:
        color = slices[0][1] if slices else THEME["track"]
        body.append(f'<circle cx="{cx}" cy="{cy}" r="{radius:g}" fill="none" stroke="{color}" '
                    f'stroke-width="{outer-inner}"/>')
    else:
        def point(r: int, theta: float) -> str:
            return f"{cx+r*cos(theta):.4f} {cy+r*sin(theta):.4f}"

        total = sum(value for value, _ in slices)
        angle = -tau/4
        for value, color in slices:
            share = value/total
            end = angle+share*tau
            # Two arcs keep a nearly full sector visible when its endpoints round together.
            stops = [(angle+end)/2, end] if share > .5 else [end]
            outer_arcs = "".join(f"A{outer} {outer} 0 0 1 {point(outer, stop)}" for stop in stops)
            inner_stops = [*reversed(stops[:-1]), angle]
            inner_arcs = "".join(f"A{inner} {inner} 0 0 0 {point(inner, stop)}" for stop in inner_stops)
            sector = f"M{point(outer, angle)}{outer_arcs}L{point(inner, end)}{inner_arcs}Z"
            stroke = min(1.0, inner*share*tau/3)
            body.append(f'<path d="{sector}" fill="{color}" stroke="{THEME["paper"]}" '
                        f'stroke-width="{stroke:.3f}" stroke-linejoin="round"/>')
            angle = end
    body.append('</g>')
    if motion and slices:
        body.extend([
            _sheen(cx-outer, cx+outer),
            f'<circle class="sheen" display="none" aria-hidden="true" cx="{cx}" cy="{cy}" r="{radius:g}" '
            f'fill="none" stroke="url(#sheen)" stroke-width="{outer-inner}" opacity="0.24"/>',
            f'<circle class="sheen" display="none" aria-hidden="true" cx="{cx}" cy="{cy}" r="{outer-1.6:g}" '
            'fill="none" stroke="url(#sheen)" stroke-width="1.3" opacity="0.52"/>',
        ])
    return body


def _stats_card(
    rows: list[tuple[str, int | None, str]], description: str, slices: list[tuple[int, str]], *, motion: bool,
) -> bytes:
    theme = THEME
    heading = "GitHub Stats"
    body = [_text(CARD_PAD, 40, heading, 22, theme["accent_ink"])]
    total = sum(value for value, _ in slices)
    for i, ((icon, color), (label, number, _)) in enumerate(zip(STATS_COLORS.items(), rows)):
        y = 74+ROW_GAP*i
        size = 11 if number is None else 14
        value = _stats_value(number)
        if number is not None:
            prefix = "≥ " if label == "Contributed to" else ""
            if _width(prefix + value, size) > 54:
                value = _metric_value(number)
            value = prefix + value
        body.extend([
            _icon(icon, CARD_PAD, y-14, color if number is not None else theme["muted"], 16),
            _text(CARD_PAD+21, y, label, 14, theme["muted"]),
            _text(160, y, value, size, theme["muted"]),
        ])
        if total and number is not None:
            body.append(_share_bar(CARD_PAD+21, y+5, number/total, color))
    body.extend(_donut(slices, motion=motion))
    return _card(PAIR_CARD_WIDTH, PAIR_CARD_HEIGHT, heading, description, body)


def _language_card(
    languages: list[tuple[str, int]], scope: str, colors: dict[str, str], *, motion: bool,
) -> bytes:
    heading = "Top Languages"
    total_bytes = sum(amount for _, amount in languages)
    body = [_text(CARD_PAD, 40, heading, 22, THEME["accent_ink"])]
    if not total_bytes:
        description = "No language data in this snapshot."
        body.append(_text(CARD_PAD, 74, description, 14, THEME["muted"]))
    else:
        label_x = CARD_PAD+21
        for i, (name, amount) in enumerate(languages):
            y = 74+ROW_GAP*i
            body.extend([
                f'<circle cx="{CARD_PAD+8}" cy="{y-5:g}" r="4" fill="{colors[name]}"/>',
                _text(label_x, y, _short(name, 150-label_x, 14), 14, THEME["muted"]),
                _text(160, y, f"{amount/total_bytes:.1%}", 14, THEME["muted"]),
                _share_bar(label_x, y+5, amount/total_bytes, colors[name]),
            ])
        description = f"Language share by source bytes {scope}. " + "; ".join(
            f"{name}: {amount/total_bytes:.1%} ({amount:,} bytes)" for name, amount in languages
        )
    slices = [(amount, colors[name]) for name, amount in languages]
    body.extend(_donut(slices, motion=motion))
    return _card(PAIR_CARD_WIDTH, PAIR_CARD_HEIGHT, heading, description, body)


def _picture(stem: str, alt: str, width: int | None = None, *, source: str = "") -> str:
    dimensions = f' width="{width}"' if width else ""
    image = f'<img src="{OUT}/{stem}.svg"{dimensions} alt="{escape(alt)}">'
    return f"<picture>{source}{image}</picture>" if source else image


def _centered_row(items: list[str]) -> str:
    return '<p align="center">\n' + "\n".join(items) + "\n</p>"


def render(root: Path, config: dict, snapshot: dict) -> dict[str, bytes]:
    """Return UTF-8 README/SVG outputs without writing to the checkout."""
    root = root.resolve()
    account = config["account"]
    info = snapshot["account"]
    if not HANDLE.fullmatch(account) or info["login"].casefold() != account.casefold():
        raise ValueError("Snapshot must match the configured GitHub account")
    stats = _stats_rows(snapshot.get("stats"), info.get("created_at"))
    period = snapshot["stats"]
    year = date.fromisoformat((snapshot.get("contributions") or period)["end"]).year
    stats_alt = (
        f"All-time public GitHub stats, {period['start']} through {period['end']} UTC. "
        + "; ".join(
            f"{label}: {'at least ' if label == 'Contributed to' and number is not None else ''}"
            f"{_stats_value(number)} ({scope})" for label, number, scope in stats
        ) + "."
    )
    stats_slices = [(number, color) for (_, number, _), color in zip(stats, STATS_COLORS.values()) if number]
    if stats_slices:
        stats_alt += " The chart compares the available counts displayed on this card."
    exclusions = snapshot.get("language_exclusions", {})
    if "language_exclusions" in snapshot and (
        not isinstance(exclusions, dict) or not isinstance(snapshot.get("owned_languages"), dict)
        or any(reason not in ("fork", "mirror") for reason in exclusions.values())
    ):
        raise ValueError("Invalid language exclusions or missing repository language counts")
    profile, months, profile_alt = _profile_data(account, info, snapshot, year)

    available = {repo.casefold(): facts for repo, facts in snapshot["projects"].items()}
    projects = []
    seen = set()

    for source in config["projects"]:
        repo = source["repo"]
        _, repo_name = _repo_parts(repo)
        key = repo.casefold()
        if key in seen:
            raise ValueError("Featured repositories must be unique")
        seen.add(key)
        facts = available.get(key)
        if facts is None:
            continue
        if type(facts["archived"]) is not bool:
            raise ValueError("Archived status must be a boolean")
        language_values = {_plain(name): _count(n) for name, n in facts["languages"].items()}
        language = min((name for name, n in language_values.items() if n),
                       key=lambda name: (-language_values[name], name.casefold(), name), default=None)
        thumbnail = _thumbnail(root, source["image"], source["image_alt"]) if source["image"] else None
        image_fit = source.get("image_fit", "cover")
        if image_fit not in ("contain", "cover"):
            raise ValueError("Thumbnail fit must be contain or cover")
        accent = source.get("accent", "accent_ink")
        if accent not in ("blue", "gold", "accent_ink"):
            raise ValueError("Unknown project accent")
        metrics = {}
        for name in ("stars", "forks", "downloads"):
            value = facts[name]
            metrics[name] = _count(value) if value is not None else None
        projects.append({
            "title": _plain(source["title"]), "summary": _plain(source["summary"]),
            "repo": f"{GITHUB}/{repo}", "slug": repo_name.lower(),
            "archived": facts["archived"],
            "tags": _topic_tags(facts.get("topics"), source.get("tags", [])), **metrics,
            "release": _released_url(repo, facts["latest_release"]) if facts["latest_release"] else None,
            "thumbnail": thumbnail,
            "image_fit": image_fit, "accent": THEME[accent],
            "language": language,
        })

    if "owned_languages" in snapshot:
        owned = snapshot["owned_languages"]
        if owned is not None:
            if not isinstance(owned, dict) or len(owned) + len(exclusions) != info["public_repos"]:
                raise ValueError("Language data and exclusions must cover all owned public repositories")
            by_repo = {slug.casefold(): counts for slug, counts in owned.items()}
            excluded = {slug.casefold() for slug in exclusions}
            if (len(by_repo.keys() | excluded) != info["public_repos"]
                    or any(_repo_parts(slug)[0].casefold() != account.casefold() for slug in (*owned, *exclusions))
                    or any(not isinstance(counts, dict) for counts in owned.values())):
                raise ValueError("Expected distinct owned repositories with language counts")
            for slug, facts in available.items():
                if (slug.startswith(account.casefold() + "/") and slug not in excluded
                        and by_repo.get(slug) != facts["languages"]):
                    raise ValueError("Owned and featured repository language data disagree")
        entries = (owned or {}).values()
        scope_label = "owned public repositories"
        if "language_exclusions" in snapshot:
            scope_label += " excluding forks and mirrors"
    else:
        entries = [facts["languages"] for facts in available.values()]
        scope_label = "featured public repositories"
    language_bytes: Counter[str] = Counter()
    covered = 0
    for entry in entries:
        counts = {_plain(name): _count(n) for name, n in entry.items()}
        language_bytes.update(counts)
        covered += int(any(counts.values()))
    scope = f"in {covered} of {len(entries)} {scope_label}"
    languages = sorted(((name, n) for name, n in language_bytes.items() if n),
                       key=lambda pair: (-pair[1], pair[0].casefold(), pair[0]))
    palette = LANGUAGE_COLORS
    if len(languages) > 5:
        languages = languages[:4] + [("Other", sum(n for _, n in languages[4:]))]
        palette = (*LANGUAGE_COLORS[:4], THEME["muted"])
    colors = {name: color for (name, _), color in zip(languages, palette)}

    files: dict[str, bytes] = {}
    readme = [
        "<!-- Generated from the local verified snapshot; edit profile configuration instead. -->",
    ]
    tiles = []
    single_project = len(projects) == 1
    for i, project in enumerate(projects):
        stem = f'project-{i+1}-{project["slug"]}'
        project_stats = [
            f'Stars: {_stats_value(project["stars"])} (currently retained stars)',
            f'Forks: {_stats_value(project["forks"])} (current GitHub fork count)',
            f'Downloads: {_stats_value(project["downloads"])} '
            '(currently available uploaded assets on published public GitHub releases)',
        ]
        metadata = (
            f'{project["title"]}. {project["summary"]} Public repository totals: '
            + "; ".join(project_stats) + "."
        )
        metadata += " Archived on GitHub." if project["archived"] else " Not archived on GitHub."
        if project["tags"]:
            metadata += " Topics: " + ", ".join(project["tags"]) + "."
        if project["language"]:
            metadata += f' Primary language by source bytes: {project["language"]}.'
        if project["release"]:
            metadata += f' Latest release: {project["release"][0]}.'
        if project["thumbnail"]:
            metadata += " " + project["thumbnail"][1]
        motion = not project["archived"]
        layouts = ((stem, "", False),)
        if single_project:
            layouts = ((f"{stem}-compact", COMPACT_MEDIA, False), (f"{stem}-wide", "", True))
        sources = []
        language_color = colors.get(project["language"], THEME["muted"])
        for variant, media, wide in layouts:
            files[f"{OUT}/{variant}.svg"] = _project_card(project, language_color, metadata, motion=motion, wide=wide)
            if motion:
                files[f"{OUT}/{variant}-still.svg"] = _project_card(project, language_color, metadata, motion=False, wide=wide)
                still_media = " and ".join(filter(None, (media, "(prefers-reduced-motion: reduce)")))
                sources.append(f'<source media="{still_media}" srcset="{OUT}/{variant}-still.svg">')
            if media:
                sources.append(f'<source media="{media}" srcset="{OUT}/{variant}.svg">')
        image = _picture(layouts[-1][0], metadata, None if single_project else PAIR_CARD_WIDTH, source="".join(sources))
        tiles.append(f'<a href="{escape(project["repo"])}">{image}</a>')

    for stem, compact in (("activity", False), ("activity-compact", True)):
        for suffix, motion in (("", True), ("-still", False)):
            files[f"{OUT}/{stem}{suffix}.svg"] = _profile_card(
                account, profile, months, profile_alt, compact=compact, motion=motion,
            )
    for suffix, motion in (("", True), ("-still", False)):
        files[f"{OUT}/stats{suffix}.svg"] = _stats_card(stats, stats_alt, stats_slices, motion=motion)
        files[f"{OUT}/languages{suffix}.svg"] = _language_card(languages, scope, colors, motion=motion)

    language_total = sum(n for _, n in languages)
    languages_alt = (
        f"Language share by source bytes {scope}: "
        + ", ".join(f"{name} {n/language_total:.1%}" for name, n in languages)
        if language_total else "No language data in the public repository snapshot."
    )
    reduced = "(prefers-reduced-motion: reduce)"
    stats_picture = _picture("stats", stats_alt, PAIR_CARD_WIDTH,
                             source=f'<source media="{reduced}" srcset="{OUT}/stats-still.svg">')
    language_picture = _picture("languages", languages_alt, PAIR_CARD_WIDTH,
                                source=f'<source media="{reduced}" srcset="{OUT}/languages-still.svg">')
    stats_html = f'<a href="{GITHUB}/{account}">{stats_picture}</a>'
    activity_source = (
        f'<source media="{COMPACT_MEDIA} and {reduced}" srcset="{OUT}/activity-compact-still.svg">'
        f'<source media="{COMPACT_MEDIA}" srcset="{OUT}/activity-compact.svg">'
        f'<source media="{reduced}" srcset="{OUT}/activity-still.svg">'
    )
    if tiles:
        readme.append("## Projects")
        intro = _plain(config.get("intro", ""))
        if intro:
            readme.append(f"<p>{escape(intro)}</p>")
        for i in range(0, len(tiles), 2):
            readme.append(_centered_row(tiles[i:i+2]))
    readme.extend([
        "## Activity",
        _centered_row([_picture("activity", profile_alt, source=activity_source)]),
        "## Stats",
        _centered_row([stats_html, language_picture]),
    ])
    files["README.md"] = ("\n\n".join(readme) + "\n").encode("utf-8")
    return files
