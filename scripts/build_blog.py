#!/usr/bin/env python3
"""
Minimal zero-dependency static blog generator for nelson-cheung.github.io.

Reads Markdown posts from `blog/posts/*.md` and outputs:
  - `blog/index.html` (listing page with interactive tag filtering)
  - `blog/<slug>/index.html` (article page with TOC, syntax highlighting & prev/next nav)

Usage:
  python3 scripts/build_blog.py
"""

from __future__ import annotations

import html
import math
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
BLOG_DIR = ROOT / "blog"
POSTS_DIR = BLOG_DIR / "posts"
GENERATED_MARKER = "<!-- generated-by: scripts/build_blog.py -->"

SITE_AUTHOR = "Nelson Cheung"
SITE_TAGLINE = "Freedom and Romance Last Forever · 唯自由与浪漫不可辜负"
FA_CDN = (
    "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css"
)
FA_INTEGRITY = (
    "sha512-iecdLmaskl7CVkqkXNQ/ZH/XLlvWZOJyj7Yy7tcenmpD1ypASozpmT/E0iPtmFIB46ZmdtAc9eNBvH0H/ZpiBw=="
)
HLJS_CDN = "https://cdn.jsdelivr.net/gh/highlightjs/cdn-release@11.10.0/build/highlight.min.js"


@dataclass
class Heading:
    level: int
    text: str
    anchor: str


@dataclass
class Post:
    slug: str
    title: str
    date: str
    tags: List[str]
    summary: str
    body_html: str
    toc: List[Heading]
    reading_minutes: int
    has_code: bool
    source_name: str
    draft: bool = False


# ---------------------------------------------------------------------------
# Frontmatter & Slug Helpers
# ---------------------------------------------------------------------------

def parse_frontmatter(raw: str) -> Tuple[dict, str]:
    """Parse simple YAML-like frontmatter delimited by --- lines."""
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw

    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return {}, raw

    meta: dict = {}
    fm_lines = lines[1:end_idx]
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, val = line.split(":", 1)
        key = key.strip().lower()
        val = val.strip()

        # YAML list under key:
        if val == "":
            items = []
            j = i + 1
            while j < len(fm_lines) and re.match(r"^\s*-\s+", fm_lines[j]):
                item = re.sub(r"^\s*-\s+", "", fm_lines[j]).strip()
                items.append(strip_quotes(item))
                j += 1
            if items:
                meta[key] = items
                i = j
                continue

        # Inline list: [a, b, c]
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            meta[key] = [
                strip_quotes(part.strip())
                for part in inner.split(",")
                if part.strip()
            ]
        else:
            meta[key] = strip_quotes(val)
        i += 1

    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, body


def strip_quotes(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def slugify(text: str) -> str:
    """Produce a clean anchor/URL slug supporting both ASCII and CJK text."""
    text = text.strip().lower()
    text = re.sub(r"[^\w\u4e00-\u9fff\- ]+", "", text)
    text = re.sub(r"[\s_]+", "-", text).strip("-")
    return text or "section"


def derive_slug_and_date(filename: str, meta: dict) -> Tuple[str, str]:
    stem = Path(filename).stem
    m = re.match(r"^(\d{4}-\d{2}-\d{2})-(.+)$", stem)
    date_from_name = m.group(1) if m else ""
    slug_from_name = m.group(2) if m else stem

    date_val = str(meta.get("date") or date_from_name or "1970-01-01")
    slug_val = slugify(str(meta.get("slug") or slug_from_name))
    return slug_val, date_val


def normalize_tags(raw_tags) -> List[str]:
    if not raw_tags:
        return []
    if isinstance(raw_tags, list):
        return [str(t).strip() for t in raw_tags if str(t).strip()]
    return [t.strip() for t in str(raw_tags).split(",") if t.strip()]


def estimate_reading_minutes(md_text: str) -> int:
    # Remove code blocks for fairer prose estimation, then add lighter weight for code
    code_blocks = re.findall(r"```[\s\S]*?```", md_text)
    prose = re.sub(r"```[\s\S]*?```", " ", md_text)
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", prose))
    ascii_words = len(re.findall(r"[A-Za-z0-9_]+", prose))
    code_words = sum(len(re.findall(r"\S+", b)) for b in code_blocks)
    minutes = (cjk_chars / 320.0) + (ascii_words / 220.0) + (code_words / 180.0)
    return max(1, math.ceil(minutes))


def extract_fallback_summary(md_text: str, max_len: int = 140) -> str:
    cleaned = re.sub(r"```[\s\S]*?```", "", md_text)
    for block in re.split(r"\n\s*\n", cleaned):
        b = block.strip()
        if not b or b.startswith(("#", ">", "-", "*", "|", "![")):
            continue
        plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", b)
        plain = re.sub(r"[`*_~]", "", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        if plain:
            return plain if len(plain) <= max_len else plain[: max_len - 1].rstrip() + "…"
    return ""


# ---------------------------------------------------------------------------
# Lightweight Zero-Dependency Markdown Renderer
# ---------------------------------------------------------------------------

class MarkdownRenderer:
    def __init__(self) -> None:
        self.toc: List[Heading] = []
        self.used_anchors: Counter = Counter()
        self.has_code: bool = False

    def unique_anchor(self, title: str) -> str:
        base = slugify(title)
        count = self.used_anchors[base]
        self.used_anchors[base] += 1
        return base if count == 0 else f"{base}-{count}"

    def render_inline(self, text: str) -> str:
        # 1. Extract inline code spans first so inner chars are untouched
        code_placeholders: List[str] = []

        def replace_code(m: re.Match) -> str:
            idx = len(code_placeholders)
            code_placeholders.append(f"<code>{html.escape(m.group(1))}</code>")
            return f"\x00CODE{idx}\x00"

        text = re.sub(r"`([^`]+)`", replace_code, text)
        text = html.escape(text, quote=False)

        # 2. Inline images ![alt](url)
        text = re.sub(
            r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;([^&]+)&quot;|\s+\"([^\"]+)\")?\)",
            lambda m: f'<img src="{html.escape(m.group(2), quote=True)}" alt="{html.escape(m.group(1), quote=True)}" loading="lazy">',
            text,
        )

        # 3. Links [label](url)
        def replace_link(m: re.Match) -> str:
            label = m.group(1)
            href = html.escape(m.group(2), quote=True)
            is_ext = href.startswith(("http://", "https://"))
            extra = ' target="_blank" rel="noopener"' if is_ext else ""
            return f'<a href="{href}"{extra}>{label}</a>'

        text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", replace_link, text)

        # 4. Bold + Italic, Bold, Italic, Strikethrough
        text = re.sub(r"\*\*\*([^\*]+)\*\*\*", r"<strong><em>\1</em></strong>", text)
        text = re.sub(r"\*\*([^\*]+)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"(?<!\*)\*([^\*\n]+)\*(?!\*)", r"<em>\1</em>", text)
        text = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", text)

        # 5. Restore inline code placeholders
        for idx, code_html in enumerate(code_placeholders):
            text = text.replace(f"\x00CODE{idx}\x00", code_html)

        return text

    def render(self, md: str) -> str:
        lines = md.splitlines()
        out: List[str] = []
        i = 0
        n = len(lines)

        while i < n:
            line = lines[i]
            stripped = line.strip()

            # Blank line
            if not stripped:
                i += 1
                continue

            # Fenced code block (``` or ~~~)
            fence_match = re.match(r"^(`{3,}|~{3,})\s*([A-Za-z0-9_+\-\.#]*)\s*$", stripped)
            if fence_match:
                fence_char = fence_match.group(1)[0]
                fence_len = len(fence_match.group(1))
                lang = fence_match.group(2).strip().lower()
                code_lines: List[str] = []
                i += 1
                while i < n:
                    if re.match(rf"^\s*{re.escape(fence_char)}{{{fence_len},}}\s*$", lines[i]):
                        i += 1
                        break
                    code_lines.append(lines[i])
                    i += 1
                self.has_code = True
                escaped_code = html.escape("\n".join(code_lines))
                lang_label = html.escape(lang or "text")
                lang_class = f' class="language-{html.escape(lang, quote=True)}"' if lang else ""
                out.append(
                    '<div class="code-block">'
                    '<div class="code-block-header">'
                    f'<span class="code-lang">{lang_label}</span>'
                    '<button class="copy-code-btn" type="button">Copy</button>'
                    "</div>"
                    f"<pre><code{lang_class}>{escaped_code}</code></pre>"
                    "</div>"
                )
                continue

            # Horizontal rule
            if re.match(r"^(\*{3,}|-{3,}|_{3,})$", stripped):
                out.append("<hr>")
                i += 1
                continue

            # Headings (# through ######)
            h_match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
            if h_match:
                level = len(h_match.group(1))
                raw_text = h_match.group(2).strip()
                plain_text = re.sub(r"[`*_~]", "", re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw_text))
                anchor = self.unique_anchor(plain_text)
                if level in (2, 3):
                    self.toc.append(Heading(level=level, text=plain_text, anchor=anchor))
                rendered = self.render_inline(raw_text)
                out.append(
                    f'<h{level} id="{anchor}">{rendered}'
                    f'<a class="heading-anchor" href="#{anchor}" aria-label="Link to {html.escape(plain_text, quote=True)}">#</a>'
                    f"</h{level}>"
                )
                i += 1
                continue

            # Blockquote
            if stripped.startswith(">"):
                quote_lines: List[str] = []
                while i < n and lines[i].strip().startswith(">"):
                    quote_lines.append(re.sub(r"^\s*>\s?", "", lines[i]))
                    i += 1
                inner_paragraphs = [
                    f"<p>{self.render_inline(' '.join(p.splitlines()))}</p>"
                    for p in re.split(r"\n\s*\n", "\n".join(quote_lines))
                    if p.strip()
                ]
                out.append(f"<blockquote>{''.join(inner_paragraphs)}</blockquote>")
                continue

            # Markdown Table
            if (
                "|" in stripped
                and i + 1 < n
                and re.match(r"^\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?$", lines[i + 1].strip())
            ):
                header_cells = split_table_row(stripped)
                align_cells = split_table_row(lines[i + 1].strip())
                aligns = [parse_align(c) for c in align_cells]
                i += 2
                body_rows = []
                while i < n and "|" in lines[i].strip() and lines[i].strip():
                    body_rows.append(split_table_row(lines[i].strip()))
                    i += 1

                thead_cells = "".join(
                    f"<th{align_attr(aligns, idx)}>{self.render_inline(cell)}</th>"
                    for idx, cell in enumerate(header_cells)
                )
                tbody_rows_html = []
                for row in body_rows:
                    row_cells = "".join(
                        f"<td{align_attr(aligns, idx)}>{self.render_inline(cell)}</td>"
                        for idx, cell in enumerate(row)
                    )
                    tbody_rows_html.append(f"<tr>{row_cells}</tr>")

                out.append(
                    '<div class="table-wrap"><table>'
                    f"<thead><tr>{thead_cells}</tr></thead>"
                    f"<tbody>{''.join(tbody_rows_html)}</tbody>"
                    "</table></div>"
                )
                continue

            # Unordered or Ordered List
            if re.match(r"^\s*([-*+]|\d+\.)\s+", line):
                list_html, i = self.parse_list(lines, i)
                out.append(list_html)
                continue

            # Standalone image as figure
            img_match = re.match(r'^!\[([^\]]*)\]\(([^)\s]+)\)$', stripped)
            if img_match:
                alt = img_match.group(1).strip()
                src = html.escape(img_match.group(2).strip(), quote=True)
                caption = f"<figcaption>{html.escape(alt)}</figcaption>" if alt else ""
                out.append(
                    f'<figure><img src="{src}" alt="{html.escape(alt, quote=True)}" loading="lazy">{caption}</figure>'
                )
                i += 1
                continue

            # Paragraph
            para_lines: List[str] = []
            while i < n:
                cur = lines[i]
                cur_s = cur.strip()
                if not cur_s:
                    break
                if (
                    re.match(r"^(`{3,}|~{3,})", cur_s)
                    or re.match(r"^#{1,6}\s+", cur_s)
                    or cur_s.startswith(">")
                    or re.match(r"^(\*{3,}|-{3,}|_{3,})$", cur_s)
                    or re.match(r"^\s*([-*+]|\d+\.)\s+", cur)
                ):
                    break
                para_lines.append(cur_s)
                i += 1
            out.append(f"<p>{self.render_inline(' '.join(para_lines))}</p>")

        return "\n".join(out)

    def parse_list(self, lines: List[str], start: int) -> Tuple[str, int]:
        n = len(lines)
        base_indent = len(lines[start]) - len(lines[start].lstrip(" "))
        is_ordered = bool(re.match(r"^\s*\d+\.\s+", lines[start]))
        tag = "ol" if is_ordered else "ul"
        items: List[str] = []
        i = start

        while i < n:
            line = lines[i]
            if not line.strip():
                # Peek ahead: if next non-empty line continues same list level, keep going
                j = i + 1
                while j < n and not lines[j].strip():
                    j += 1
                if j < n and re.match(r"^\s*([-*+]|\d+\.)\s+", lines[j]):
                    next_indent = len(lines[j]) - len(lines[j].lstrip(" "))
                    if next_indent >= base_indent:
                        i = j
                        continue
                break

            m = re.match(r"^(\s*)([-*+]|\d+\.)\s+(.*)$", line)
            if not m:
                break

            indent = len(m.group(1))
            marker_ordered = m.group(2).endswith(".")
            if indent < base_indent:
                break
            if indent == base_indent and marker_ordered != is_ordered:
                break

            if indent > base_indent:
                nested_html, i = self.parse_list(lines, i)
                if items:
                    items[-1] = items[-1][:-5] + nested_html + "</li>"
                continue

            content = self.render_inline(m.group(3).strip())
            items.append(f"<li>{content}</li>")
            i += 1

        return f"<{tag}>{''.join(items)}</{tag}>", i


def split_table_row(row: str) -> List[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [cell.strip() for cell in row.split("|")]


def parse_align(cell: str) -> str:
    c = cell.strip()
    if c.startswith(":") and c.endswith(":"):
        return "center"
    if c.endswith(":"):
        return "right"
    if c.startswith(":"):
        return "left"
    return ""


def align_attr(aligns: List[str], idx: int) -> str:
    if idx < len(aligns) and aligns[idx]:
        return f' style="text-align: {aligns[idx]};"'
    return ""


# ---------------------------------------------------------------------------
# HTML Templates
# ---------------------------------------------------------------------------

def render_shell_head(title: str, description: str, rel_root: str) -> str:
    return f"""<!DOCTYPE html>
{GENERATED_MARKER}
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(title)} · {SITE_AUTHOR}</title>
  <meta name="description" content="{html.escape(description, quote=True)}">
  <link rel="stylesheet" href="{rel_root}css/space-page.css">
  <link rel="stylesheet" href="{rel_root}css/blog.css">
  <link rel="stylesheet" href="{FA_CDN}" integrity="{FA_INTEGRITY}" crossorigin="anonymous" referrerpolicy="no-referrer">
</head>"""


def render_shell_header(rel_root: str) -> str:
    return f"""  <div class="background-image" style="background-image: url('{rel_root}media/space.jpg');"></div>
  <canvas id="space-canvas" class="space-canvas" data-mode="subtle" aria-hidden="true"></canvas>
  <div class="space-vignette" aria-hidden="true"></div>
  <div class="page-shell">"""


def render_shell_footer(rel_root: str) -> str:
    return f"""  </div>
  <script type="module" src="{rel_root}js/space-background.js"></script>"""


def render_blog_index(posts: List[Post]) -> str:
    tag_counter: Counter = Counter()
    for p in posts:
        for t in p.tags:
            tag_counter[t] += 1

    sorted_tags = sorted(tag_counter.items(), key=lambda kv: (-kv[1], kv[0].lower()))

    filter_buttons = [
        f'<button class="tag-filter-btn is-active" type="button" data-tag="all">'
        f'All <span class="tag-count">{len(posts)}</span></button>'
    ]
    for tag, count in sorted_tags:
        esc_tag = html.escape(tag, quote=True)
        filter_buttons.append(
            f'<button class="tag-filter-btn" type="button" data-tag="{esc_tag}">'
            f'{html.escape(tag)} <span class="tag-count">{count}</span></button>'
        )

    cards_html: List[str] = []
    for p in posts:
        tags_attr = html.escape("|".join(p.tags), quote=True)
        chips = "".join(
            f'<button class="tag-chip" type="button" data-filter-tag="{html.escape(t, quote=True)}">#{html.escape(t)}</button>'
            for t in p.tags
        )
        summary_block = (
            f'<p class="post-card-summary">{html.escape(p.summary)}</p>'
            if p.summary
            else ""
        )
        tags_block = f'<div class="post-tags">{chips}</div>' if chips else ""
        cards_html.append(
            f'<article class="post-card" data-tags="{tags_attr}">'
            f'<div class="post-meta">'
            f'<time datetime="{html.escape(p.date, quote=True)}">{html.escape(p.date)}</time>'
            f'<span class="meta-sep">·</span>'
            f'<span>{p.reading_minutes} min read</span>'
            f"</div>"
            f'<h2 class="post-card-title"><a href="./{html.escape(p.slug, quote=True)}/">{html.escape(p.title)}</a></h2>'
            f"{summary_block}"
            f"{tags_block}"
            f"</article>"
        )

    post_list_content = (
        "\n".join(cards_html)
        if cards_html
        else '<div class="empty-state">还没有文章，在 <code>blog/posts/</code> 下新建一个 Markdown 文件即可开始写作。</div>'
    )

    filter_script = """
  <script>
    (function () {
      const buttons = Array.from(document.querySelectorAll('.tag-filter-btn'));
      const cards = Array.from(document.querySelectorAll('.post-card'));
      const chips = Array.from(document.querySelectorAll('.tag-chip[data-filter-tag]'));
      const emptyEl = document.getElementById('filter-empty');

      function applyTag(tag, updateUrl) {
        let visible = 0;
        buttons.forEach((btn) => {
          btn.classList.toggle('is-active', btn.dataset.tag === tag);
        });
        cards.forEach((card) => {
          const tags = (card.dataset.tags || '').split('|').filter(Boolean);
          const match = tag === 'all' || tags.includes(tag);
          card.classList.toggle('is-hidden', !match);
          if (match) visible += 1;
        });
        if (emptyEl) {
          emptyEl.hidden = visible > 0 || cards.length === 0;
        }
        if (updateUrl) {
          const url = new URL(window.location.href);
          if (tag === 'all') {
            url.searchParams.delete('tag');
          } else {
            url.searchParams.set('tag', tag);
          }
          window.history.replaceState({}, '', url);
        }
      }

      buttons.forEach((btn) => {
        btn.addEventListener('click', () => applyTag(btn.dataset.tag, true));
      });

      chips.forEach((chip) => {
        chip.addEventListener('click', () => applyTag(chip.dataset.filterTag, true));
      });

      const initialTag = new URLSearchParams(window.location.search).get('tag');
      if (initialTag && buttons.some((b) => b.dataset.tag === initialTag)) {
        applyTag(initialTag, false);
      }
    })();
  </script>"""

    return (
        render_shell_head("Blog", f"{SITE_AUTHOR} 的深空日志与随笔", "../")
        + "\n<body>\n"
        + render_shell_header("../")
        + f"""
    <main class="blog-main">
      <a class="back-link" href="../">← Home</a>
      <section class="blog-hero">
        <h1><span class="gradient-text">Deep Space Log</span></h1>
        <p class="blog-subtitle">记录思考、技术探索与生活片段 · 共 {len(posts)} 篇</p>
      </section>
      <div class="tag-filter-bar" role="region" aria-label="按标签筛选文章">
        {''.join(filter_buttons)}
      </div>
      <section class="post-list" aria-label="文章列表">
        {post_list_content}
      </section>
      <div id="filter-empty" class="empty-state" hidden>该标签下暂无文章。</div>
    </main>
"""
        + render_shell_footer("../")
        + filter_script
        + "\n</body>\n</html>\n"
    )


def render_post_page(post: Post, prev_post: Post | None, next_post: Post | None) -> str:
    has_toc = len(post.toc) >= 2

    toc_items = "\n".join(
        f'<li class="toc-item toc-level-{h.level}">'
        f'<a href="#{h.anchor}">{html.escape(h.text)}</a></li>'
        for h in post.toc
    )

    toc_ticks = "\n".join(
        f'<a class="toc-tick toc-level-{h.level}" href="#{h.anchor}" '
        f'aria-label="{html.escape(h.text, quote=True)}" title="{html.escape(h.text, quote=True)}"></a>'
        for h in post.toc
    )

    toc_mobile_html = (
        f'<details class="toc-mobile">'
        f"<summary>目录 · Contents</summary>"
        f'<ul class="toc-list">{toc_items}</ul>'
        f"</details>"
        if has_toc
        else ""
    )

    toc_rail_html = (
        f'<aside class="toc-rail" aria-label="文章目录">'
        f'<div class="toc-ticks" aria-hidden="true">{toc_ticks}</div>'
        f'<nav class="toc-drawer">'
        f'<ul class="toc-list">{toc_items}</ul>'
        f"</nav>"
        f"</aside>"
        if has_toc
        else ""
    )

    tags_html = "".join(
        f'<a class="tag-chip" href="../?tag={html.escape(t, quote=True)}">#{html.escape(t)}</a>'
        for t in post.tags
    )
    tags_block = f'<div class="post-tags">{tags_html}</div>' if tags_html else ""

    nav_links: List[str] = []
    if prev_post:
        nav_links.append(
            f'<a class="post-nav-link prev" href="../{html.escape(prev_post.slug, quote=True)}/">'
            f'<span class="post-nav-label">← 上一篇</span>'
            f'<span class="post-nav-title">{html.escape(prev_post.title)}</span>'
            f"</a>"
        )
    if next_post:
        nav_links.append(
            f'<a class="post-nav-link next" href="../{html.escape(next_post.slug, quote=True)}/">'
            f'<span class="post-nav-label">下一篇 →</span>'
            f'<span class="post-nav-title">{html.escape(next_post.title)}</span>'
            f"</a>"
        )
    post_nav_html = f'<nav class="post-nav" aria-label="文章导航">{"".join(nav_links)}</nav>' if nav_links else ""

    hljs_tag = (
        f'\n  <script src="{HLJS_CDN}" defer onload="if(window.hljs)hljs.highlightAll()"></script>'
        if post.has_code
        else ""
    )

    post_script = """
  <script>
    (function () {
      // Copy code button handler
      document.querySelectorAll('.copy-code-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const codeEl = btn.closest('.code-block')?.querySelector('pre code');
          if (!codeEl) return;
          try {
            await navigator.clipboard.writeText(codeEl.textContent || '');
            const prev = btn.textContent;
            btn.textContent = 'Copied!';
            setTimeout(() => { btn.textContent = prev; }, 1600);
          } catch (_) {
            btn.textContent = 'Failed';
            setTimeout(() => { btn.textContent = 'Copy'; }, 1600);
          }
        });
      });

      // Scrollspy for abstract right-edge TOC rail
      const tocLinks = Array.from(document.querySelectorAll('.toc-rail .toc-item a'));
      const tocTicks = Array.from(document.querySelectorAll('.toc-rail .toc-tick'));
      if (!tocLinks.length) return;
      const headings = tocLinks
        .map((a) => document.getElementById(decodeURIComponent(a.getAttribute('href').slice(1))))
        .filter(Boolean);

      function setActive(id) {
        tocLinks.forEach((a) => {
          const match = decodeURIComponent(a.getAttribute('href').slice(1)) === id;
          a.classList.toggle('is-active', match);
        });
        tocTicks.forEach((t) => {
          const match = decodeURIComponent(t.getAttribute('href').slice(1)) === id;
          t.classList.toggle('is-active', match);
        });
      }

      if (headings.length) {
        function syncActiveHeading() {
          let current = headings[0].id;
          const threshold = 140;
          for (const h of headings) {
            if (h.getBoundingClientRect().top <= threshold) {
              current = h.id;
            } else {
              break;
            }
          }
          setActive(current);
        }
        syncActiveHeading();
        let ticking = false;
        window.addEventListener('scroll', () => {
          if (!ticking) {
            ticking = true;
            requestAnimationFrame(() => {
              syncActiveHeading();
              ticking = false;
            });
          }
        }, { passive: true });
      }
    })();
  </script>"""

    return (
        render_shell_head(post.title, post.summary or post.title, "../../")
        + "\n<body>\n"
        + render_shell_header("../../")
        + f"""
    <main class="page-layout">
      <article class="surface-card">
        <div class="page-top-nav">
          <a class="back-link" href="../">← Blog</a>
          <span class="meta-sep">/</span>
          <a class="back-link" href="../../">Home</a>
        </div>
        <header class="article-header">
          <div class="post-meta">
            <time datetime="{html.escape(post.date, quote=True)}">{html.escape(post.date)}</time>
            <span class="meta-sep">·</span>
            <span>{post.reading_minutes} min read</span>
          </div>
          <h1 class="article-title">{html.escape(post.title)}</h1>
          {tags_block}
        </header>
        {toc_mobile_html}
        <div class="prose">
          {post.body_html}
        </div>
        {post_nav_html}
      </article>
      {toc_rail_html}
    </main>
"""
        + render_shell_footer("../../")
        + hljs_tag
        + post_script
        + "\n</body>\n</html>\n"
    )


# ---------------------------------------------------------------------------
# Main Build Pipeline
# ---------------------------------------------------------------------------

def clean_stale_generated_dirs(valid_slugs: set[str]) -> None:
    if not BLOG_DIR.exists():
        return
    for entry in BLOG_DIR.iterdir():
        if not entry.is_dir() or entry.name == "posts":
            continue
        if entry.name in valid_slugs:
            continue
        index_file = entry / "index.html"
        if index_file.exists():
            try:
                head = index_file.read_text(encoding="utf-8")[:240]
                if GENERATED_MARKER in head:
                    shutil.rmtree(entry)
            except OSError:
                pass


def build() -> None:
    BLOG_DIR.mkdir(parents=True, exist_ok=True)
    POSTS_DIR.mkdir(parents=True, exist_ok=True)

    posts: List[Post] = []
    seen_slugs: set[str] = set()

    for md_file in sorted(POSTS_DIR.glob("*.md")):
        raw = md_file.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(raw)
        is_draft = str(meta.get("draft", "")).lower() in ("true", "1", "yes")
        if is_draft:
            continue

        slug, date = derive_slug_and_date(md_file.name, meta)
        if slug in seen_slugs:
            raise ValueError(f"Duplicate blog post slug detected: '{slug}' ({md_file.name})")
        seen_slugs.add(slug)

        title = str(meta.get("title") or slug.replace("-", " ").title())
        tags = normalize_tags(meta.get("tags"))
        summary = str(meta.get("summary") or extract_fallback_summary(body))

        renderer = MarkdownRenderer()
        body_html = renderer.render(body)

        posts.append(
            Post(
                slug=slug,
                title=title,
                date=date,
                tags=tags,
                summary=summary,
                body_html=body_html,
                toc=renderer.toc,
                reading_minutes=estimate_reading_minutes(body),
                has_code=renderer.has_code,
                source_name=md_file.name,
            )
        )

    # Sort newest first
    posts.sort(key=lambda p: (p.date, p.source_name), reverse=True)

    clean_stale_generated_dirs(seen_slugs)

    # Write blog index
    (BLOG_DIR / "index.html").write_text(render_blog_index(posts), encoding="utf-8")

    # Write each post page
    for idx, post in enumerate(posts):
        newer_post = posts[idx - 1] if idx > 0 else None
        older_post = posts[idx + 1] if idx + 1 < len(posts) else None
        post_dir = BLOG_DIR / post.slug
        post_dir.mkdir(parents=True, exist_ok=True)
        (post_dir / "index.html").write_text(
            render_post_page(post, prev_post=newer_post, next_post=older_post),
            encoding="utf-8",
        )

    print(f"Built {len(posts)} blog post(s) into {BLOG_DIR.relative_to(ROOT)}/")


if __name__ == "__main__":
    build()
