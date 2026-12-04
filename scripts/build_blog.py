#!/usr/bin/env python3
"""
Minimal zero-dependency static blog generator for nelson-cheung.github.io.

Features:
  - Scans `blog/posts/*.md` (standalone posts) and `blog/posts/<topic>/*.md` (1-level topics)
  - Automatic Chinese / English pairing (English filename appends `en` / `-en` / `_en` / `.en` to Chinese stem)
  - Optional `_topic.yaml` inside any topic folder to customize topic display title (`title`, `title_en`, `order`)
  - Outputs:
      - `blog/index.html` (minimalist Apple Liquid Glass listing with search, topic filter & 中/EN switcher)
      - `blog/<slug>/index.html` & `blog/<slug>-en/index.html`
      - `blog/<topic>/<slug>/index.html` & `blog/<topic>/<slug>-en/index.html`

Usage:
  python3 scripts/build_blog.py
"""

from __future__ import annotations

import html
import math
import re
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
BLOG_DIR = ROOT / "blog"
POSTS_DIR = BLOG_DIR / "posts"
GENERATED_MARKER = "<!-- generated-by: scripts/build_blog.py -->"

SITE_AUTHOR = "Nelson Cheung"
CSS_VERSION = "8"
FA_CDN = "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css"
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
class Topic:
    slug: str
    title_zh: str
    title_en: str
    order: int = 999
    count: int = 0


@dataclass
class Post:
    base_slug: str
    out_slug: str
    lang: str  # "zh" or "en"
    topic_slug: Optional[str]
    title: str
    date: str
    summary: str
    body_html: str
    search_text: str
    toc: List[Heading]
    reading_minutes: int
    has_code: bool
    source_name: str
    has_explicit_date: bool = True

    @property
    def rel_from_blog(self) -> str:
        if self.topic_slug:
            return f"./{self.topic_slug}/{self.out_slug}/"
        return f"./{self.out_slug}/"

    @property
    def output_dir(self) -> Path:
        if self.topic_slug:
            return BLOG_DIR / self.topic_slug / self.out_slug
        return BLOG_DIR / self.out_slug


@dataclass
class PostGroup:
    key: Tuple[str, str]  # (topic_slug or "", base_slug)
    topic_slug: Optional[str]
    base_slug: str
    zh: Optional[Post] = None
    en: Optional[Post] = None

    @property
    def primary(self) -> Post:
        return self.zh or self.en  # type: ignore[return-value]

    @property
    def date(self) -> str:
        return self.primary.date

    @property
    def sort_key(self) -> Tuple[str, str]:
        return (self.date, self.primary.source_name)

    def pick(self, preferred_lang: str) -> Post:
        if preferred_lang == "en" and self.en:
            return self.en
        if preferred_lang == "zh" and self.zh:
            return self.zh
        return self.primary


# ---------------------------------------------------------------------------
# Frontmatter, Topic Metadata & Slug Helpers
# ---------------------------------------------------------------------------

def strip_quotes(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def parse_simple_yaml(lines: List[str]) -> dict:
    meta: dict = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in line:
            i += 1
            continue
        key, val = line.split(":", 1)
        key = key.strip().lower()
        val = val.strip()

        if val == "":
            items = []
            j = i + 1
            while j < len(lines) and re.match(r"^\s*-\s+", lines[j]):
                item = re.sub(r"^\s*-\s+", "", lines[j]).strip()
                items.append(strip_quotes(item))
                j += 1
            if items:
                meta[key] = items
                i = j
                continue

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
    return meta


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

    meta = parse_simple_yaml(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, body


def slugify(text: str) -> str:
    """Produce a clean anchor/URL slug supporting both ASCII and CJK text."""
    text = text.strip().lower()
    text = re.sub(r"[^\w\u4e00-\u9fff\- ]+", "", text)
    text = re.sub(r"[\s_]+", "-", text).strip("-")
    return text or "section"


def humanize_topic_name(folder_name: str) -> str:
    if re.search(r"[\u4e00-\u9fff]", folder_name):
        return folder_name.strip()
    parts = re.split(r"[-_]+", folder_name.strip())
    formatted = []
    for p in parts:
        if not p:
            continue
        # Preserve intentional uppercase / mixed case (e.g., eBPF, OS, DPDK, AI)
        if any(c.isupper() for c in p):
            formatted.append(p)
        else:
            formatted.append(p.capitalize())
    return " ".join(formatted) or folder_name


def load_topic(topic_dir: Path) -> Topic:
    folder_name = topic_dir.name
    slug = slugify(folder_name)
    default_title = humanize_topic_name(folder_name)
    meta: dict = {}

    for cfg_name in ("_topic.yaml", "_topic.yml"):
        cfg_file = topic_dir / cfg_name
        if cfg_file.exists():
            meta = parse_simple_yaml(cfg_file.read_text(encoding="utf-8").splitlines())
            break

    title_zh = str(meta.get("title") or meta.get("title_zh") or default_title)
    title_en = str(meta.get("title_en") or title_zh)
    try:
        order = int(meta.get("order", 999))
    except (TypeError, ValueError):
        order = 999

    return Topic(slug=slug, title_zh=title_zh, title_en=title_en, order=order)


def detect_lang_and_base_stem(stem: str, sibling_stems: set[str], meta: dict) -> Tuple[str, str]:
    """
    Detect language using the convention: English filename appends `en` to the Chinese stem.
    Supports:
      - `<base>-en.md`, `<base>_en.md`, `<base>.en.md`
      - `<base>en.md` whenever `<base>.md` exists in the same folder
      - explicit `lang: en` in frontmatter
    """
    explicit_lang = str(meta.get("lang", "")).strip().lower()

    sep_match = re.match(r"^(.+?)[-_.]en$", stem, re.I)
    if sep_match:
        return "en", sep_match.group(1)

    if len(stem) > 2 and stem.lower().endswith("en") and stem[:-2] in sibling_stems:
        return "en", stem[:-2]

    if explicit_lang in ("en", "english"):
        return "en", stem

    return "zh", stem


def derive_slug_and_date(base_stem: str, meta: dict) -> Tuple[str, str, bool]:
    m = re.match(r"^(\d{4}-\d{2}-\d{2})-(.+)$", base_stem)
    date_from_name = m.group(1) if m else ""
    slug_from_name = m.group(2) if m else base_stem

    has_explicit_date = bool(meta.get("date") or date_from_name)
    date_val = str(meta.get("date") or date_from_name or "1970-01-01")
    slug_val = slugify(str(meta.get("slug") or slug_from_name))
    return slug_val, date_val, has_explicit_date


def estimate_reading_minutes(md_text: str) -> int:
    code_blocks = re.findall(r"```[\s\S]*?```", md_text)
    prose = re.sub(r"```[\s\S]*?```", " ", md_text)
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", prose))
    ascii_words = len(re.findall(r"[A-Za-z0-9_]+", prose))
    code_words = sum(len(re.findall(r"\S+", b)) for b in code_blocks)
    minutes = (cjk_chars / 320.0) + (ascii_words / 220.0) + (code_words / 180.0)
    return max(1, math.ceil(minutes))


def extract_leading_h1(body: str) -> Tuple[Optional[str], str]:
    """If a post starts with a top-level `# Title`, extract it as title and strip from body."""
    lines = body.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx < len(lines):
        m = re.match(r"^#\s+(.+?)\s*#*\s*$", lines[idx].strip())
        if m:
            rest = "\n".join(lines[idx + 1 :]).lstrip("\n")
            return m.group(1).strip(), rest
    return None, body


def extract_fallback_summary(md_text: str, max_len: int = 140) -> str:
    cleaned = re.sub(r"```[\s\S]*?```", "", md_text)
    for block in re.split(r"\n\s*\n", cleaned):
        b = block.strip()
        if not b or b.startswith(("#", ">", "-", "*", "|", "![")):
            continue
        plain = re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\([^)]+\)", r"\1", b)
        plain = re.sub(r"[`*_~]", "", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        if plain:
            return plain if len(plain) <= max_len else plain[: max_len - 1].rstrip() + "…"
    return ""


def build_search_text(title: str, date: str, summary: str, body: str, topic_terms: str = "") -> str:
    plain = re.sub(r"```[A-Za-z0-9_+\-\.#]*", " ", body)
    plain = re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\([^)]+\)", r"\1", plain)
    plain = re.sub(r"[`*_~#>|\[\]()]", " ", plain)
    combined = f"{title} {date} {topic_terms} {summary} {plain}"
    return re.sub(r"\s+", " ", combined).strip().lower()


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
        code_placeholders: List[str] = []

        def replace_code(m: re.Match) -> str:
            idx = len(code_placeholders)
            code_placeholders.append(f"<code>{html.escape(m.group(1))}</code>")
            return f"\x00CODE{idx}\x00"

        text = re.sub(r"`([^`]+)`", replace_code, text)
        text = html.escape(text, quote=False)

        text = re.sub(
            r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;([^&]+)&quot;|\s+\"([^\"]+)\")?\)",
            lambda m: f'<img src="{html.escape(m.group(2), quote=True)}" alt="{html.escape(m.group(1), quote=True)}" loading="lazy">',
            text,
        )

        def replace_link(m: re.Match) -> str:
            label = m.group(1)
            href = html.escape(m.group(2), quote=True)
            is_ext = href.startswith(("http://", "https://"))
            extra = ' target="_blank" rel="noopener"' if is_ext else ""
            return f'<a href="{href}"{extra}>{label}</a>'

        text = re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\(([^)\s]+)\)", replace_link, text)

        text = re.sub(r"\*\*\*([^\*]+)\*\*\*", r"<strong><em>\1</em></strong>", text)
        text = re.sub(r"\*\*([^\*]+)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"(?<!\*)\*([^\*\n]+)\*(?!\*)", r"<em>\1</em>", text)
        text = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", text)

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

            if not stripped:
                i += 1
                continue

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

            if re.match(r"^(\*{3,}|-{3,}|_{3,})$", stripped):
                out.append("<hr>")
                i += 1
                continue

            h_match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
            if h_match:
                level = len(h_match.group(1))
                raw_text = h_match.group(2).strip()
                plain_text = re.sub(
                    r"[`*_~]", "", re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\([^)]+\)", r"\1", raw_text)
                )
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

            if re.match(r"^\s*([-*+]|\d+\.)\s+", line):
                list_html, i = self.parse_list(lines, i)
                out.append(list_html)
                continue

            img_match = re.match(r"^!\[([^\]]*)\]\(([^)\s]+)\)$", stripped)
            if img_match:
                alt = img_match.group(1).strip()
                src = html.escape(img_match.group(2).strip(), quote=True)
                caption = f"<figcaption>{html.escape(alt)}</figcaption>" if alt else ""
                out.append(
                    f'<figure><img src="{src}" alt="{html.escape(alt, quote=True)}" loading="lazy">{caption}</figure>'
                )
                i += 1
                continue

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

def render_shell_head(title: str, description: str, rel_root: str, html_lang: str = "zh-CN") -> str:
    return f"""<!DOCTYPE html>
{GENERATED_MARKER}
<html lang="{html_lang}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(title)} · {SITE_AUTHOR}</title>
  <meta name="description" content="{html.escape(description, quote=True)}">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap">
  <link rel="stylesheet" href="{rel_root}css/space-page.css?v={CSS_VERSION}">
  <link rel="stylesheet" href="{rel_root}css/blog.css?v={CSS_VERSION}">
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


def render_blog_index(groups: List[PostGroup], topics: Dict[str, Topic]) -> str:
    active_topics = sorted(
        [t for t in topics.values() if t.count > 0],
        key=lambda t: (t.order, t.title_zh.lower()),
    )

    topic_bar_html = ""
    if active_topics:
        topic_btns = [
            f'<button class="topic-pill is-active" type="button" data-topic="all" '
            f'data-label-zh="全部" data-label-en="All">'
            f'<span class="topic-label">All</span>'
            f'<span class="topic-count">{len(groups)}</span>'
            f"</button>"
        ]
        for t in active_topics:
            topic_btns.append(
                f'<button class="topic-pill" type="button" data-topic="{html.escape(t.slug, quote=True)}" '
                f'data-label-zh="{html.escape(t.title_zh, quote=True)}" '
                f'data-label-en="{html.escape(t.title_en, quote=True)}">'
                f'<i class="far fa-folder" aria-hidden="true"></i>'
                f'<span class="topic-label">{html.escape(t.title_en)}</span>'
                f'<span class="topic-count">{t.count}</span>'
                f"</button>"
            )
        topic_bar_html = (
            '\n      <div class="topic-bar" role="region" aria-label="Topics">\n        '
            + "\n        ".join(topic_btns)
            + "\n      </div>"
        )

    rows_html: List[str] = []
    for g in groups:
        zh = g.zh
        en = g.en
        default_post = en or zh
        assert default_post is not None

        zh_title = zh.title if zh else en.title  # type: ignore[union-attr]
        en_title = en.title if en else zh.title  # type: ignore[union-attr]
        zh_href = zh.rel_from_blog if zh else en.rel_from_blog  # type: ignore[union-attr]
        en_href = en.rel_from_blog if en else zh.rel_from_blog  # type: ignore[union-attr]
        zh_search = zh.search_text if zh else en.search_text  # type: ignore[union-attr]
        en_search = en.search_text if en else zh.search_text  # type: ignore[union-attr]
        has_zh = "1" if zh else "0"
        has_en = "1" if en else "0"

        topic_slug = g.topic_slug or ""
        topic_badge_html = ""
        if topic_slug and topic_slug in topics:
            t_obj = topics[topic_slug]
            topic_badge_html = (
                f'<span class="post-row-topic" '
                f'data-label-zh="{html.escape(t_obj.title_zh, quote=True)}" '
                f'data-label-en="{html.escape(t_obj.title_en, quote=True)}">'
                f'<i class="far fa-folder" aria-hidden="true"></i>'
                f'<span class="topic-label">{html.escape(t_obj.title_en)}</span>'
                f"</span>"
            )

        rows_html.append(
            f'<a class="post-row" href="{html.escape(en_href, quote=True)}" '
            f'data-topic="{html.escape(topic_slug, quote=True)}" '
            f'data-href-zh="{html.escape(zh_href, quote=True)}" '
            f'data-href-en="{html.escape(en_href, quote=True)}" '
            f'data-title-zh="{html.escape(zh_title, quote=True)}" '
            f'data-title-en="{html.escape(en_title, quote=True)}" '
            f'data-search-zh="{html.escape(zh_search, quote=True)}" '
            f'data-search-en="{html.escape(en_search, quote=True)}" '
            f'data-has-zh="{has_zh}" data-has-en="{has_en}">'
            f'<span class="post-row-left">'
            f'<i class="far fa-file-lines post-row-icon" aria-hidden="true"></i>'
            f'<span class="post-row-title">{html.escape(en_title)}</span>'
            f'<span class="post-row-lang-hint" hidden></span>'
            f"</span>"
            f'<span class="post-row-right">'
            f"{topic_badge_html}"
            f'<time class="post-row-date" datetime="{html.escape(g.date, quote=True)}">{html.escape(g.date)}</time>'
            f"</span>"
            f"</a>"
        )

    post_list_content = (
        "\n".join(rows_html)
        if rows_html
        else '<div class="empty-state"><i class="far fa-folder-open" aria-hidden="true"></i></div>'
    )

    index_script = """
  <script>
    (function () {
      const LANG_KEY = 'blog-lang';
      const input = document.getElementById('blog-search-input');
      const clearBtn = document.getElementById('blog-search-clear');
      const kbdHint = document.getElementById('blog-search-kbd');
      const rows = Array.from(document.querySelectorAll('.post-row'));
      const topicBtns = Array.from(document.querySelectorAll('.topic-pill'));
      const langBtns = Array.from(document.querySelectorAll('.lang-seg-btn'));
      const emptyEl = document.getElementById('search-empty');
      const postListEl = document.querySelector('.post-list');

      const params = new URLSearchParams(window.location.search);
      let savedLang = null;
      try { savedLang = window.localStorage.getItem(LANG_KEY); } catch (_) {}

      let currentLang = params.get('lang') === 'en' || params.get('lang') === 'zh'
        ? params.get('lang')
        : (savedLang === 'zh' ? 'zh' : 'en');
      let currentTopic = params.get('topic') || 'all';
      if (currentTopic !== 'all' && !topicBtns.some((b) => b.dataset.topic === currentTopic)) {
        currentTopic = 'all';
      }

      function syncUrl() {
        const url = new URL(window.location.href);
        const query = input ? input.value.trim() : '';
        if (query) url.searchParams.set('q', query);
        else url.searchParams.delete('q');

        if (currentTopic !== 'all') url.searchParams.set('topic', currentTopic);
        else url.searchParams.delete('topic');

        if (currentLang === 'zh') url.searchParams.set('lang', 'zh');
        else url.searchParams.delete('lang');

        window.history.replaceState({}, '', url);
      }

      function applyLanguage(lang, persist) {
        currentLang = lang === 'en' ? 'en' : 'zh';
        document.documentElement.lang = currentLang === 'en' ? 'en' : 'zh-CN';
        if (persist) {
          try { window.localStorage.setItem(LANG_KEY, currentLang); } catch (_) {}
        }

        langBtns.forEach((btn) => {
          const active = btn.dataset.lang === currentLang;
          btn.classList.toggle('is-active', active);
          btn.setAttribute('aria-pressed', String(active));
        });

        if (input) {
          input.placeholder = currentLang === 'en' ? 'Search' : '搜索';
        }

        topicBtns.forEach((btn) => {
          const labelEl = btn.querySelector('.topic-label');
          if (labelEl) {
            labelEl.textContent = currentLang === 'en' ? btn.dataset.labelEn : btn.dataset.labelZh;
          }
        });

        rows.forEach((row) => {
          const isEn = currentLang === 'en';
          row.href = isEn ? row.dataset.hrefEn : row.dataset.hrefZh;
          const titleEl = row.querySelector('.post-row-title');
          if (titleEl) {
            titleEl.textContent = isEn ? row.dataset.titleEn : row.dataset.titleZh;
          }
          const hintEl = row.querySelector('.post-row-lang-hint');
          if (hintEl) {
            const missingPreferred = isEn ? row.dataset.hasEn === '0' : row.dataset.hasZh === '0';
            hintEl.hidden = !missingPreferred;
            if (missingPreferred) {
              hintEl.textContent = isEn ? '中' : 'EN';
            }
          }
          const topicBadge = row.querySelector('.post-row-topic');
          if (topicBadge) {
            const tLabel = topicBadge.querySelector('.topic-label');
            if (tLabel) {
              tLabel.textContent = isEn ? topicBadge.dataset.labelEn : topicBadge.dataset.labelZh;
            }
          }
        });

        applyFilters(false);
        if (persist) syncUrl();
      }

      function applyFilters(updateUrl) {
        const query = input ? input.value.trim() : '';
        const terms = query.toLowerCase().split(/\\s+/).filter(Boolean);
        let visible = 0;

        topicBtns.forEach((btn) => {
          btn.classList.toggle('is-active', btn.dataset.topic === currentTopic);
        });

        if (postListEl) {
          postListEl.classList.toggle('is-topic-filtered', currentTopic !== 'all');
        }

        rows.forEach((row) => {
          const topicMatch = currentTopic === 'all' || row.dataset.topic === currentTopic;
          const haystack = currentLang === 'en'
            ? (row.dataset.searchEn + ' ' + row.dataset.searchZh)
            : (row.dataset.searchZh + ' ' + row.dataset.searchEn);
          const searchMatch = terms.every((term) => haystack.includes(term));
          const show = topicMatch && searchMatch;
          row.classList.toggle('is-hidden', !show);
          if (show) visible += 1;
        });

        if (clearBtn) clearBtn.hidden = !query;
        if (kbdHint) kbdHint.hidden = Boolean(query);
        if (emptyEl) emptyEl.hidden = visible > 0 || rows.length === 0;

        if (updateUrl) syncUrl();
      }

      langBtns.forEach((btn) => {
        btn.addEventListener('click', () => applyLanguage(btn.dataset.lang, true));
      });

      topicBtns.forEach((btn) => {
        btn.addEventListener('click', () => {
          currentTopic = btn.dataset.topic;
          applyFilters(true);
        });
      });

      if (input) {
        input.addEventListener('input', () => applyFilters(true));
      }

      if (clearBtn) {
        clearBtn.addEventListener('click', () => {
          input.value = '';
          applyFilters(true);
          input.focus();
        });
      }

      document.addEventListener('keydown', (e) => {
        if (!input) return;
        if (e.key === '/' && document.activeElement !== input && !e.metaKey && !e.ctrlKey && !e.altKey) {
          e.preventDefault();
          input.focus();
        } else if (e.key === 'Escape' && document.activeElement === input) {
          if (input.value) {
            input.value = '';
            applyFilters(true);
          } else {
            input.blur();
          }
        }
      });

      const initialQuery = params.get('q');
      if (initialQuery && input) {
        input.value = initialQuery;
      }
      applyLanguage(currentLang, false);
    })();
  </script>"""

    return (
        render_shell_head("Deep Space", f"Deep Space · {SITE_AUTHOR}", "../", html_lang="en")
        + "\n<body>\n"
        + render_shell_header("../")
        + f"""
    <main class="blog-main">
      <div class="blog-top-bar">
        <div class="blog-top-left">
          <a class="icon-nav-btn" href="../" aria-label="Home" title="Home">
            <i class="fas fa-house" aria-hidden="true"></i>
          </a>
          <h1 class="blog-title"><span class="gradient-text">Deep Space</span></h1>
        </div>
        <div class="lang-switch" role="group" aria-label="Language">
          <button class="lang-seg-btn is-active" type="button" data-lang="en" aria-pressed="true">EN</button>
          <button class="lang-seg-btn" type="button" data-lang="zh" aria-pressed="false">中</button>
        </div>
      </div>
      <div class="blog-search" role="search">
        <i class="fas fa-magnifying-glass blog-search-icon" aria-hidden="true"></i>
        <input
          id="blog-search-input"
          class="blog-search-input"
          type="search"
          placeholder="Search"
          autocomplete="off"
          aria-label="Search posts"
        >
        <kbd id="blog-search-kbd" class="blog-search-kbd" aria-hidden="true">/</kbd>
        <button id="blog-search-clear" class="blog-search-clear" type="button" aria-label="Clear search" hidden>&times;</button>
      </div>{topic_bar_html}
      <section class="post-list" aria-label="Posts">
        {post_list_content}
      </section>
      <div id="search-empty" class="empty-state" hidden>
        <i class="fas fa-magnifying-glass" aria-hidden="true"></i>
      </div>
    </main>
"""
        + render_shell_footer("../")
        + index_script
        + "\n</body>\n</html>\n"
    )


def relative_post_href(current: Post, target: Post) -> str:
    """Compute clean relative URL from current post dir to target post dir."""
    if current.topic_slug == target.topic_slug:
        return f"../{target.out_slug}/"
    # Go up to blog/ first, then down to target
    up_to_blog = "../../" if current.topic_slug else "../"
    if target.topic_slug:
        return f"{up_to_blog}{target.topic_slug}/{target.out_slug}/"
    return f"{up_to_blog}{target.out_slug}/"


def render_post_page(
    post: Post,
    alt_post: Optional[Post],
    topic: Optional[Topic],
    prev_post: Optional[Post],
    next_post: Optional[Post],
) -> str:
    is_en = post.lang == "en"
    rel_root = "../../../" if post.topic_slug else "../../"
    rel_blog = "../../" if post.topic_slug else "../"
    html_lang = "en" if is_en else "zh-CN"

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

    toc_summary_label = "Contents" if is_en else "目录 · Contents"
    toc_mobile_html = (
        f'<details class="toc-mobile">'
        f"<summary>{toc_summary_label}</summary>"
        f'<ul class="toc-list">{toc_items}</ul>'
        f"</details>"
        if has_toc
        else ""
    )

    toc_rail_html = (
        f'<aside class="toc-rail" aria-label="Contents">'
        f'<div class="toc-ticks" aria-hidden="true">{toc_ticks}</div>'
        f'<nav class="toc-drawer">'
        f'<ul class="toc-list">{toc_items}</ul>'
        f"</nav>"
        f"</aside>"
        if has_toc
        else ""
    )

    # Language switch button if a paired translation exists
    lang_switch_html = ""
    if alt_post:
        zh_href = "./" if not is_en else relative_post_href(post, alt_post)
        en_href = "./" if is_en else relative_post_href(post, alt_post)
        zh_cls = "lang-seg-btn is-active" if not is_en else "lang-seg-btn"
        en_cls = "lang-seg-btn is-active" if is_en else "lang-seg-btn"
        lang_switch_html = (
            '<div class="lang-switch" role="group" aria-label="Language">'
            f'<a class="{en_cls}" href="{html.escape(en_href, quote=True)}" data-set-lang="en">EN</a>'
            f'<a class="{zh_cls}" href="{html.escape(zh_href, quote=True)}" data-set-lang="zh">中</a>'
            "</div>"
        )

    topic_meta_html = ""
    if topic:
        t_title = topic.title_en if is_en else topic.title_zh
        topic_href = f"{rel_blog}?topic={html.escape(topic.slug, quote=True)}"
        topic_meta_html = (
            '<span class="meta-sep">·</span>'
            f'<a class="post-meta-topic" href="{topic_href}">'
            f'<i class="far fa-folder" aria-hidden="true"></i>'
            f"<span>{html.escape(t_title)}</span>"
            f"</a>"
        )

    prev_label = "← Newer" if is_en else "← 上一篇"
    next_label = "Older →" if is_en else "下一篇 →"
    nav_links: List[str] = []
    if prev_post:
        nav_links.append(
            f'<a class="post-nav-link prev" href="{html.escape(relative_post_href(post, prev_post), quote=True)}">'
            f'<span class="post-nav-label">{prev_label}</span>'
            f'<span class="post-nav-title">{html.escape(prev_post.title)}</span>'
            f"</a>"
        )
    if next_post:
        nav_links.append(
            f'<a class="post-nav-link next" href="{html.escape(relative_post_href(post, next_post), quote=True)}">'
            f'<span class="post-nav-label">{next_label}</span>'
            f'<span class="post-nav-title">{html.escape(next_post.title)}</span>'
            f"</a>"
        )
    post_nav_html = f'<nav class="post-nav" aria-label="Post navigation">{"".join(nav_links)}</nav>' if nav_links else ""

    hljs_tag = (
        f'\n  <script src="{HLJS_CDN}" defer onload="if(window.hljs)hljs.highlightAll()"></script>'
        if post.has_code
        else ""
    )

    post_script = """
  <script>
    (function () {
      // Persist language preference when clicking language switch
      document.querySelectorAll('[data-set-lang]').forEach((el) => {
        el.addEventListener('click', () => {
          try { window.localStorage.setItem('blog-lang', el.dataset.setLang); } catch (_) {}
        });
      });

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
        render_shell_head(post.title, post.summary or post.title, rel_root, html_lang=html_lang)
        + "\n<body>\n"
        + render_shell_header(rel_root)
        + f"""
    <main class="page-layout">
      <article class="surface-card">
        <div class="page-top-nav post-top-nav">
          <div class="post-top-left">
            <a class="icon-nav-btn" href="{rel_blog}" aria-label="Deep Space" title="Deep Space">
              <i class="fas fa-arrow-left" aria-hidden="true"></i>
            </a>
            <a class="icon-nav-btn" href="{rel_root}" aria-label="Home" title="Home">
              <i class="fas fa-house" aria-hidden="true"></i>
            </a>
          </div>
          {lang_switch_html}
        </div>
        <header class="article-header">
          <div class="post-meta">
            <time datetime="{html.escape(post.date, quote=True)}">{html.escape(post.date)}</time>
            <span class="meta-sep">·</span>
            <span>{post.reading_minutes} min read</span>
            {topic_meta_html}
          </div>
          <h1 class="article-title">{html.escape(post.title)}</h1>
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
        + render_shell_footer(rel_root)
        + hljs_tag
        + post_script
        + "\n</body>\n</html>\n"
    )


# ---------------------------------------------------------------------------
# Scanning, Cleanup & Main Build Pipeline
# ---------------------------------------------------------------------------

def is_generated_dir(path: Path) -> bool:
    idx = path / "index.html"
    if not idx.exists():
        return False
    try:
        return GENERATED_MARKER in idx.read_text(encoding="utf-8")[:260]
    except OSError:
        return False


def clean_stale_generated_dirs(valid_output_dirs: set[Path]) -> None:
    if not BLOG_DIR.exists():
        return
    resolved_valid = {p.resolve() for p in valid_output_dirs}

    for entry in list(BLOG_DIR.iterdir()):
        if not entry.is_dir() or entry.name == "posts":
            continue
        if is_generated_dir(entry):
            if entry.resolve() not in resolved_valid:
                shutil.rmtree(entry)
            continue

        # Check 1-level topic output directories for generated child post dirs
        removed_any = False
        for child in list(entry.iterdir()):
            if child.is_dir() and is_generated_dir(child):
                if child.resolve() not in resolved_valid:
                    shutil.rmtree(child)
                    removed_any = True
        if removed_any and not any(entry.iterdir()):
            entry.rmdir()


def scan_folder(
    folder: Path,
    topic: Optional[Topic],
    groups: Dict[Tuple[str, str], PostGroup],
) -> None:
    md_files = sorted(
        f for f in folder.glob("*.md") if not f.name.startswith(("_", "."))
    )
    sibling_stems = {f.stem for f in md_files}
    topic_slug = topic.slug if topic else None
    topic_terms = f"{topic.title_zh} {topic.title_en} {topic.slug}" if topic else ""

    for md_file in md_files:
        raw = md_file.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(raw)
        is_draft = str(meta.get("draft", "")).lower() in ("true", "1", "yes")
        if is_draft:
            continue

        lang, base_stem = detect_lang_and_base_stem(md_file.stem, sibling_stems, meta)
        base_slug, date, has_explicit_date = derive_slug_and_date(base_stem, meta)
        out_slug = f"{base_slug}-en" if lang == "en" else base_slug

        h1_title, body_without_h1 = extract_leading_h1(body)
        if not meta.get("title") and h1_title:
            title = h1_title
            body = body_without_h1
        else:
            title = str(meta.get("title") or base_slug.replace("-", " ").title())
        summary = str(meta.get("summary") or extract_fallback_summary(body))

        renderer = MarkdownRenderer()
        body_html = renderer.render(body)

        post = Post(
            base_slug=base_slug,
            out_slug=out_slug,
            lang=lang,
            topic_slug=topic_slug,
            title=title,
            date=date,
            summary=summary,
            body_html=body_html,
            search_text=build_search_text(title, date, summary, body, topic_terms),
            toc=renderer.toc,
            reading_minutes=estimate_reading_minutes(body),
            has_code=renderer.has_code,
            source_name=md_file.name,
            has_explicit_date=has_explicit_date,
        )

        key = (topic_slug or "", base_slug)
        if key not in groups:
            groups[key] = PostGroup(key=key, topic_slug=topic_slug, base_slug=base_slug)
        grp = groups[key]
        if lang == "en":
            if grp.en is not None:
                raise ValueError(f"Duplicate English post for slug '{base_slug}': {md_file}")
            grp.en = post
        else:
            if grp.zh is not None:
                raise ValueError(f"Duplicate Chinese post for slug '{base_slug}': {md_file}")
            grp.zh = post


def build() -> None:
    BLOG_DIR.mkdir(parents=True, exist_ok=True)
    POSTS_DIR.mkdir(parents=True, exist_ok=True)

    topics: Dict[str, Topic] = {}
    groups_map: Dict[Tuple[str, str], PostGroup] = {}

    # 1. Scan top-level standalone posts: blog/posts/*.md
    scan_folder(POSTS_DIR, topic=None, groups=groups_map)

    # 2. Scan 1-level topic folders: blog/posts/<topic>/*.md
    for entry in sorted(POSTS_DIR.iterdir()):
        if not entry.is_dir() or entry.name.startswith(("_", ".")):
            continue
        topic = load_topic(entry)
        if topic.slug in topics:
            raise ValueError(f"Duplicate topic slug detected: '{topic.slug}' ({entry.name})")
        topics[topic.slug] = topic
        scan_folder(entry, topic=topic, groups=groups_map)

    # Inherit date between paired zh/en versions if one omitted explicit date
    for grp in groups_map.values():
        if grp.zh and grp.en:
            if not grp.en.has_explicit_date and grp.zh.has_explicit_date:
                grp.en.date = grp.zh.date
            elif not grp.zh.has_explicit_date and grp.en.has_explicit_date:
                grp.zh.date = grp.en.date

    # Count posts per topic
    for grp in groups_map.values():
        if grp.topic_slug and grp.topic_slug in topics:
            topics[grp.topic_slug].count += 1

    # Sort newest first
    sorted_groups = sorted(groups_map.values(), key=lambda g: g.sort_key, reverse=True)

    # Collect valid output directories
    valid_output_dirs: set[Path] = set()
    total_pages = 0
    for grp in sorted_groups:
        if grp.zh:
            valid_output_dirs.add(grp.zh.output_dir)
            total_pages += 1
        if grp.en:
            valid_output_dirs.add(grp.en.output_dir)
            total_pages += 1

    clean_stale_generated_dirs(valid_output_dirs)

    # Write blog index
    (BLOG_DIR / "index.html").write_text(
        render_blog_index(sorted_groups, topics), encoding="utf-8"
    )

    # Group sequence for prev/next navigation:
    # Topic posts navigate within their topic; standalone posts navigate across standalone posts
    buckets: Dict[Optional[str], List[PostGroup]] = {}
    for grp in sorted_groups:
        buckets.setdefault(grp.topic_slug, []).append(grp)

    for topic_slug, bucket in buckets.items():
        topic_obj = topics.get(topic_slug) if topic_slug else None
        for idx, grp in enumerate(bucket):
            newer_grp = bucket[idx - 1] if idx > 0 else None
            older_grp = bucket[idx + 1] if idx + 1 < len(bucket) else None

            for post, alt_post in ((grp.zh, grp.en), (grp.en, grp.zh)):
                if not post:
                    continue
                prev_post = newer_grp.pick(post.lang) if newer_grp else None
                next_post = older_grp.pick(post.lang) if older_grp else None
                out_dir = post.output_dir
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "index.html").write_text(
                    render_post_page(
                        post=post,
                        alt_post=alt_post,
                        topic=topic_obj,
                        prev_post=prev_post,
                        next_post=next_post,
                    ),
                    encoding="utf-8",
                )

    topic_count = sum(1 for t in topics.values() if t.count > 0)
    print(
        f"Built {len(sorted_groups)} post(s) ({total_pages} page(s), {topic_count} topic(s)) into {BLOG_DIR.relative_to(ROOT)}/"
    )


if __name__ == "__main__":
    build()
