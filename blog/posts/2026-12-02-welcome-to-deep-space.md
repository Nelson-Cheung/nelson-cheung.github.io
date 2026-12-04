---
title: 深空启航：用纯静态方式搭建个人博客
date: 2026-12-02
summary: 记录把个人主页升级为 Three.js 3D 深空巡航背景，并用零依赖 Python 脚本搭建极简静态博客的完整思路。
---

欢迎来到这里。相比套用笨重的博客框架，我更希望这片小小的个人空间保持纯粹——**只需要在 `blog/posts/` 里写纯 Markdown**，推送到 GitHub 后自动构建为与首页深空风格一致的静态页面。

> Freedom and Romance Last Forever — 唯自由与浪漫不可辜负。

## 为什么不用博客框架

传统的静态博客系统（如 Hugo、Hexo、Jekyll）功能很全，但也常常伴随着主题升级、插件兼容、依赖维护等隐性负担。对于一个个人主页而言，自己掌控全部 HTML、CSS 和构建脚本反而更轻松：

- **零额外依赖**：构建脚本只使用 Python 标准库，在本地与 GitHub Actions 上几十毫秒即可跑完。
- **风格完全统一**：博客列表页与正文页直接复用首页的 Three.js 深空星场与暖橙渐变配色。
- **专注写作**：以后每次写文章，只需新建一个 `.md` 文件，不再需要手动维护文章清单。

## 如何写一篇新文章

在 `blog/posts/` 目录下新建一个以 `YYYY-MM-DD-slug.md` 命名的文件，在顶部写上简单的元信息即可：

```markdown
---
title: 我的新文章标题
date: 2026-12-05
summary: 一句话摘要，会显示在博客列表卡片上。
---

## 正文标题

这里开始写 Markdown 正文……
```

### 本地预览与自动部署

本地想预览渲染效果时，运行下面两条命令即可：

```bash
python3 scripts/build_blog.py
python3 -m http.server 8000
```

推送到 `main` 分支后，`.github/workflows/pages.yml` 会自动执行 `build_blog.py` 并将 `blog/` 一同部署到 GitHub Pages：

```yaml
- name: Build blog
  run: python3 scripts/build_blog.py
- name: Prepare site
  run: |
    mkdir -p _site
    cp index.html _site/
    cp -R blog css images js media uploads _site/
```

### 支持的排版特性

构建脚本支持常见的 Markdown 语法与阅读体验增强：

| 功能 | 说明 |
| :--- | :--- |
| 中英切换 | 同目录下在中文文件名后加 `en`（或 `-en`）即可自动配对英文版 |
| 专题目录 | 在 `blog/posts/` 下新建一级子文件夹即可自动生成专题分类 |
| 自动目录（TOC） | 根据 `H2` / `H3` 标题自动生成右侧跟随刻度与移动端折叠目录 |
| 全文搜索 | 支持按文章标题、摘要与正文内容实时模糊检索 |
| 代码高亮 | 自动识别语言并高亮展示，附带一键复制按钮 |
| 草稿模式 | 在 frontmatter 中设置 `draft: true` 即可暂不发布 |

## 写在最后

把复杂留给工具，把安静和自由留给写作。接下来这里会陆续记录一些技术探索、工程笔记与日常随想。
