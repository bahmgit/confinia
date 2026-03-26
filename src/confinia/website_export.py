from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List

from .util import ensure_dir, hash_file, slugify, write_json, write_text


_ARTICLE_TAGS_BLOCK_RE = re.compile(r'(<div id="article-tags">)(.*?)(</div>)', re.DOTALL)
_TITLE_RE = re.compile(r"<h2>(.*?)</h2>", re.DOTALL | re.IGNORECASE)
_PUBLISHED_RE = re.compile(r'<meta property="article:published_time" content="([^"]+)"', re.IGNORECASE)
_TAG_RE = re.compile(r'<meta property="article:tag" content="([^"]+)"', re.IGNORECASE)
_GENERATED_MARKER_RE = re.compile(r"<!--\s*CONFINIA_GENERATED\b", re.IGNORECASE)


def _format_display_date(raw_date: str) -> str:
    try:
        parsed = datetime.strptime(raw_date[:10], "%Y-%m-%d")
    except ValueError:
        return raw_date
    return f"{parsed.strftime('%b')} {parsed.day}, {parsed.year}"


def _escape_text(value: str) -> str:
    return html.escape(value, quote=True)


def _inline_markup(text: str) -> str:
    escaped = _escape_text(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', escaped)
    return escaped


def _markdown_to_html(markdown: str) -> str:
    lines = [line.rstrip() for line in markdown.strip().splitlines()]
    blocks: List[str] = []
    paragraph: List[str] = []
    list_items: List[str] = []

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            text = " ".join(item.strip() for item in paragraph if item.strip())
            if text:
                blocks.append(f"<p>{_inline_markup(text)}</p>")
            paragraph = []

    def flush_list() -> None:
        nonlocal list_items
        if list_items:
            items = "".join(f"<li>{_inline_markup(item)}</li>" for item in list_items)
            blocks.append(f"<ul>{items}</ul>")
            list_items = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            flush_paragraph()
            flush_list()
            continue
        if line.startswith("### "):
            flush_paragraph()
            flush_list()
            blocks.append(f"<h4>{_inline_markup(line[4:])}</h4>")
            continue
        if line.startswith("## "):
            flush_paragraph()
            flush_list()
            blocks.append(f"<h3>{_inline_markup(line[3:])}</h3>")
            continue
        if line.startswith("# "):
            flush_paragraph()
            flush_list()
            blocks.append(f"<h2>{_inline_markup(line[2:])}</h2>")
            continue
        if line.startswith("- "):
            flush_paragraph()
            list_items.append(line[2:])
            continue
        if line.startswith("> "):
            flush_paragraph()
            flush_list()
            blocks.append(f"<blockquote><p>{_inline_markup(line[2:])}</p></blockquote>")
            continue
        paragraph.append(line)
    flush_paragraph()
    flush_list()
    return "\n      ".join(blocks)


def _article_html(
    *,
    title: str,
    description: str,
    slug: str,
    published_date: str,
    tags: List[str],
    body_markdown: str,
    source_label: str,
    source_run_id: str | None,
) -> str:
    canonical = f"https://confinia.xyz/articles/{slug}.html"
    tag_meta = "\n".join(
        f'  <meta property="article:tag" content="{_escape_text(tag)}" />' for tag in tags
    )
    tag_links = ", ".join(
        f'<a href="../index.html?tag={_escape_text(tag)}">#{_escape_text(tag)}</a>' for tag in tags
    )
    source_line = source_label + (f" · source run `{source_run_id}`" if source_run_id else "")
    body_html = _markdown_to_html(body_markdown)
    structured_data = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "BlogPosting",
            "headline": title,
            "description": description,
            "datePublished": published_date,
            "dateModified": published_date,
            "inLanguage": "en",
            "author": {"@type": "Person", "name": "Confinia"},
            "publisher": {"@type": "Person", "name": "Confinia"},
            "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
            "keywords": tags[:8],
        },
        indent=6,
        ensure_ascii=False,
    )
    return f"""<!DOCTYPE html>
<html lang="en">

<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_escape_text(title)} | Confinia</title>
  <meta name="description" content="{_escape_text(description)}" />
  <meta name="author" content="Confinia" />
  <meta name="robots" content="index,follow,max-image-preview:large,max-snippet:-1,max-video-preview:-1" />
  <link rel="canonical" href="{canonical}" />

  <meta property="og:title" content="{_escape_text(title)} | Confinia" />
  <meta property="og:description" content="{_escape_text(description)}" />
  <meta property="og:type" content="article" />
  <meta property="og:site_name" content="Confinia" />
  <meta property="og:url" content="{canonical}" />
  <meta property="article:published_time" content="{_escape_text(published_date)}" />
{tag_meta}

  <meta name="twitter:card" content="summary" />
  <meta name="twitter:title" content="{_escape_text(title)} | Confinia" />
  <meta name="twitter:description" content="{_escape_text(description)}" />
  <meta name="twitter:url" content="{canonical}" />

  <script type="application/ld+json">
{structured_data}
  </script>

  <link rel="stylesheet" href="../style.css" />
  <link rel="stylesheet" href="../blog.css" />
</head>

<body id="top" class="text-justify">
  <!-- CONFINIA_GENERATED slug={_escape_text(slug)} -->
  <header>
    <h1><a href="../index.html">Confinia</a></h1>
    <p class="author">At the frontier.</p>
  </header>

  <main>
    <article class="indent-pars">
      <header>
        <h2>{_escape_text(title)}</h2>
        <p>
          <time datetime="{_escape_text(published_date)}">{_escape_text(_format_display_date(published_date))}</time>
          <span> · {tag_links}</span>
        </p>
        <p>{_escape_text(source_line)}</p>
      </header>

      {body_html}

      <p><a href="#top">Top</a></p>
    </article>
  </main>

  <footer class="footnotes">
    <p>© Confinia. All rights reserved.</p>
  </footer>
</body>

</html>
"""


def _parse_article_metadata(path: Path) -> Dict[str, Any] | None:
    text = path.read_text(encoding="utf-8")
    title_match = _TITLE_RE.search(text)
    date_match = _PUBLISHED_RE.search(text)
    tags = _TAG_RE.findall(text)
    if not title_match or not date_match:
        return None
    return {
        "title": html.unescape(title_match.group(1).strip()),
        "slug": path.stem,
        "date": date_match.group(1)[:10],
        "tags": [html.unescape(item.strip()) for item in tags if item.strip()],
        "generated": bool(_GENERATED_MARKER_RE.search(text)),
    }


def _scan_articles(articles_dir: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for path in sorted(articles_dir.glob("*.html")):
        if path.name == "_template.html":
            continue
        metadata = _parse_article_metadata(path)
        if metadata is None:
            continue
        rows.append(metadata)
    rows.sort(key=lambda item: (item["date"], item["slug"]), reverse=True)
    return rows


def _articles_js(rows: Iterable[Dict[str, Any]]) -> str:
    entries = []
    for row in rows:
        tags = ", ".join(json.dumps(str(tag)) for tag in row.get("tags", []))
        entries.append(
            "  {\n"
            f"    title: {json.dumps(str(row['title']))},\n"
            f"    slug: {json.dumps(str(row['slug']))},\n"
            f"    date: {json.dumps(str(row['date']))},\n"
            f"    tags: [{tags}]\n"
            "  }"
        )
    return "window.BLOG_ARTICLES = [\n" + ",\n".join(entries) + "\n];\n"


def _article_fallback_html(rows: Iterable[Dict[str, Any]]) -> str:
    lines: List[str] = []
    for row in rows:
        tags = ", ".join(
            f'<a href="index.html?tag={_escape_text(tag)}">#{_escape_text(tag)}</a>' for tag in row.get("tags", [])
        )
        lines.append(
            "        <p>\n"
            f'          <a href="articles/{_escape_text(row["slug"])}.html">{_escape_text(row["title"])}</a>\n'
            f'          — <time datetime="{_escape_text(row["date"])}">{_escape_text(_format_display_date(row["date"]))}</time>\n'
            f"          · {tags}\n"
            "        </p>"
        )
    return "\n".join(lines) or "        <p>No articles yet.</p>"


def _managed_index_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Confinia Research</title>
  <meta name="description" content="Confinia generated research publications." />
</head>
<body>
  <!-- CONFINIA_GENERATED website export index -->
  <main>
    <h1>Confinia Research</h1>
    <p>Generated external publications.</p>
    <div id="article-tags">
      <p>No articles yet.</p>
    </div>
  </main>
</body>
</html>
"""


def _update_index(index_path: Path, rows: Iterable[Dict[str, Any]]) -> None:
    if not index_path.exists():
        write_text(index_path, _managed_index_html())
    original = index_path.read_text(encoding="utf-8")
    if not _ARTICLE_TAGS_BLOCK_RE.search(original):
        if _GENERATED_MARKER_RE.search(original):
            write_text(index_path, _managed_index_html())
            original = index_path.read_text(encoding="utf-8")
        else:
            raise RuntimeError(f"unable to locate article-tags block in {index_path}")
    fallback_html = _article_fallback_html(rows)
    updated, count = _ARTICLE_TAGS_BLOCK_RE.subn(
        lambda match: match.group(1) + "\n" + fallback_html + "\n      " + match.group(3),
        original,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"unable to locate article-tags block in {index_path}")
    write_text(index_path, updated)


def _sitemap_xml(base_url: str, rows: Iterable[Dict[str, Any]]) -> str:
    urls = [
        "  <url>\n"
        f"    <loc>{base_url.rstrip('/')}/</loc>\n"
        f"    <lastmod>{max((row['date'] for row in rows), default=datetime.now(timezone.utc).strftime('%Y-%m-%d'))}</lastmod>\n"
        "    <changefreq>weekly</changefreq>\n"
        "    <priority>1.0</priority>\n"
        "  </url>"
    ]
    for row in rows:
        urls.append(
            "  <url>\n"
            f"    <loc>{base_url.rstrip('/')}/articles/{_escape_text(row['slug'])}.html</loc>\n"
            f"    <lastmod>{_escape_text(row['date'])}</lastmod>\n"
            "    <changefreq>monthly</changefreq>\n"
            "    <priority>0.8</priority>\n"
            "  </url>"
        )
    return "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">\n" + "\n".join(urls) + "\n</urlset>\n"


def export_publications_to_website(*, storage, website_cfg: Dict[str, Any]) -> Dict[str, Any]:
    if not bool(website_cfg.get("enabled", False)):
        return {"enabled": False}
    root = Path(str(website_cfg.get("root", "")).strip()).resolve()
    if not str(root):
        raise RuntimeError("website_export.root is required when website export is enabled")
    base_url = str(website_cfg.get("base_url", "https://confinia.xyz")).strip().rstrip("/")
    max_articles = max(1, int(website_cfg.get("max_articles", 32)))
    articles_dir = ensure_dir(root / "articles")
    content_dir = ensure_dir(root / "content")
    generated_payload_dir = ensure_dir(content_dir / "publications")

    process_rows = [
        row for row in storage.load_recent_process_publications(limit=max_articles * 2)
        if str(row.get("publication_target", "internal")).strip() == "external"
    ]
    frontier_rows = [
        row for row in storage.load_recent_frontier_publications(limit=max_articles * 2)
        if str(row.get("publication_target", "internal")).strip() == "external"
    ]
    publications = list({row["publication_key"]: row for row in [*process_rows, *frontier_rows]}.values())
    publications.sort(key=lambda item: (str(item.get("created_at_utc") or ""), item["publication_key"]), reverse=True)
    publications = publications[:max_articles]

    expected_generated_files: set[str] = set()
    payload_paths: List[str] = []
    article_paths: List[str] = []
    for row in publications:
        slug = f"confinia-{slugify(str(row.get('publication_key') or row.get('title') or 'publication'), max_len=56)}"
        expected_generated_files.add(f"{slug}.html")
        article_path = articles_dir / f"{slug}.html"
        payload_path = generated_payload_dir / f"{slug}.json"
        title = str(row.get("title") or "Confinia Publication").strip()
        summary = str(row.get("summary") or title).strip()
        body_markdown = str(row.get("body_markdown") or summary).strip()
        tags = list(dict.fromkeys([str(item) for item in row.get("tags", []) if str(item).strip()])) or ["research"]
        created_at = str(row.get("created_at_utc") or "")[:10] or datetime.utcnow().strftime("%Y-%m-%d")
        write_text(
            article_path,
            _article_html(
                title=title,
                description=summary,
                slug=slug,
                published_date=created_at,
                tags=tags,
                body_markdown=body_markdown,
                source_label=f"{row.get('publication_lane', 'research')} publication",
                source_run_id=str(row.get("source_run_id") or row.get("run_id") or "").strip() or None,
            ),
        )
        write_json(payload_path, row)
        article_paths.append(str(article_path))
        payload_paths.append(str(payload_path))

    for path in articles_dir.glob("confinia-*.html"):
        if path.name not in expected_generated_files:
            path.unlink()
    for path in generated_payload_dir.glob("confinia-*.json"):
        if f"{path.stem}.html" not in expected_generated_files:
            path.unlink()

    article_rows = _scan_articles(articles_dir)
    articles_js_path = content_dir / "articles.js"
    write_text(articles_js_path, _articles_js(article_rows))

    index_path = root / "index.html"
    try:
        _update_index(index_path, article_rows)
    except RuntimeError as exc:
        return {
            "enabled": False,
            "configured": True,
            "status": "skipped",
            "reason": str(exc),
            "root": str(root),
            "article_count": len(article_rows),
            "generated_publication_count": len(publications),
            "articles_js_path": str(articles_js_path),
        }

    sitemap_path = root / "sitemap.xml"
    write_text(sitemap_path, _sitemap_xml(base_url, article_rows))

    manifest = {
        "enabled": True,
        "root": str(root),
        "article_count": len(article_rows),
        "generated_publication_count": len(publications),
        "articles_js_path": str(articles_js_path),
        "index_path": str(index_path),
        "sitemap_path": str(sitemap_path),
        "generated_article_paths": article_paths,
        "generated_payload_paths": payload_paths,
        "hashes": {
            "articles_js_path": hash_file(articles_js_path),
            "index_path": hash_file(index_path),
            "sitemap_path": hash_file(sitemap_path),
        },
    }
    manifest_path = content_dir / "website_export_manifest.json"
    write_json(manifest_path, manifest)
    manifest["manifest_path"] = str(manifest_path)
    manifest["hashes"]["manifest_path"] = hash_file(manifest_path)
    write_json(manifest_path, manifest)
    return manifest
