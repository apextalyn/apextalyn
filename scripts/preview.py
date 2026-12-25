"""Capture the generated profile in a local, GitHub-like Chromium frame."""

import argparse
import html
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = """
:root {font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
       color-scheme:light; --bg:#fff; --border:#d0d7de; --text:#1f2328; --dim:#59636e; --link:#0969da}
:root[data-theme=dark] {color-scheme:dark; --bg:#0d1117; --border:#30363d; --text:#f0f6fc; --dim:#9198a1; --link:#4493f8}
* {box-sizing:border-box}
body {margin:0; padding:24px; background:var(--bg); color:var(--text)}
main {width:min(100%, 904px); margin:auto; padding:24px 32px 32px; border:1px solid var(--border); border-radius:6px}
nav {margin-bottom:20px; font:12px ui-monospace, Consolas, monospace; color:var(--dim)}
article img {max-width:100%; height:auto; vertical-align:baseline}
article table {max-width:100%; margin:0 auto 16px; border-spacing:0; border-collapse:collapse}
article td {padding:6px 12px; border:1px solid var(--border)}
article h1, article h2 {margin:16px 0; padding-bottom:.3em; border-bottom:1px solid var(--border); line-height:1.25}
article h1 {font-size:2em} article h2 {font-size:1.5em}
article p {margin:0 0 16px} article > :last-child {margin-bottom:0}
article a {color:var(--link)}
@media(max-width:600px) {body{padding:10px} main{padding:16px} article td{padding:5px}}
"""


def browser_path(explicit):
    candidates = [
        explicit, shutil.which("chrome"), shutil.which("chromium"), shutil.which("msedge"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    return next((str(Path(p)) for p in candidates if p and Path(p).is_file()), None)


def html_markdown(env):
    pwsh = shutil.which("pwsh")
    if not pwsh:
        raise RuntimeError("PowerShell 7 (pwsh) with ConvertFrom-Markdown is required for previews")
    convert = (
        "$ErrorActionPreference='Stop'; "
        "[Console]::InputEncoding=[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
        "(ConvertFrom-Markdown -InputObject ([Console]::In.ReadToEnd())).Html"
    )
    job = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-Command", convert],
        input=(ROOT / "README.md").read_bytes(), capture_output=True, check=True, env=env, timeout=25,
    )
    return job.stdout.decode("utf-8-sig")


def render_html(markdown, theme):
    base = html.escape(ROOT.as_uri() + "/", quote=True)
    return f"""<!doctype html>
<html lang="en" data-theme="{theme}">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src file: data:; style-src 'unsafe-inline'">
<base href="{base}">
<title>apextalyn profile preview ({theme})</title>
<style>{CSS}</style>
<main id="profile"><nav>apextalyn / README.md</nav><article>{markdown}</article></main>
</html>
"""


def render_frame(markdown, theme, width, height):
    # Chromium may enforce a minimum window width. An iframe has the requested CSS viewport.
    document = html.escape(render_html(markdown, theme), quote=True)
    return f"""<!doctype html>
<meta charset="utf-8">
<style>html,body{{margin:0;padding:0;overflow:hidden}}
iframe{{display:block;border:0;width:{width}px;height:{height}px}}</style>
<script>
async function measureFrame(frame) {{
  const doc = frame.contentDocument, root = document.documentElement;
  const loaded = await Promise.all([...doc.images].map(img => img.decode().then(() => true, () => false)));
  root.dataset.previewWidth = frame.contentWindow.innerWidth;
  root.dataset.previewHeight = Math.ceil(doc.getElementById('profile').getBoundingClientRect().bottom + 24);
  root.dataset.previewImages = loaded.filter(Boolean).length + "/" + loaded.length;
  root.dataset.previewOverflow = doc.documentElement.scrollWidth > frame.contentWindow.innerWidth;
}}
</script>
<iframe title="Profile preview" onload="measureFrame(this)" srcdoc="{document}"></iframe>
"""


def capture(chrome, width, env, scratch, markdown, theme):
    page = scratch / f"profile-{theme}.html"
    page.write_text(render_frame(markdown, theme, width, 1200), encoding="utf-8")
    isolated = scratch / ("browser-" + theme)
    flags = [
        chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        "--disable-background-networking", "--disable-component-update", "--disable-breakpad",
        "--disable-extensions", "--dns-prefetch-disable", "--hide-scrollbars", "--force-device-scale-factor=1",
        "--force-prefers-reduced-motion",
        f"--user-data-dir={isolated}", f"--disk-cache-dir={isolated / 'cache'}",
    ]

    def run(height, option):
        return subprocess.run(
            flags + [f"--window-size={width},{height}", "--virtual-time-budget=2000", option, page.as_uri()],
            capture_output=True, check=True, env=env, timeout=55,
        )

    dom = run(1200, "--dump-dom").stdout.decode("utf-8", "replace")
    actual_width = re.search(r'data-preview-width="(\d+)"', dom)
    height = re.search(r'data-preview-height="(\d+)"', dom)
    images = re.search(r'data-preview-images="(\d+)/(\d+)"', dom)
    if not actual_width or int(actual_width[1]) != width:
        raise RuntimeError(f"{theme} preview did not use the requested viewport width")
    if not height or not images or images[1] != images[2] or int(images[1]) < 3:
        raise RuntimeError(f"{theme} preview did not load every profile image")
    if 'data-preview-overflow="true"' in dom:
        raise RuntimeError(f"{theme} preview extends beyond the viewport")
    target = scratch / f"profile-{theme}.png"
    viewport_height = max(480, int(height[1]))
    page.write_text(render_frame(markdown, theme, width, viewport_height), encoding="utf-8")
    run(viewport_height, f"--screenshot={target}")
    png = target.read_bytes()
    if png[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">2I", png[16:24]) != (width, viewport_height):
        raise RuntimeError(f"unexpected {theme} screenshot data or dimensions")
    return png, viewport_height


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", help="path to an installed Chromium-based browser")
    parser.add_argument("--width", type=int, default=1280, help="preview viewport in pixels")
    args = parser.parse_args()
    chrome = browser_path(args.chrome)
    if chrome is None:
        parser.error("could not find an installed Chrome, Chromium, or Edge")
    if not 360 <= args.width <= 1600:
        parser.error("choose a width between 360 and 1600 pixels")
    output = ROOT / "previews"
    output.mkdir(exist_ok=True)
    attributes = output.lstat()
    if output.is_symlink() or getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        parser.error("previews must be a regular directory in the project")
    with tempfile.TemporaryDirectory(prefix=".preview-", dir=ROOT) as folder:
        scratch = Path(folder).resolve(strict=True)
        if scratch.parent != ROOT or not scratch.name.startswith(".preview-"):
            raise RuntimeError("unexpected preview workspace")
        env = dict(os.environ)
        for key in ("TMP", "TEMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                    "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
            env[key] = str(scratch)
        env["PSModuleAnalysisCachePath"] = str(scratch / "ps-cache")
        markup = html_markdown(env)
        rendered = {theme: capture(chrome, args.width, env, scratch, markup, theme) for theme in ("light", "dark")}
        for theme, (png, height) in rendered.items():
            dest = output / f"profile-{theme}.png"
            if dest.is_symlink() or (dest.exists() and
                getattr(dest.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise RuntimeError(f"linked preview target: {dest.name}")
            dest.write_bytes(png)
            print(f"{dest.relative_to(ROOT)}: {args.width} × {height}, {len(png)} bytes")


if __name__ == "__main__":
    main()
