#!/usr/bin/env python3
"""Exercise selected-clip Markdown export through the real ClipNest UI."""

from __future__ import annotations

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


CLIPS = (
    {
        "title": "Selected [one] *draft*",
        "url": "https://docs.example.test/clip-one_(draft)?ref=smoke&v=1",
        "content": "First selected body.\nKeep **body Markdown** intact.",
    },
    {
        "title": "Selected note two",
        "url": "https://docs.example.test/clip-two?ref=smoke",
        "content": "Second selected body with `inline code`.",
    },
    {
        "title": "Unselected note three",
        "url": "https://docs.example.test/clip-three?ref=smoke",
        "content": "This unselected body must not be exported.",
    },
)
EMPTY_SELECTION_HINT = "请先勾选要导出的剪藏"


def save_clip_in_ui(page: Any, clip: dict[str, str]) -> int:
    page.locator("#clipUrl").fill(clip["url"])
    page.locator("#clipTitle").fill(clip["title"])
    page.locator("#clipContent").fill(clip["content"])
    with page.expect_response(
        lambda response: response.url.endswith("/api/clips")
        and response.request.method == "POST"
    ) as response_info:
        page.locator('#clipForm button[type="submit"]').click()

    response = response_info.value
    assert response.status == 201, (
        f"Saving {clip['title']!r} returned HTTP {response.status}: "
        f"{response.text()}"
    )
    saved_clip = response.json()
    assert isinstance(saved_clip, dict) and isinstance(saved_clip.get("id"), int), (
        saved_clip
    )
    assert saved_clip.get("title") == clip["title"], saved_clip
    assert saved_clip.get("url") == clip["url"], saved_clip
    assert saved_clip.get("content") == clip["content"], saved_clip
    clip_id = saved_clip["id"]
    page.locator(f'#clipList input[data-clip-id="{clip_id}"]').wait_for(
        state="visible"
    )
    return clip_id


def assert_markdown(markdown: str) -> None:
    assert markdown.startswith("# 收藏内容导出\n\n共 2 条内容\n"), markdown
    assert "共 2 条内容" in markdown, markdown
    first_title = "## 1. Selected note two"
    second_title = "## 2. Selected \\[one\\] \\*draft\\*"
    assert sum(line.startswith("## ") for line in markdown.splitlines()) == 2, markdown
    assert first_title in markdown, markdown
    assert second_title in markdown, markdown
    assert (
        "[https://docs\\.example\\.test/clip\\-one\\_\\(draft\\)?ref=smoke&v=1]"
        "(<https://docs.example.test/clip-one_(draft)?ref=smoke&v=1>)"
    ) in markdown, markdown
    assert (
        "[https://docs\\.example\\.test/clip\\-two?ref=smoke]"
        "(<https://docs.example.test/clip-two?ref=smoke>)"
    ) in markdown, markdown
    assert markdown.count("### 已保存正文") == 2, markdown
    first_body = "### 已保存正文\n\n" + CLIPS[1]["content"]
    second_body = "### 已保存正文\n\n" + CLIPS[0]["content"]
    assert first_body in markdown, markdown
    assert second_body in markdown, markdown
    assert "**body Markdown**" in markdown, markdown
    assert markdown.index(first_title) < markdown.index(second_title), markdown
    assert markdown.index(first_body) < markdown.index(second_body), markdown
    for key in ("title", "url", "content"):
        assert CLIPS[2][key] not in markdown, markdown


def run_browser_smoke(base_url: str, download_path: Path) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install repository requirements and "
            "provide an already-cached Chromium browser."
        ) from error

    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        browser_errors: list[str] = []
        export_requests: list[str] = []
        try:
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            page.on(
                "console",
                lambda message: browser_errors.append(
                    f"console.error: {message.text}"
                )
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on(
                "response",
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.on(
                "request",
                lambda request: export_requests.append(request.url)
                if request.url.endswith("/api/bundle-export/download")
                and request.method == "POST"
                else None,
            )

            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            page.wait_for_function(
                "() => !document.querySelector('#clipList .loading')"
            )
            clip_ids = [save_clip_in_ui(page, clip) for clip in CLIPS]
            assert len(set(clip_ids)) == 3, clip_ids

            for clip_id in clip_ids[:2]:
                page.locator(
                    f'#clipList input[data-clip-id="{clip_id}"]'
                ).check()
            status = page.locator("#bulkExportStatus")
            page.wait_for_function(
                "() => document.querySelector('#bulkExportStatus')?.textContent"
                ".includes('已选 2 条')"
            )
            assert "已选 2 条" in status.inner_text(), status.inner_text()
            assert page.locator(
                f'#clipList input[data-clip-id="{clip_ids[2]}"]'
            ).is_checked() is False
            download_button = page.locator("#downloadSelectedMarkdown")
            assert download_button.is_enabled(), "Selected Markdown download is disabled."
            page.locator(
                f'#selectedClipOrder button[data-id="{clip_ids[1]}"][data-direction="up"]'
            ).click()
            selected_order = page.locator(
                "#selectedClipOrder .selected-clip-title"
            ).all_text_contents()
            assert selected_order == [CLIPS[1]["title"], CLIPS[0]["title"]], (
                selected_order
            )

            clips_before_export = request_json(base_url, "/api/clips")
            assert isinstance(clips_before_export, list), clips_before_export
            with page.expect_response(
                lambda response: response.url.endswith(
                    "/api/bundle-export/download"
                )
                and response.request.method == "POST",
                timeout=15000,
            ) as response_info:
                with page.expect_download() as download_info:
                    download_button.click()
            response = response_info.value
            assert response.status == 200, (
                f"Markdown export returned HTTP {response.status}: {response.url}"
            )
            content_type = response.header_value("content-type") or ""
            assert content_type.startswith("text/markdown"), content_type
            disposition = response.header_value("content-disposition") or ""
            assert "attachment" in disposition.lower(), disposition
            response_bytes = response.body()
            markdown = response_bytes.decode("utf-8")
            assert_markdown(markdown)

            download = download_info.value
            assert download.suggested_filename == "收藏导出.md", (
                download.suggested_filename
            )
            download.save_as(download_path)
            assert download_path.is_file(), download_path
            assert download_path.read_bytes() == response_bytes
            clips_after_export = request_json(base_url, "/api/clips")
            assert clips_after_export == clips_before_export, (
                "Markdown export mutated the clips table."
            )

            assert len(export_requests) == 1, export_requests
            page.locator("#clearExportSelection").click()
            page.wait_for_function(
                "() => document.querySelectorAll('#clipList input[data-clip-id]:checked').length === 0"
            )
            assert EMPTY_SELECTION_HINT in status.inner_text(), status.inner_text()
            assert download_button.is_disabled(), (
                "Markdown download should be disabled with an empty selection."
            )
            assert len(export_requests) == 1, (
                "An empty selection unexpectedly requested another export: "
                f"{export_requests}"
            )
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            return len(clip_ids)
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-collection-export-") as directory:
        workspace = Path(directory)
        database_path = workspace / "clipnest.sqlite3"
        download_path = workspace / "收藏导出.md"
        server, base_url = start_server(database_path)
        try:
            clip_count = run_browser_smoke(base_url, download_path)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

    print(
        "Selected-clip Markdown export smoke passed: "
        f"{clip_count} clips created, selected content downloaded without "
        "mutation, and empty selection made no export request."
    )


if __name__ == "__main__":
    main()
