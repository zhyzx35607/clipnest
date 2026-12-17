"""Render standalone HTML galleries for saved code snippets."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape


def render_snippet_gallery(snippets: Sequence[Mapping[str, object]]) -> str:
    """Return a self-contained HTML page for the selected code snippets."""
    cards = []
    for index, snippet in enumerate(snippets, start=1):
        title = escape(str(snippet.get("title") or "未命名片段"))
        language = escape(str(snippet.get("language") or "未指定"))
        content = escape(str(snippet.get("content") or ""))
        cards.append(
            f"""<article class="snippet-card">
  <header class="snippet-heading">
    <div><h2>{title}</h2><span class="language">{language}</span></div>
    <button class="copy-button" type="button" data-copy="snippet-{index}">复制代码</button>
  </header>
  <pre><code id="snippet-{index}">{content}</code></pre>
  <p class="copy-status" aria-live="polite"></p>
</article>"""
        )

    if cards:
        body = "\n".join(cards)
        summary = f"共 {len(cards)} 条代码片段"
    else:
        body = '<p class="empty-state">暂无代码片段</p>'
        summary = "共 0 条代码片段"

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>离线代码片段合集</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; color: #202820; background: #f4f7f3; }}
    body {{ max-width: 960px; margin: 0 auto; padding: 32px 20px 56px; }}
    h1 {{ margin: 0; font-size: clamp(1.7rem, 5vw, 2.3rem); }}
    .summary {{ margin: 8px 0 24px; color: #58665c; }}
    .snippet-card {{ margin: 16px 0; padding: 18px; border: 1px solid #d5ded7; border-radius: 12px; background: #fff; }}
    .snippet-heading {{ display: flex; justify-content: space-between; align-items: start; gap: 16px; }}
    .snippet-heading h2 {{ margin: 0 0 6px; font-size: 1.2rem; overflow-wrap: anywhere; }}
    .language {{ color: #526458; font-size: .9rem; }}
    .copy-button {{ flex: 0 0 auto; border: 1px solid #b9c8bc; border-radius: 7px; padding: 7px 11px; background: #f4f8f4; color: #183d29; font: inherit; cursor: pointer; }}
    .copy-button:focus-visible {{ outline: 3px solid #72b88b; outline-offset: 2px; }}
    pre {{ overflow: auto; margin: 14px 0 0; padding: 14px; border-radius: 8px; background: #17211a; color: #eef6ef; line-height: 1.55; tab-size: 4; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; white-space: pre; }}
    .copy-status {{ min-height: 1.2em; margin: 7px 0 0; color: #376a47; font-size: .85rem; }}
    .empty-state {{ padding: 24px; border: 1px dashed #b9c8bc; border-radius: 10px; color: #58665c; text-align: center; }}
    @media (prefers-color-scheme: dark) {{
      :root {{ color: #e7eee8; background: #151b17; }}
      .summary, .language, .empty-state {{ color: #b0beb3; }}
      .snippet-card {{ border-color: #39463c; background: #202822; }}
      .copy-button {{ border-color: #58685c; background: #28362c; color: #e7f5e9; }}
    }}
  </style>
</head>
<body>
  <main>
    <h1>离线代码片段合集</h1>
    <p class="summary">{summary}</p>
    <section aria-label="代码片段">
      {body}
    </section>
  </main>
  <script>
    document.querySelectorAll(".copy-button").forEach((button) => {{
      button.addEventListener("click", async () => {{
        const code = document.getElementById(button.dataset.copy);
        const status = button.closest(".snippet-card").querySelector(".copy-status");
        let copied = false;
        try {{
          if (navigator.clipboard && window.isSecureContext) {{
            await navigator.clipboard.writeText(code.textContent);
            copied = true;
          }}
        }} catch {{}}
        if (!copied) {{
          const textarea = document.createElement("textarea");
          textarea.value = code.textContent;
          textarea.setAttribute("readonly", "");
          textarea.style.position = "fixed";
          textarea.style.opacity = "0";
          document.body.append(textarea);
          textarea.select();
          copied = document.execCommand("copy");
          textarea.remove();
        }}
        status.textContent = copied ? "已复制代码" : "无法访问剪贴板，请手动选择代码复制。";
      }});
    }});
  </script>
</body>
</html>
"""
