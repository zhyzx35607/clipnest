#!/usr/bin/env python3
"""Exercise snippet-variable filling against a real ClipNest service."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from smoke_code_snippet_preview import (
    chromium_executable,
    request_json,
    start_server,
    stop_server,
)


CODE_TITLE = "Snippet variables smoke code"
DUPLICATE_TITLE = "Snippet variables smoke duplicate"
TEXT_TITLE = "Snippet variables smoke text"
CODE_CONTENT = 'def greet():\n    return "你好，{{姓名}} / {{项目}} / {{姓名}}"\n'
EDITED_CONTENT = 'def greet():\n    return "edited history content"\n'
TEXT_CONTENT = "纯文本：{{姓名}} / {{姓名}}"
FILLED_CODE = 'def greet():\n    return "你好，林青 / ClipNest / 林青"\n'
UNFILLED_CODE = 'def greet():\n    return "你好， /  / "\n'
FILLED_TEXT = "纯文本：林青 / 林青"
SCREENSHOT_DIR = Path(".smoke-temp/snippet-variables")


def use_short_temp_directory() -> None:
    """Keep Chromium's profile/socket paths short in deep CI workspaces."""
    os.environ["TMPDIR"] = "/tmp"
    tempfile.tempdir = "/tmp"


def log(message: str) -> None:
    print(f"[通过] {message}")


def screenshot(page: Any, name: str) -> None:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOT_DIR / name
    page.screenshot(path=str(path), full_page=True)
    print(f"[截图] {path}")


def create_clip(base_url: str, title: str, content: str, source_type: str) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "content": content,
            "source_type": source_type,
            "language": "python" if source_type == "code" else None,
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    return int(created["id"])


def open_clip(page: Any, clip_id: int) -> None:
    button = page.locator(
        f'#clipList button[data-action="open-clip"][data-id="{clip_id}"]'
    )
    button.wait_for(state="visible")
    button.click()
    page.locator("#detailDialog").wait_for(state="visible")
    page.wait_for_function(
        "clipId => document.querySelector('#copyCodeButton').dataset.clipId === String(clipId)",
        arg=clip_id,
    )


def assert_code_detail_fill_cleared(page: Any) -> None:
    assert page.locator("#codeDetailFillSection").is_hidden()
    assert page.locator(
        "#codeDetailFields textarea[data-code-detail-field]"
    ).count() == 0
    assert page.locator("#codeDetailFieldStatus").text_content() == ""
    assert page.locator("#codeDetailFilledResult").input_value() == ""
    copy_button = page.locator("#copyCodeFilledButton")
    assert copy_button.is_disabled()
    assert copy_button.get_attribute("data-clip-id") == ""
    assert page.locator("#codeDetailFilledCopyStatus").text_content() == ""


def run_browser_smoke(base_url: str, code_id: int, duplicate_id: int, text_id: int) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("Python Playwright is required for this smoke test") from error

    before_code = request_json(base_url, f"/api/clips/{code_id}")
    before_versions = request_json(base_url, f"/api/clips/{code_id}/versions")
    before_text = request_json(base_url, f"/api/clips/{text_id}")
    before_text_versions = request_json(base_url, f"/api/clips/{text_id}/versions")

    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        browser_errors: list[str] = []
        try:
            context = browser.new_context(
                permissions=["clipboard-read", "clipboard-write"]
            )
            page = context.new_page()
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
            page.locator("#clipForm").wait_for(state="visible")
            open_clip(page, code_id)
            assert page.locator("#codePreview code").text_content() == CODE_CONTENT
            screenshot(page, "01-code-detail.png")
            log("原有详情页显示代码正文和变量填写区")

            page.locator("#copyCodeButton").click()
            page.wait_for_function(
                "document.querySelector('#codeCopyStatus').textContent === '代码已复制。'"
            )
            assert page.evaluate("navigator.clipboard.readText()") == CODE_CONTENT
            log("正文复制成功，剪贴板内容与原文一致")

            assert page.locator('textarea[data-code-detail-field="姓名"]').count() == 1
            assert page.locator('textarea[data-code-detail-field="项目"]').count() == 1
            page.locator('textarea[data-code-detail-field="姓名"]').fill("林青")
            status = page.locator("#codeDetailFieldStatus")
            assert "项目" in status.text_content()
            assert page.locator("#copyCodeFilledButton").is_disabled()
            screenshot(page, "02-missing-field.png")
            log("待填项提示姓名已填、项目未填，复制按钮保持禁用")

            page.locator('textarea[data-code-detail-field="项目"]').fill("ClipNest")
            assert page.locator("#codeDetailFilledResult").input_value() == FILLED_CODE
            page.locator("#copyCodeFilledButton").click()
            page.wait_for_function(
                "document.querySelector('#codeDetailFilledCopyStatus').textContent === '填充结果已复制。'"
            )
            assert page.evaluate("navigator.clipboard.readText()") == FILLED_CODE
            screenshot(page, "03-filled-result.png")
            log("同名变量同步替换，填充结果复制成功")

            after_fill_code = request_json(base_url, f"/api/clips/{code_id}")
            after_fill_versions = request_json(base_url, f"/api/clips/{code_id}/versions")
            assert after_fill_code.get("content") == before_code.get("content") == CODE_CONTENT
            assert after_fill_versions == before_versions
            log("填写变量未写回原文，历史版本也保持不变")

            page.evaluate(
                "Object.defineProperty(navigator, 'clipboard', "
                "{configurable: true, value: undefined})"
            )
            page.locator("#copyCodeFilledButton").click()
            page.wait_for_function(
                "document.querySelector('#codeDetailFilledCopyStatus').textContent.includes('无法自动复制')"
            )
            selection = page.evaluate(
                """() => {
                    const result = document.querySelector('#codeDetailFilledResult');
                    return document.activeElement === result
                        && result.selectionStart === 0
                        && result.selectionEnd === result.value.length;
                }"""
            )
            assert selection is True
            screenshot(page, "04-manual-copy-selection.png")
            log("剪贴板不可用时自动选中结果并提示手动复制")

            page.locator("#detailContentEditor").fill(EDITED_CONTENT)
            with page.expect_response(
                lambda response: response.url.endswith(f"/api/clips/{code_id}")
                and response.request.method == "PATCH"
            ) as edit_response_info:
                page.locator("#saveClipContent").click()
            assert edit_response_info.value.status == 200
            page.wait_for_function(
                "expected => document.querySelector('#detailContentEditor').value === expected",
                arg=EDITED_CONTENT,
            )
            versions = request_json(base_url, f"/api/clips/{code_id}/versions")
            original_version = next(
                (item for item in versions if item.get("content") == CODE_CONTENT), None
            )
            assert original_version is not None, versions
            version_id = int(original_version["id"])
            page.locator(f'.code-history-item[data-version-id="{version_id}"]').click()
            page.locator("#codeHistorySelection").wait_for(state="visible")
            assert page.locator("#codeHistorySelectedContent").text_content() == CODE_CONTENT
            screenshot(page, "05-history-view.png")
            log("版本历史可查看原始代码内容")

            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response(
                lambda response: response.url.endswith(
                    f"/api/clips/{code_id}/versions/{version_id}/restore"
                )
                and response.request.method == "POST"
            ) as restore_response_info:
                page.locator("#restoreCodeVersion").click()
            assert restore_response_info.value.status == 200
            page.wait_for_function(
                "expected => document.querySelector('#detailContentEditor').value === expected",
                arg=CODE_CONTENT,
            )
            assert page.locator("#codePreview code").text_content() == CODE_CONTENT
            assert page.locator('textarea[data-code-detail-field="姓名"]').input_value() == ""
            assert page.locator('textarea[data-code-detail-field="项目"]').input_value() == ""
            assert page.locator("#codeDetailFilledResult").input_value() == UNFILLED_CODE
            assert page.locator("#copyCodeFilledButton").is_disabled()
            assert "姓名" in page.locator("#codeDetailFieldStatus").text_content()
            assert "项目" in page.locator("#codeDetailFieldStatus").text_content()
            restored_versions = request_json(base_url, f"/api/clips/{code_id}/versions")
            assert all(
                "林青" not in str(item.get("content", ""))
                and "ClipNest" not in str(item.get("content", ""))
                for item in restored_versions
            ), restored_versions
            screenshot(page, "06-history-restored.png")
            log("历史版本恢复会清除旧变量值，历史记录不含填充值")

            page.locator("#closeDialog").click()
            page.locator("#detailDialog").wait_for(state="hidden")
            assert_code_detail_fill_cleared(page)
            open_clip(page, text_id)
            page.locator('textarea[data-code-detail-field="姓名"]').fill("林青")
            assert page.locator("#codeDetailFilledResult").input_value() == FILLED_TEXT
            assert (
                request_json(base_url, f"/api/clips/{text_id}").get("content")
                == before_text.get("content")
                == TEXT_CONTENT
            )
            assert request_json(base_url, f"/api/clips/{text_id}/versions") == before_text_versions
            screenshot(page, "07-plain-text.png")
            log("纯文本片段也支持变量替换，服务端正文和历史不变")

            page.locator('textarea[data-code-detail-field="姓名"]').fill("暂存值")
            page.locator("#closeDialog").click()
            page.locator("#detailDialog").wait_for(state="hidden")
            assert_code_detail_fill_cleared(page)
            open_clip(page, text_id)
            assert page.locator('textarea[data-code-detail-field="姓名"]').input_value() == ""
            assert (
                request_json(base_url, f"/api/clips/{text_id}").get("content")
                == before_text.get("content")
                == TEXT_CONTENT
            )
            assert request_json(base_url, f"/api/clips/{text_id}/versions") == before_text_versions
            log("离开详情页后变量值已清空")

            page.locator("#closeDialog").click()
            page.locator("#detailDialog").wait_for(state="hidden")
            open_clip(page, code_id)
            page.locator('textarea[data-code-detail-field="姓名"]').fill("暂存值")
            page.locator("#findSimilarClipsButton").click()
            duplicate_button = page.locator(
                f'#similarClipsList button[data-action="open-similar-clip"][data-id="{duplicate_id}"]'
            )
            duplicate_button.wait_for(state="visible")
            duplicate_button.click()
            page.wait_for_function(
                "clipId => document.querySelector('#copyCodeButton').dataset.clipId === String(clipId)",
                arg=duplicate_id,
            )
            page.locator('textarea[data-code-detail-field="姓名"]').wait_for(state="visible")
            assert page.locator('textarea[data-code-detail-field="姓名"]').input_value() == ""
            assert page.locator('textarea[data-code-detail-field="项目"]').input_value() == ""
            assert page.locator("#codeDetailFilledResult").input_value() == UNFILLED_CODE
            assert page.locator("#copyCodeFilledButton").is_disabled()
            assert page.locator("#codeDetailFilledCopyStatus").text_content() == ""
            screenshot(page, "08-switch-clears-values.png")
            log("切换到另一片段后变量值未被保留")

            assert not browser_errors, "浏览器错误：\n" + "\n".join(browser_errors)
        finally:
            browser.close()


def main() -> None:
    use_short_temp_directory()
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clipnest-snippet-variables-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            code_id = create_clip(base_url, CODE_TITLE, CODE_CONTENT, "code")
            duplicate_id = create_clip(base_url, DUPLICATE_TITLE, CODE_CONTENT, "code")
            text_id = create_clip(base_url, TEXT_TITLE, TEXT_CONTENT, "text")
            log("真实 ClipNest 服务已创建代码、重复代码和纯文本片段")
            run_browser_smoke(base_url, code_id, duplicate_id, text_id)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)
    print(f"变量填充 Playwright 烟测通过；截图已保存到 {SCREENSHOT_DIR}")


if __name__ == "__main__":
    main()
