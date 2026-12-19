#!/usr/bin/env python3
"""使用真实浏览器核对代码片段原文复制与失败回退。"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from smoke_code_snippet_preview import (
    chromium_executable,
    start_server,
    stop_server,
    use_short_temp_directory,
    verify_api_clip,
)


CODE_TITLE = "原文复制烟测片段"
CODE_LANGUAGE = "text"
CODE_CONTENT = (
    "tabs:\tone\t两个\n"
    "中文第二行：你好，世界\n"
    '<div class="quote">Tom & Jerry > Alice</div>\n'
    'quoted: \'single\' and "double"\n'
    "trailing line\n"
)
CLIPBOARD_SENTINEL = "clipboard must remain unchanged after a rejected copy"


def assert_clipboard(page: Any, expected: str) -> None:
    page.wait_for_function(
        "expected => navigator.clipboard.readText().then(text => text === expected)",
        arg=expected,
        timeout=10_000,
    )
    actual = page.evaluate("navigator.clipboard.readText()")
    assert actual == expected, repr(actual)


def set_clipboard_sentinel(page: Any) -> None:
    page.evaluate(
        "value => navigator.clipboard.writeText(value)", CLIPBOARD_SENTINEL
    )


def assert_readonly_selection(page: Any, selector: str, expected: str) -> None:
    state = page.locator(selector).evaluate(
        """element => ({
          focused: document.activeElement === element,
          readOnly: element.readOnly,
          value: element.value,
          start: element.selectionStart,
          end: element.selectionEnd
        })"""
    )
    assert state["focused"] is True, state
    assert state["readOnly"] is True, state
    assert state["value"] == expected, repr(state)
    assert state["start"] == 0, state
    assert state["end"] == len(expected), state


def install_copy_failure(page: Any) -> None:
    page.evaluate(
        """() => {
          const clipboard = navigator.clipboard;
          const clipboardWriteDescriptor = clipboard
            ? Object.getOwnPropertyDescriptor(clipboard, "writeText")
            : null;
          const navigatorClipboardDescriptor =
            Object.getOwnPropertyDescriptor(navigator, "clipboard");
          const execCommandDescriptor =
            Object.getOwnPropertyDescriptor(document, "execCommand");
          window.__clipnestCopySmokeRestore = () => {
            if (clipboard) {
              if (clipboardWriteDescriptor) {
                Object.defineProperty(
                  clipboard,
                  "writeText",
                  clipboardWriteDescriptor
                );
              } else {
                delete clipboard.writeText;
              }
            } else if (navigatorClipboardDescriptor) {
              Object.defineProperty(
                navigator,
                "clipboard",
                navigatorClipboardDescriptor
              );
            } else {
              delete navigator.clipboard;
            }
            if (execCommandDescriptor) {
              Object.defineProperty(
                document,
                "execCommand",
                execCommandDescriptor
              );
            } else {
              delete document.execCommand;
            }
            delete window.__clipnestCopySmokeRestore;
          };
          if (clipboard) {
            Object.defineProperty(clipboard, "writeText", {
              configurable: true,
              writable: true,
              value: async () => {
                throw new Error("simulated clipboard rejection");
              }
            });
          } else {
            Object.defineProperty(navigator, "clipboard", {
              configurable: true,
              writable: true,
              value: {
                writeText: async () => {
                  throw new Error("simulated clipboard rejection");
                }
              }
            });
          }
          Object.defineProperty(document, "execCommand", {
            configurable: true,
            writable: true,
            value: () => false
          });
        }"""
    )
    assert page.evaluate("document.execCommand('copy')") is False


def restore_copy_failure(page: Any) -> None:
    page.evaluate(
        """() => {
          if (typeof window.__clipnestCopySmokeRestore === "function") {
            window.__clipnestCopySmokeRestore();
          }
        }"""
    )


def assert_failed_code_copy(page: Any) -> None:
    page.locator("#copyCodeButton").click()
    page.wait_for_function(
        """() => {
          const status = document.querySelector("#codeCopyStatus");
          return status && status.textContent.includes("复制失败");
        }""",
        timeout=10_000,
    )
    status = page.locator("#codeCopyStatus").inner_text()
    assert "复制失败" in status, status
    assert "代码已复制。" not in status, status
    assert page.locator("#copyCodeButton").is_enabled()
    assert "已在下方选中完整代码原文" in status, status
    assert page.locator("#codeCopyFallbackLabel").is_visible()
    assert_readonly_selection(page, "#codeCopyFallback", CODE_CONTENT)
    assert_clipboard(page, CLIPBOARD_SENTINEL)


def verify_sqlite_clip(database_path: Path, clip_id: int) -> None:
    with sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True) as connection:
        row = connection.execute(
            "SELECT source_type, title, content, language FROM clips WHERE id = ?",
            (clip_id,),
        ).fetchone()
    assert row == ("code", CODE_TITLE, CODE_CONTENT, CODE_LANGUAGE), repr(row)


def maybe_copy_optional_text_control(page: Any, expected: str) -> None:
    copy_button = page.locator("#copyTextButton")
    if copy_button.count() == 0 or not copy_button.is_visible():
        return
    copy_button.click()
    assert_clipboard(page, expected)
    status = page.locator("#textCopyStatus")
    if status.count():
        page.wait_for_function(
            """() => {
              const status = document.querySelector("#textCopyStatus");
              return status && !status.textContent.includes("失败");
            }""",
            timeout=10_000,
        )


def capture_failure(
    evidence_directory: Path,
    page: Any,
    browser_errors: list[str],
    browser_log: list[str],
) -> None:
    try:
        page.screenshot(
            path=str(evidence_directory / "浏览器失败现场.png"),
            full_page=True,
        )
    except Exception as error:
        browser_errors.append(f"截图失败：{error}")
    (evidence_directory / "browser.log").write_text(
        "\n".join([*browser_log, *browser_errors]),
        encoding="utf-8",
    )


def run_browser_smoke(base_url: str, evidence_directory: Path) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "请先按 README.md 安装项目依赖，并使用已缓存的 Chromium 浏览器。"
        ) from error

    browser_errors: list[str] = []
    browser_log: list[str] = []

    def log(message: str) -> None:
        print(message, flush=True)
        browser_log.append(message)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(chromium_executable(playwright.chromium)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = None
        page = None
        try:
            context = browser.new_context(
                permissions=["clipboard-read", "clipboard-write"]
            )
            page = context.new_page()

            def record_console(message: Any) -> None:
                if message.type == "error":
                    browser_errors.append(f"console.error: {message.text}")

            def record_page_error(error: Any) -> None:
                browser_errors.append(f"pageerror: {error}")

            def record_response(response: Any) -> None:
                if response.status >= 500:
                    browser_errors.append(f"HTTP {response.status}: {response.url}")

            page.on("console", record_console)
            page.on("pageerror", record_page_error)
            page.on("response", record_response)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")

            page.locator("#clipTitle").fill(CODE_TITLE)
            page.locator("#clipContent").fill(CODE_CONTENT)
            page.locator("#clipLanguage").fill(CODE_LANGUAGE)
            page.locator("#saveAsCode").check()
            with page.expect_response(
                lambda response: response.url.endswith("/api/clips")
                and response.request.method == "POST"
            ) as response_info:
                page.locator('#clipForm button[type="submit"]').click()
            response = response_info.value
            assert response.status == 201, (
                f"UI code save returned HTTP {response.status}: {response.text()}"
            )
            clip = response.json()
            assert isinstance(clip, dict) and isinstance(clip.get("id"), int), clip
            clip_id = clip["id"]
            verify_api_clip(
                base_url,
                clip_id,
                source_type="code",
                title=CODE_TITLE,
                content=CODE_CONTENT,
                language=CODE_LANGUAGE,
            )

            open_button = page.locator(
                f'#clipList button[data-action="open-clip"][data-id="{clip_id}"]'
            )
            open_button.wait_for(state="visible")
            open_button.click()
            page.locator("#detailDialog").wait_for(state="visible")
            page.wait_for_function(
                """clipId => {
                  const button = document.querySelector("#copyCodeButton");
                  const section = document.querySelector("#codeDetailSection");
                  return button && button.dataset.clipId === String(clipId)
                    && section && !section.hidden;
                }""",
                arg=clip_id,
            )
            preview = page.locator("#codePreview code").evaluate(
                "element => element.textContent"
            )
            assert preview == CODE_CONTENT, repr(preview)

            page.locator("#copyCodeButton").click()
            page.wait_for_function(
                '''() => document.querySelector("#codeCopyStatus").textContent
                    === "代码已复制。"''',
                timeout=10_000,
            )
            assert_clipboard(page, CODE_CONTENT)
            page.screenshot(
                path=str(evidence_directory / "详情页复制成功.png"),
                full_page=True,
            )
            log("[通过] 详情页剪贴板与完整存储正文逐字一致")
            maybe_copy_optional_text_control(page, CODE_CONTENT)

            set_clipboard_sentinel(page)
            install_copy_failure(page)
            try:
                assert_failed_code_copy(page)
                page.screenshot(
                    path=str(evidence_directory / "详情页手动复制回退.png"),
                    full_page=True,
                )
                log("[通过] 详情页剪贴板拒绝后选中完整原文，未显示复制成功")
            finally:
                restore_copy_failure(page)

            page.locator("#closeDialog").click()
            with page.expect_response(
                lambda response: response.request.method == "GET"
                and response.url.split("?", 1)[0] == f"{base_url}/api/clips"
                and "snippet_q=" in response.url
            ) as search_response_info:
                page.locator("#snippetQueryFilter").fill("你好，世界")
            search_response = search_response_info.value
            assert search_response.status == 200, (
                f"Snippet search returned HTTP {search_response.status}: "
                f"{search_response.text()}"
            )
            search_results = search_response.json()
            assert any(
                int(result["id"]) == clip_id for result in search_results
            ), search_results
            log("[通过] 正文搜索 API 返回已保存的代码片段")
            search_copy_button = page.locator(
                f'#clipList button[data-action="copy-code-snippet"][data-id="{clip_id}"]'
            )
            page.wait_for_function(
                """clipId => {
                  const list = document.querySelector("#clipList");
                  const button = list.querySelector(
                    `button[data-action="copy-code-snippet"][data-id="${clipId}"]`
                  );
                  return list.getAttribute("aria-busy") === "false"
                    && button && button.isConnected;
                }""",
                arg=clip_id,
            )
            search_copy_button.wait_for(state="visible")
            set_clipboard_sentinel(page)
            install_copy_failure(page)
            try:
                search_copy_button.click()
                page.wait_for_function(
                    """clipId => {
                      const status = document.querySelector(
                        `.clip-copy-status[data-copy-status-id=\"${clipId}\"]`
                      );
                      return status && status.textContent.includes("复制失败");
                    }""",
                    arg=clip_id,
                    timeout=10_000,
                )
                search_status = page.locator(
                    f'.clip-copy-status[data-copy-status-id="{clip_id}"]'
                )
                search_status_text = search_status.inner_text()
                assert "已在下方选中完整代码原文" in search_status_text, (
                    f"status={search_status_text!r}; fallback="
                    f"{search_status.locator('..').locator('.code-copy-fallback-label textarea').evaluate('element => ({ hidden: element.closest(\"label\").hidden, value: element.value, focused: document.activeElement === element, start: element.selectionStart, end: element.selectionEnd })')!r}"
                )
                assert page.locator("#successNotice").is_hidden()
                assert_readonly_selection(
                    page,
                    f'#clipList .clip-card:has(button[data-action="copy-code-snippet"]'
                    f'[data-id="{clip_id}"]) .code-copy-fallback-label textarea',
                    CODE_CONTENT,
                )
                assert_clipboard(page, CLIPBOARD_SENTINEL)
                page.screenshot(
                    path=str(evidence_directory / "搜索结果手动复制回退.png"),
                    full_page=True,
                )
                log("[通过] 搜索结果剪贴板拒绝后选中完整原文，未显示复制成功")
            finally:
                restore_copy_failure(page)

            search_copy_button.click()
            page.wait_for_function(
                '''() => document.querySelector("#successNotice").textContent
                    === "代码片段已复制到剪贴板。"''',
                timeout=10_000,
            )
            assert_clipboard(page, CODE_CONTENT)
            verify_api_clip(
                base_url,
                clip_id,
                source_type="code",
                title=CODE_TITLE,
                content=CODE_CONTENT,
                language=CODE_LANGUAGE,
            )
            page.screenshot(
                path=str(evidence_directory / "搜索结果复制成功.png"),
                full_page=True,
            )
            log("[通过] 正文关键词命中后复制完整原文，API 正文仍逐字不变")

            if browser_errors:
                raise AssertionError(
                    "浏览器错误：\n" + "\n".join(browser_errors)
                )
            log("[通过] 浏览器无 console.error、页面异常或 HTTP 5xx")
            (evidence_directory / "browser.log").write_text(
                "\n".join(browser_log) + "\n",
                encoding="utf-8",
            )
            return clip_id
        except BaseException:
            if page is not None:
                capture_failure(
                    evidence_directory,
                    page,
                    browser_errors,
                    browser_log,
                )
            raise
        finally:
            if context is not None:
                context.close()
            browser.close()


def main() -> None:
    use_short_temp_directory()
    evidence_directory = (
        Path(tempfile.gettempdir()) / "clipnest-snippet-plaintext-copy-evidence"
    )
    if evidence_directory.exists():
        shutil.rmtree(evidence_directory)
    evidence_directory.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="clipnest-plaintext-copy-") as directory:
        temporary_root = Path(directory)
        database_path = temporary_root / "clipnest.sqlite3"
        server = None
        try:
            server, base_url = start_server(database_path)
            clip_id = run_browser_smoke(base_url, evidence_directory)
            verify_sqlite_clip(database_path, clip_id)
            print("[通过] 临时 SQLite 中的正文、语言和代码类型均保持不变")
            print(f"原文复制烟测通过：片段编号 {clip_id}。")
            print(f"浏览器截图与运行日志：{evidence_directory}")
        finally:
            if server is not None:
                server_log = stop_server(server)
                (evidence_directory / "uvicorn.log").write_text(
                    server_log,
                    encoding="utf-8",
                )


if __name__ == "__main__":
    main()
