---
title: Entering Deep Space: Building a Minimal Static Blog
date: 2026-12-02
summary: How this personal site pairs a Three.js 3D deep-space backdrop with a zero-dependency static blog supporting bilingual posts and single-level topics.
---

Welcome aboard. Instead of adopting a heavy blogging framework, this space stays intentionally minimal—**just write plain Markdown under `blog/posts/`**, push to GitHub, and let a tiny standard-library Python script build clean static pages that share the same Apple-inspired deep-space aesthetic.

> Freedom and Romance Last Forever — 唯自由与浪漫不可辜负。

## Why No Blog Framework

Full-featured static site generators (Hugo, Hexo, Jekyll) are capable, yet often introduce theme upgrades, plugin friction, and dependency overhead. Owning every line of HTML, CSS, and build logic keeps things calm and effortless:

- **Zero external dependencies**: the build script uses only Python's standard library and finishes in milliseconds locally and in GitHub Actions.
- **Unified aesthetic**: the homepage, blog, and resume share the exact same Three.js starfield and Liquid Glass materials.
- **Focus on writing**: drop a new `.md` file into `blog/posts/` and everything updates automatically.

## Writing a New Post

Create a file named `YYYY-MM-DD-slug.md` under `blog/posts/` with minimal frontmatter:

```markdown
---
title: Your Post Title
date: 2026-12-05
summary: A brief summary for metadata and search.
---

## Section Heading

Start writing in Markdown...
```

### Bilingual Posts & Single-Level Topics

- **English counterpart**: append `en` (or `-en`) to the Chinese filename in the same folder—for example `2026-12-02-welcome-to-deep-space.md` and `2026-12-02-welcome-to-deep-space-en.md` (or `...en.md`)—and the `中 / EN` toggle links them automatically.
- **Topics (1-level folders)**: create a folder directly under `blog/posts/` (e.g., `blog/posts/kernel-notes/`). Optionally add a `_topic.yaml` file with `title` and `title_en` to customize bilingual display names.

### Local Preview & Auto Deploy

Preview locally anytime:

```bash
python3 scripts/build_blog.py
python3 -m http.server 8000
```

Pushing to `main` triggers `.github/workflows/pages.yml`, which runs `build_blog.py` and deploys `blog/` automatically to GitHub Pages.

### Supported Features

| Feature | Details |
| :--- | :--- |
| Bilingual Toggle | Append `en` / `-en` to pair Chinese and English versions automatically |
| Single-Level Topics | Add a subfolder under `blog/posts/` to organize posts into a topic |
| Auto TOC | Floating right-edge abstract ticks on desktop & collapsible outline on mobile |
| Instant Search | Live full-text search across titles, summaries, topics, and body content |
| Syntax Highlighting | Automatic language detection with one-click copy button |
| Draft Mode | Set `draft: true` in frontmatter to keep a post unpublished |

## Closing Thoughts

Leave complexity to the tools, and keep space quiet for writing. More technical explorations, systems notes, and everyday reflections will land here soon.
