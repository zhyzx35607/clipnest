#!/usr/bin/env python3
"""通过真实 ClipNest 服务和 Chromium 验证详情选区引用复制。"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_clip_domain_filter import chromium_executable


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_DIRECTORY = ROOT / "verification" / "selected-source-quote" / "quote-copy"

CLIP_TITLE = "选中来源引用复制烟测标题"
SOURCE_URL = "https://docs.example.test/guides/selected-source-quote"
FIRST_PARAGRAPH = "第一段开头保留在摘录之外。跨段摘录从这里开始，包含可靠来源。"
SECOND_PARAGRAPH = "第二段是选区中的中间段落，用于确认换段内容会一并复制。"
THIRD_PARAGRAPH = "第三段包含摘录终点；后面的文字仍留在选区之外。"
CLIP_CONTENT = "\n\n".join((FIRST_PARAGRAPH, SECOND_PARAGRAPH, THIRD_PARAGRAPH))
SELECTION_START = "跨段摘录从这里开始"
SELECTION_END = "第三段包含摘录终点"

UNLINKED_TITLE = "没有来源链接的引用剪藏"
UNLINKED_CONTENT = "没有来源链接也可以复制正文引用。\n\n这段文字应标记来源未记录。"
UNLINKED_SELECTION_START = "也可以复制正文引用"
UNLINKED_SELECTION_END = "来源未记录"

NEXT_TITLE = "切换详情后的新来源剪藏"
NEXT_URL = "https://notes.example.test/articles/quote-copy-next"
NEXT_CONTENT = "新详情中的第一段。新剪藏摘录从这里开始。\n\n新详情的第二段包含引用终点。"
NEXT_SELECTION_START = "新剪藏摘录从这里开始"
NEXT_SELECTION_END = "新详情的第二段包含引用终点。"

FAVORITE_TITLE = "收藏字段完整性烟测代码"
FAVORITE_URL = "https://code.example.test/snippets/favorite-field-integrity"
FAVORITE_CONTENT = "def quote_copy_favorite_smoke():\n    return 'unchanged'\n"


def create_clip(
    base_url: str,
    *,
    title: str,
    content: str,
    url: str = "",
    source_type: str = "text",
) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "url": url or None,
            "content": content,
            "source_type": source_type,
        },
    )
    clip_id = created.get("id") if isinstance(created, dict) else None
    assert isinstance(clip_id, int), f"创建测试剪藏失败：{created!r}"
    assert created.get("title") == title, created
    assert created.get("url") == url, created
    assert created.get("content") == content, created
    assert created.get("source_type") == source_type, created
    return clip_id


def markdown_quote(selected_text: str, title: str, source_url: str = "") -> str:
    quote = "\n".join(
        f"> {line}" if line else ">"
        for line in selected_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    )
    source = f"<{source_url}>" if source_url else "未记录来源"
    return f"{quote}\n\n> — 《{title}》\n> 来源：{source}"


def select_cross_paragraph_text(
    page: Any, *, start_text: str, end_text: str, full_text: str
) -> str:
    selection = page.locator("#detailBody [data-detail-content]").evaluate(
        """(content, { startText, endText }) => {
          if (!content) throw new Error('详情正文不存在');
          const textNodes = [];
          const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
          while (walker.nextNode()) textNodes.push(walker.currentNode);
          const completeText = textNodes.map(node => node.textContent || '').join('');
          const start = completeText.indexOf(startText);
          const end = completeText.indexOf(endText);
          if (start < 0 || end < start) {
            throw new Error('没有找到选区起止文本');
          }
          const positionAt = offset => {
            let consumed = 0;
            for (const node of textNodes) {
              const length = (node.textContent || '').length;
              if (offset <= consumed + length) return [node, offset - consumed];
              consumed += length;
            }
            const lastNode = textNodes.at(-1);
            if (lastNode) return [lastNode, (lastNode.textContent || '').length];
            throw new Error('详情正文没有文本节点');
          };
          const [startNode, startOffset] = positionAt(start);
          const [endNode, endOffset] = positionAt(end + endText.length);
          const range = document.createRange();
          range.setStart(startNode, startOffset);
          range.setEnd(endNode, endOffset);
          const selection = window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
          return selection.toString();
        }""",
        {"startText": start_text, "endText": end_text},
    )
    expected = full_text[
        full_text.index(start_text) : full_text.index(end_text) + len(end_text)
    ]
    assert selection == expected, f"浏览器实际选区错误：{selection!r} != {expected!r}"
    assert "\n\n" in selection, "测试选区没有跨越正文段落"
    return selection


def assert_quote_state_reset(page: Any) -> None:
    assert page.locator("#selectedQuoteCopyStatus").inner_text() == ""
    manual_copy = page.locator("#selectedQuoteManualCopy")
    assert manual_copy.input_value() == ""
    assert manual_copy.is_hidden(), "切换详情后手动复制框仍可见"


def open_clip(page: Any, clip_id: int, title: str) -> None:
    page.locator(f'#clipList .clip-title[data-id="{clip_id}"]').click()
    page.locator("#detailDialog").wait_for(state="visible")
    page.wait_for_function(
        "expected => document.querySelector('#detailTitle')?.textContent === expected",
        arg=title,
    )


def assert_detail(page: Any, *, title: str, content: str, url: str = "") -> None:
    assert page.locator("#detailTitle").inner_text() == title
    body = page.locator("#detailBody [data-detail-content]")
    body.wait_for(state="visible")
    assert body.text_content() == content
    source_link = page.locator("#detailBody a.detail-url")
    if url:
        assert source_link.inner_text() == url
        assert source_link.get_attribute("href") == url
    else:
        assert source_link.count() == 0, "无来源剪藏意外显示了原文链接"


def run_browser(base_url: str, clip_ids: dict[str, int], *, launch: bool) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "此烟测需要 Python Playwright 和已缓存的 Chromium 浏览器。"
        ) from error

    EVIDENCE_DIRECTORY.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
            env={**os.environ, "TMPDIR": os.environ.get("TMPDIR", "/tmp")},
        )
        try:
            context = browser.new_context(
                permissions=["clipboard-read", "clipboard-write"]
            )
            page = context.new_page()
            browser_errors: list[str] = []
            page.on(
                "console",
                lambda message: browser_errors.append(f"console.error: {message.text}")
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
            page.on(
                "response",
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )

            page.goto(base_url, wait_until="domcontentloaded")
            for clip_id in clip_ids.values():
                page.locator(f'#clipList .clip-title[data-id="{clip_id}"]').wait_for(
                    state="visible"
                )

            favorite_id = clip_ids["favorite"]
            before_favorite = request_json(base_url, f"/api/clips/{favorite_id}")
            favorite_button = page.locator(
                f'#clipList button[data-action="toggle-favorite"][data-id="{favorite_id}"]'
            )
            assert favorite_button.get_attribute("aria-pressed") == "false"
            with page.expect_response(
                lambda response: response.request.method == "PATCH"
                and response.url.endswith(f"/api/clips/{favorite_id}/favorite")
            ) as favorite_response:
                favorite_button.click()
            assert favorite_response.value.status == 200
            page.wait_for_function(
                "clipId => document.querySelector(" 
                '`#clipList button[data-action="toggle-favorite"][data-id="${clipId}"]`'
                ")?.getAttribute('aria-pressed') === 'true'",
                arg=favorite_id,
            )
            after_favorite = request_json(base_url, f"/api/clips/{favorite_id}")
            assert after_favorite.get("favorited") is True, after_favorite
            for field in ("title", "content", "url"):
                assert after_favorite.get(field) == before_favorite.get(field), (
                    f"收藏操作意外修改 {field}：{before_favorite!r} -> {after_favorite!r}"
                )

            source_id = clip_ids["source"]
            open_clip(page, source_id, CLIP_TITLE)
            assert_detail(page, title=CLIP_TITLE, content=CLIP_CONTENT, url=SOURCE_URL)
            status = page.locator("#selectedQuoteCopyStatus")
            manual_copy = page.locator("#selectedQuoteManualCopy")
            copy_button = page.get_by_role(
                "button", name="复制选中内容为引用", exact=True
            )

            copy_button.click()
            assert status.inner_text() == "请先选中正文中的文字。"
            assert manual_copy.is_hidden()
            assert manual_copy.input_value() == ""
            page.screenshot(
                path=str(EVIDENCE_DIRECTORY / "quote-copy-no-selection.png")
            )

            selected_text = select_cross_paragraph_text(
                page,
                start_text=SELECTION_START,
                end_text=SELECTION_END,
                full_text=CLIP_CONTENT,
            )
            expected_markdown = markdown_quote(selected_text, CLIP_TITLE, SOURCE_URL)
            copy_button.click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=expected_markdown,
            )
            clipboard_text = page.evaluate("navigator.clipboard.readText()")
            assert clipboard_text == expected_markdown, (
                f"剪贴板 Markdown 不完全匹配：{clipboard_text!r} != {expected_markdown!r}"
            )
            assert status.inner_text() == "已复制所选摘录。"
            assert manual_copy.is_hidden()
            page.screenshot(
                path=str(EVIDENCE_DIRECTORY / "quote-copy-source-success.png")
            )

            page.evaluate(
                """() => {
                  const clipboard = navigator.clipboard;
                  Object.defineProperty(clipboard, '__quoteSmokeOriginalWriteText', {
                    configurable: true,
                    value: clipboard.writeText
                  });
                  Object.defineProperty(clipboard, 'writeText', {
                    configurable: true,
                    writable: true,
                    value: () => Promise.reject(new Error('simulated clipboard denial'))
                  });
                }"""
            )
            copy_button.click()
            assert status.inner_text() == (
                "自动复制失败，已选中下方内容，请按 Ctrl/Cmd+C 手动复制。"
            )
            assert manual_copy.is_visible()
            manual_text = manual_copy.input_value()
            assert manual_text == expected_markdown, (
                f"手动复制 Markdown 与正常剪贴板内容不一致：{manual_text!r}"
            )
            assert manual_copy.evaluate("element => element.selectionStart === 0")
            page.screenshot(
                path=str(EVIDENCE_DIRECTORY / "quote-copy-manual-fallback.png")
            )
            page.evaluate(
                """() => {
                  const clipboard = navigator.clipboard;
                  Object.defineProperty(clipboard, 'writeText', {
                    configurable: true,
                    writable: true,
                    value: clipboard.__quoteSmokeOriginalWriteText
                  });
                  delete clipboard.__quoteSmokeOriginalWriteText;
                }"""
            )

            page.locator("#readingNext").click()
            page.wait_for_function(
                "expected => document.querySelector('#detailTitle')?.textContent === expected",
                arg=UNLINKED_TITLE,
            )
            assert_quote_state_reset(page)
            assert_detail(
                page, title=UNLINKED_TITLE, content=UNLINKED_CONTENT
            )
            page.screenshot(
                path=str(EVIDENCE_DIRECTORY / "quote-copy-reset-on-detail-switch.png")
            )

            unlinked_selection = select_cross_paragraph_text(
                page,
                start_text=UNLINKED_SELECTION_START,
                end_text=UNLINKED_SELECTION_END,
                full_text=UNLINKED_CONTENT,
            )
            expected_unlinked_markdown = markdown_quote(
                unlinked_selection, UNLINKED_TITLE
            )
            copy_button.click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=expected_unlinked_markdown,
            )
            assert page.evaluate("navigator.clipboard.readText()") == expected_unlinked_markdown
            assert "来源：未记录来源" in expected_unlinked_markdown
            assert status.inner_text() == "已复制所选摘录。"
            page.screenshot(
                path=str(EVIDENCE_DIRECTORY / "quote-copy-no-source.png")
            )

            page.locator("#readingNext").click()
            page.wait_for_function(
                "expected => document.querySelector('#detailTitle')?.textContent === expected",
                arg=NEXT_TITLE,
            )
            assert_quote_state_reset(page)
            assert_detail(page, title=NEXT_TITLE, content=NEXT_CONTENT, url=NEXT_URL)
            next_selection = select_cross_paragraph_text(
                page,
                start_text=NEXT_SELECTION_START,
                end_text=NEXT_SELECTION_END,
                full_text=NEXT_CONTENT,
            )
            expected_next_markdown = markdown_quote(next_selection, NEXT_TITLE, NEXT_URL)
            copy_button.click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=expected_next_markdown,
            )
            assert page.evaluate("navigator.clipboard.readText()") == expected_next_markdown
            assert NEXT_TITLE in expected_next_markdown
            assert NEXT_URL in expected_next_markdown
            assert CLIP_TITLE not in expected_next_markdown
            assert status.inner_text() == "已复制所选摘录。"
            page.screenshot(
                path=str(EVIDENCE_DIRECTORY / "quote-copy-switched-source-success.png")
            )

            assert not browser_errors, "浏览器错误：\n" + "\n".join(browser_errors)
            print(f"来源剪藏的引用 Markdown：\n{clipboard_text}", flush=True)
            print(f"无来源剪藏的引用 Markdown：\n{expected_unlinked_markdown}", flush=True)
            if launch and sys.stdin.isatty():
                input("浏览器保持打开；按 Enter 结束烟测并关闭。")
            context.close()
        finally:
            browser.close()


def main() -> None:
    if not __debug__:
        raise RuntimeError("烟测必须启用全部 assert，不能使用 python -O。")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--launch",
        action="store_true",
        help="交互终端中验证后等待 Enter 关闭；Chromium 始终以 headless 模式运行",
    )
    arguments = parser.parse_args()
    os.environ.setdefault("TMPDIR", "/tmp")
    tempfile.tempdir = os.environ["TMPDIR"]

    with tempfile.TemporaryDirectory(prefix="clipnest-quote-copy-") as temp_dir:
        database_path = Path(temp_dir) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clip_ids = {
                "favorite": create_clip(
                    base_url,
                    title=FAVORITE_TITLE,
                    url=FAVORITE_URL,
                    content=FAVORITE_CONTENT,
                    source_type="code",
                ),
                "next": create_clip(
                    base_url,
                    title=NEXT_TITLE,
                    url=NEXT_URL,
                    content=NEXT_CONTENT,
                    source_type="web",
                ),
                "unlinked": create_clip(
                    base_url,
                    title=UNLINKED_TITLE,
                    content=UNLINKED_CONTENT,
                    source_type="text",
                ),
                "source": create_clip(
                    base_url,
                    title=CLIP_TITLE,
                    url=SOURCE_URL,
                    content=CLIP_CONTENT,
                    source_type="web",
                ),
            }
            run_browser(base_url, clip_ids, launch=arguments.launch)
        finally:
            details = stop_server(server)
            if server.returncode != 0 and details.strip():
                print(details, file=sys.stderr)
                raise RuntimeError(
                    f"ClipNest 服务未正常退出（退出码 {server.returncode}）。"
                )
    print(
        "选中来源引用烟测通过：无选区提示、完整 Markdown、无来源文案、"
        "剪贴板拒绝回退、收藏字段完整性和详情切换重置均已验证。"
    )


if __name__ == "__main__":
    main()
