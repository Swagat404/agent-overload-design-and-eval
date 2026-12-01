"""Build the article's web page: docs/article.md -> site/_site/ (index.html and its figures).

    pip install markdown==3.7
    python site/build.py

The page is published to GitHub Pages from the gh-pages branch. Links into the repository (the design document,
result files) point at GitHub; figures are copied next to the page.
"""

from __future__ import annotations

import html
import re
import shutil
from datetime import date
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "docs" / "article.md"
OUT = Path(__file__).resolve().parent / "_site"
REPO = "https://github.com/Swagat404/agent-overload-design-and-eval"
URL = "https://swagat404.github.io/agent-overload-design-and-eval/"
AUTHOR = "Swagat Bhowmik"
PUBLISHED = date(2026, 12, 1)


def split_front(text: str):
    """The first H1 is the title and the italic line under it the dek; the rest is the body."""

    lines = text.splitlines()
    title = lines[0].lstrip("# ").strip()
    rest = lines[1:]
    while rest and not rest[0].strip():
        rest.pop(0)
    dek = ""
    if rest and rest[0].startswith("*") and rest[0].endswith("*"):
        dek = rest.pop(0).strip("*").strip()
    return title, dek, "\n".join(rest)


def render(body: str) -> str:
    md = markdown.Markdown(extensions=["tables", "fenced_code", "smarty", "toc"],
                           extension_configs={"toc": {"permalink": False}})
    out = md.convert(body)
    # links into the repository resolve on GitHub
    out = re.sub(r'href="(?!https?:|#|mailto:)([^"]+\.md)(#[^"]*)?"',
                 lambda m: f'href="{REPO}/blob/main/docs/{m.group(1)}{m.group(2) or ""}"', out)
    # figures: lazy, and wrapped so they can be styled as figures
    out = re.sub(r'<p>(<img [^>]*>)</p>', lambda m: "<figure>" + m.group(1).replace("<img ", '<img loading="lazy" ') + "</figure>", out)
    # wide tables scroll on small screens instead of overflowing the page
    out = out.replace("<table>", '<div class="table"><table>').replace("</table>", "</table></div>")
    return out


def page(title: str, dek: str, body_html: str, words: int) -> str:
    minutes = max(1, round(words / 230))
    desc = html.escape(dek or title)
    t = html.escape(title)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{t}</title>
<meta name="description" content="{desc}">
<meta name="author" content="{AUTHOR}">
<meta property="og:type" content="article">
<meta property="og:title" content="{t}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{URL}">
<meta property="og:image" content="{URL}share.png">
<meta name="twitter:card" content="summary_large_image">
<link rel="canonical" href="{URL}">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%23257de0'/%3E%3Cpath d='M9 11h14M9 16h10M9 21h6' stroke='white' stroke-width='2.6' stroke-linecap='round'/%3E%3C/svg%3E">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;1,8..60,400&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
:root {{
  --bg: #fdfdfc; --text: #1c1c1a; --muted: #6b6b66; --rule: #e7e6e1; --soft: #f4f3ef;
  --link: #1f63b8; --accent: #257de0; --code-bg: #f3f2ee;
  --serif: "Source Serif 4", Georgia, "Times New Roman", serif;
  --sans: Inter, system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
}}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg: #161615; --text: #e9e8e3; --muted: #9b9a94; --rule: #2d2d2a; --soft: #1e1e1c;
          --link: #7cb2f2; --accent: #338ced; --code-bg: #20201e; }}
}}
* {{ box-sizing: border-box; }}
html {{ -webkit-text-size-adjust: 100%; }}
body {{ margin: 0; background: var(--bg); color: var(--text); font: 400 19px/1.68 var(--serif);
        font-optical-sizing: auto; text-rendering: optimizeLegibility; }}
.top {{ max-width: 720px; margin: 0 auto; padding: 22px 20px 0; display: flex; justify-content: space-between;
        align-items: center; font: 500 14px/1 var(--sans); }}
.top a {{ color: var(--muted); text-decoration: none; }}
.top a:hover {{ color: var(--text); }}
main {{ max-width: 720px; margin: 0 auto; padding: 56px 20px 40px; }}
header.article h1 {{ font: 700 clamp(32px, 5.2vw, 44px)/1.12 var(--sans); letter-spacing: -0.022em; margin: 0 0 14px; }}
header.article .dek {{ font: italic 400 21px/1.45 var(--serif); color: var(--muted); margin: 0 0 22px; }}
header.article .meta {{ font: 400 14px/1.5 var(--sans); color: var(--muted); padding-bottom: 28px;
                        border-bottom: 1px solid var(--rule); margin-bottom: 36px; }}
header.article .meta a {{ color: var(--muted); }}
h2 {{ font: 650 25px/1.3 var(--sans); letter-spacing: -0.012em; margin: 2.2em 0 0.55em; }}
h3 {{ font: 600 19px/1.35 var(--sans); margin: 1.8em 0 0.5em; }}
p, ul, ol {{ margin: 0 0 1.05em; }}
li {{ margin: 0.3em 0; }}
strong {{ font-weight: 600; }}
a {{ color: var(--link); text-decoration-thickness: 1px; text-underline-offset: 2px; }}
blockquote {{ margin: 1.4em 0; padding: 0.2em 0 0.2em 1.1em; border-left: 3px solid var(--accent); color: var(--muted);
              font-style: italic; }}
code {{ font: 400 0.82em/1 var(--mono); background: var(--code-bg); padding: 0.14em 0.36em; border-radius: 4px; }}
pre {{ background: var(--code-bg); border-radius: 8px; padding: 14px 16px; overflow-x: auto; margin: 1.2em 0 1.4em;
       font: 400 14px/1.55 var(--mono); }}
pre code {{ background: none; padding: 0; font-size: inherit; line-height: inherit; }}
figure {{ margin: 1.8em 0; }}
figure img {{ display: block; width: 100%; height: auto; border-radius: 6px; }}
.table {{ overflow-x: auto; margin: 1.4em 0 1.6em; }}
table {{ width: 100%; border-collapse: collapse; font: 400 15px/1.45 var(--sans); font-variant-numeric: tabular-nums; }}
th {{ text-align: left; font-weight: 600; border-bottom: 1.5px solid var(--text); padding: 8px 10px 8px 0; vertical-align: bottom; }}
td {{ border-bottom: 1px solid var(--rule); padding: 8px 10px 8px 0; vertical-align: top; }}
th:not(:first-child), td:not(:first-child) {{ white-space: nowrap; }}
.table + p > em:only-child {{ display: block; margin-top: -0.9em; font: italic 400 14px/1.5 var(--sans); color: var(--muted); }}
hr {{ border: 0; border-top: 1px solid var(--rule); margin: 2.4em 0; }}
footer {{ max-width: 720px; margin: 0 auto; padding: 28px 20px 64px; border-top: 1px solid var(--rule);
          font: 400 14px/1.6 var(--sans); color: var(--muted); }}
footer a {{ color: var(--muted); }}
@media (max-width: 600px) {{
  body {{ font-size: 17.5px; }}
  main {{ padding-top: 36px; }}
  header.article .dek {{ font-size: 19px; }}
  h2 {{ font-size: 22px; }}
  table {{ font-size: 14px; }}
  td:first-child, th:first-child {{ min-width: 10.5em; }}
}}
</style>
</head>
<body>
<nav class="top"><a href="{URL}">Agent overload</a><a href="{REPO}">Code on GitHub &rarr;</a></nav>
<main>
<article>
<header class="article">
<h1>{t}</h1>
{f'<p class="dek">{html.escape(dek)}</p>' if dek else ''}
<div class="meta">{AUTHOR} &middot; {PUBLISHED:%B} {PUBLISHED.day}, {PUBLISHED.year} &middot; {minutes} min read &middot;
<a href="{REPO}">code, data and every result</a></div>
</header>
{body_html}
</article>
</main>
<footer>
The design, the benchmarks and every result file are in the
<a href="{REPO}">repository</a>; the reasoning behind each decision is in
<a href="{REPO}/blob/main/docs/design.md">the design document</a>.
Built on <a href="https://github.com/shlokkhemani/OpenPoke">OpenPoke</a> by Shlok Khemani.
Benchmark mail from the public <a href="https://www.cs.cmu.edu/~enron/">Enron corpus</a>. MIT licensed.
</footer>
</body>
</html>
"""


def main() -> None:
    title, dek, body = split_front(SRC.read_text())
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(ROOT / "docs" / "figures", OUT / "figures")
    (OUT / "index.html").write_text(page(title, dek, render(body), len(body.split())))
    shutil.copy(Path(__file__).resolve().parent / "share.png", OUT / "share.png")  # the link preview image
    (OUT / ".nojekyll").write_text("")
    print(OUT / "index.html")


if __name__ == "__main__":
    main()
