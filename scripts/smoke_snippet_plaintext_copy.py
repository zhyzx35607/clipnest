#!/usr/bin/env python3
"""Exercise exact plaintext clipboard copying and failure recovery in ClipNest."""

from __future__ import annotations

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


CODE_TITLE = "Plaintext copy smoke snippet"
CODE_LANGUAGE = "text"
CODE_CONTENT = (
    "tabs:\tone\t两个\n"
    "中文第二行：你好，世界\n"
    '<div class="quote">Tom & Jerry > Alice</div>\n'
    'quoted: \'single\' and "double"\n'
    "trailing line\n"
)


def assert_clipboard(page: Any, expected: str) -> None:
    page.wait_for_function(
        "expected => navigator.clipboard.readText().then(text => text === expected)",
        arg=expected,
        timeout=10_000,
    )
    actual = page.evaluate("navigator.clipboard.readText()")
    assert actual == expected, repr(actual)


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


def assert_readonly_fallback_selection(page: Any) -> None:
    copy_button = page.locator("#copyCodeFilledButton")
    if copy_button.count() == 0 or not copy_button.is_visible():
        return
    assert copy_button.is_enabled(), "The exposed filled-result copy button is disabled."
    copy_button.click()
    page.wait_for_function(
        """() => {
          const status = document.querySelector("#codeDetailFilledCopyStatus");
          return status && status.textContent.includes("无法自动复制");
        }""",
        timeout=10_000,
    )
    selection = page.evaluate(
        """() => {
          const result = document.querySelector("#codeDetailFilledResult");
          return {
            focused: document.activeElement === result,
            start: result ? result.selectionStart : null,
            end: result ? result.selectionEnd : null,
            length: result ? result.value.length : null
          };
        }"""
    )
    assert selection["focused"], selection
    assert selection["start"] == 0, selection
    assert selection["end"] == selection["length"], selection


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


def capture_failure(evidence_directory: Path, page: Any, browser_errors: list[str]) -> None:
    evidence_directory.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(
            path=str(evidence_directory / "failure.png"),
            full_page=True,
        )
    except Exception as error:
        browser_errors.append(f"screenshot failure: {error}")
    (evidence_directory / "browser.log").write_text(
        "\n".join(browser_errors),
        encoding="utf-8",
    )


def run_browser_smoke(base_url: str, evidence_directory: Path) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    browser_errors: list[str] = []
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
            maybe_copy_optional_text_control(page, CODE_CONTENT)

            install_copy_failure(page)
            try:
                assert_failed_code_copy(page)
                assert_readonly_fallback_selection(page)
            finally:
                restore_copy_failure(page)

            page.locator("#closeDialog").click()
            page.locator("#queryFilter").fill(CODE_TITLE)
            search_copy_button = page.locator(
                f'#clipList button[data-action="copy-code-snippet"][data-id="{clip_id}"]'
            )
            search_copy_button.wait_for(state="visible")
            search_copy_button.click()
            page.wait_for_function(
                '''() => document.querySelector("#successNotice").textContent
                    === "代码片段已复制到剪贴板。"''',
                timeout=10_000,
            )
            assert_clipboard(page, CODE_CONTENT)

            if browser_errors:
                raise AssertionError(
                    "Browser errors detected:\n" + "\n".join(browser_errors)
                )
            return clip_id
        except BaseException:
            if page is not None:
                capture_failure(evidence_directory, page, browser_errors)
            raise
        finally:
            if context is not None:
                context.close()
            browser.close()


def main() -> None:
    use_short_temp_directory()
    with tempfile.TemporaryDirectory(prefix="clipnest-plaintext-copy-") as directory:
        temporary_root = Path(directory)
        evidence_directory = temporary_root / "plain-text-copy"
        evidence_directory.mkdir()
        database_path = temporary_root / "clipnest.sqlite3"
        server = None
        try:
            server, base_url = start_server(database_path)
            clip_id = run_browser_smoke(base_url, evidence_directory)
            print(f"Plaintext copy smoke passed: clip {clip_id}.")
        finally:
            if server is not None:
                server_log = stop_server(server)
                (evidence_directory / "uvicorn.log").write_text(
                    server_log,
                    encoding="utf-8",
                )


if __name__ == "__main__":
    main()
