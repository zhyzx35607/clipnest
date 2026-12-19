#!/usr/bin/env python3
"""Exercise filtered Markdown export through the real ClipNest UI."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from smoke_code_snippet_preview import (
    chromium_executable,
    start_server,
    stop_server,
)


SEARCH_TERM = "CLIP-MD-SMOKE"
NO_MATCH_TERM = "NO-SUCH-CLIP-MARKDOWN-SMOKE"
EXPORT_BUTTON = "#downloadFilteredMarkdown"
EMPTY_FILTER_STATUS = "当前筛选结果为空，暂无可导出的 Markdown。"
CLIPS = (
    {
        "title": f"中文计划 [一] *终稿* {SEARCH_TERM}",
        "url": "https://docs.example.test/clip-md-primary?ref=smoke&v=1",
        "content": f"正文一：{SEARCH_TERM}\n第二行保留 **Markdown**。",
    },
    {
        "title": "第二条 Markdown 收藏",
        "url": "https://docs.example.test/clip-md-secondary",
        "content": f"Second saved body contains {SEARCH_TERM}.",
    },
    {
        "title": "不匹配的收藏",
        "url": "https://other.example.test/unrelated",
        "content": "Unrelated body.",
    },
)


def snapshot_clips(database_path: Path) -> tuple[tuple[Any, ...], ...]:
    with sqlite3.connect(database_path) as connection:
        return tuple(
            tuple(row)
            for row in connection.execute("SELECT * FROM clips ORDER BY id")
        )


def markdown_text(value: str) -> str:
    normalized = value.replace("\r", " ").replace("\n", " ")
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>])", r"\\\1", normalized)


def request_bytes(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> bytes:
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=15) as response:
            return response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} 返回 HTTP {error.code}: {details}"
        ) from error


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    return json.loads(
        request_bytes(base_url, path, method=method, payload=payload).decode("utf-8")
    )


def create_clip(
    base_url: str, title: str, url: str, content: str
) -> dict[str, Any]:
    response = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "url": url,
            "content": content,
            "source_type": "link",
        },
    )
    assert isinstance(response, dict) and isinstance(response.get("id"), int), response
    return response


def list_clips(base_url: str, **params: str) -> list[dict[str, Any]]:
    query = urlencode(params)
    response = request_json(
        base_url, f"/api/clips?{query}" if query else "/api/clips"
    )
    assert isinstance(response, list), response
    return response


def download_markdown(base_url: str, clip_ids: list[int]) -> bytes:
    body = json.dumps(
        {"clip_ids": clip_ids, "format": "markdown"}, ensure_ascii=False
    ).encode("utf-8")
    request = Request(
        f"{base_url}/api/bundle-export/download",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=15) as response:
        assert response.status == 200, response.status
        assert response.headers.get_content_type() == "text/markdown", response.headers
        assert "attachment" in response.headers.get("Content-Disposition", ""), (
            response.headers
        )
        return response.read()


def assert_empty_export_rejected(base_url: str) -> None:
    request = Request(
        f"{base_url}/api/bundle-export/download",
        data=json.dumps(
            {"clip_ids": [], "format": "markdown"}, ensure_ascii=False
        ).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            raise AssertionError(f"空结果导出应失败，实际返回 HTTP {response.status}")
    except HTTPError as error:
        details = json.loads(error.read().decode("utf-8"))
        assert error.code == 422, details
        assert details.get("detail") == "请至少选择一条收藏内容", details


def verify_api_export(
    base_url: str, database_path: Path, directory: Path
) -> None:
    primary = create_clip(
        base_url,
        "中文计划 [一] *终稿*",
        "https://docs.example.test/clip-md-primary?ref=smoke&v=1",
        f"正文一：{SEARCH_TERM}\n第二行保留 **Markdown**。",
    )
    secondary = create_clip(
        base_url,
        "第二条 Markdown 收藏",
        "https://docs.example.test/clip-md-secondary",
        f"Second saved body contains {SEARCH_TERM}.",
    )
    archived = create_clip(
        base_url,
        "已归档 CLIP-MD-SMOKE",
        "https://docs.example.test/clip-md-archived",
        "Archived body should not be exported.",
    )
    unrelated = create_clip(
        base_url,
        "不匹配的收藏",
        "https://other.example.test/unrelated",
        "Unrelated body.",
    )
    archive_response = request_json(
        base_url,
        "/api/clips/archive",
        method="POST",
        payload={"clip_ids": [archived["id"]], "archived": True},
    )
    assert archive_response.get("success_count") == 1, archive_response

    all_matches = list_clips(base_url, q=SEARCH_TERM, archived="all")
    assert {clip["id"] for clip in all_matches} == {
        primary["id"],
        secondary["id"],
        archived["id"],
    }, all_matches
    active_matches = list_clips(base_url, q=SEARCH_TERM, archived="unarchived")
    assert {clip["id"] for clip in active_matches} == {
        primary["id"],
        secondary["id"],
    }, active_matches
    archived_matches = list_clips(base_url, q=SEARCH_TERM, archived="archived")
    assert [clip["id"] for clip in archived_matches] == [archived["id"]], (
        archived_matches
    )

    empty_matches = list_clips(
        base_url, q="NO-SUCH-CLIP-MARKDOWN-SMOKE", archived="all"
    )
    assert empty_matches == [], empty_matches
    cleared_matches = list_clips(base_url, archived="all")
    assert {clip["id"] for clip in cleared_matches} == {
        primary["id"],
        secondary["id"],
        archived["id"],
        unrelated["id"],
    }, cleared_matches
    assert len(cleared_matches) == 4

    before_clips = list_clips(base_url, archived="all")
    before_database = snapshot_clips(database_path)
    assert_empty_export_rejected(base_url)
    downloaded = download_markdown(base_url, [clip["id"] for clip in active_matches])
    downloaded_path = directory / "selected-clips.md"
    downloaded_path.write_bytes(downloaded)
    markdown = downloaded_path.read_text(encoding="utf-8")
    assert markdown.encode("utf-8") == downloaded
    assert "共 2 条内容" in markdown

    for position, clip in enumerate(active_matches, start=1):
        assert f"## {position}. {markdown_text(clip['title'])}" in markdown, clip
        assert f"- 创建时间：{markdown_text(clip['created_at'])}" in markdown, clip
        assert (
            f"- 来源：[{markdown_text(clip['url'])}](<{clip['url']}>)" in markdown
        ), clip
        assert f"### 已保存正文\n\n{clip['content']}" in markdown, clip

    for excluded in (
        "已归档 CLIP-MD-SMOKE",
        "Archived body should not be exported.",
        "不匹配的收藏",
        "Unrelated body.",
    ):
        assert excluded not in markdown, excluded

    assert list_clips(base_url, archived="all") == before_clips
    assert snapshot_clips(database_path) == before_database


def save_clip_in_ui(page: Any, clip: dict[str, str]) -> dict[str, Any]:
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
    page.locator(
        f'#clipList input[data-clip-id="{saved_clip["id"]}"]'
    ).wait_for(state="visible")
    return saved_clip


def assert_markdown(markdown: str, ordered_clips: list[dict[str, Any]]) -> None:
    assert markdown.startswith(
        f"# 收藏内容导出\n\n共 {len(ordered_clips)} 条内容\n"
    ), markdown
    assert sum(line.startswith("## ") for line in markdown.splitlines()) == len(
        ordered_clips
    ), markdown
    for position, clip in enumerate(ordered_clips, start=1):
        assert f"## {position}. {markdown_text(clip['title'])}" in markdown, clip
        assert (
            f"- 创建时间：{markdown_text(clip['created_at'])}" in markdown
        ), clip
        assert (
            f"- 来源：[{markdown_text(clip['url'])}](<{clip['url']}>)" in markdown
        ), clip
        assert f"### 已保存正文\n\n{clip['content']}" in markdown, clip

    excluded_clip = next(clip for clip in CLIPS if clip["title"] == "不匹配的收藏")
    for excluded in (
        excluded_clip["title"],
        excluded_clip["url"],
        excluded_clip["content"],
    ):
        assert excluded not in markdown, excluded


def run_browser_smoke(
    base_url: str, database_path: Path, download_directory: Path
) -> int:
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
            saved_clips = [save_clip_in_ui(page, clip) for clip in CLIPS]
            assert len({clip["id"] for clip in saved_clips}) == len(CLIPS), saved_clips
            clips_by_id = {clip["id"]: clip for clip in saved_clips}

            page.locator("#queryFilter").fill(SEARCH_TERM)
            page.wait_for_function(
                "expected => document.querySelector('#resultCount')?.textContent.trim() === expected",
                arg="找到 2 条剪藏",
            )
            visible_ids = page.locator(
                '#clipList input[data-clip-id]'
            ).evaluate_all(
                "elements => elements.map(element => Number(element.dataset.clipId))"
            )
            assert set(visible_ids) == {
                clip["id"] for clip in saved_clips[:2]
            }, visible_ids

            export_button = page.locator(EXPORT_BUTTON)
            assert export_button.count() == 1, (
                f"Expected filtered Markdown button {EXPORT_BUTTON}."
            )
            assert export_button.is_enabled(), "Filtered Markdown export is disabled."
            assert "当前筛选结果共 2 条剪藏" in page.locator(
                "#filteredMarkdownExportStatus"
            ).inner_text()

            clips_before_export = snapshot_clips(database_path)
            with page.expect_response(
                lambda response: response.url.endswith(
                    "/api/bundle-export/download"
                )
                and response.request.method == "POST",
                timeout=15000,
            ) as response_info:
                with page.expect_download() as download_info:
                    export_button.click()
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
            ordered_clips = [clips_by_id[clip_id] for clip_id in visible_ids]
            assert_markdown(markdown, ordered_clips)

            download = download_info.value
            assert download.suggested_filename == "收藏导出.md", (
                download.suggested_filename
            )
            download_path = download_directory / download.suggested_filename
            download.save_as(download_path)
            assert download_path.is_file(), download_path
            assert download_path.read_bytes() == response_bytes
            assert snapshot_clips(database_path) == clips_before_export, (
                "Markdown export mutated the clips table."
            )
            assert len(export_requests) == 1, export_requests

            page.locator("#queryFilter").fill(NO_MATCH_TERM)
            page.wait_for_function(
                "expected => document.querySelector('#resultCount')?.textContent.trim() === expected",
                arg="找到 0 条剪藏",
            )
            assert page.locator(EXPORT_BUTTON).is_disabled(), (
                "Filtered Markdown export should be disabled for an empty result."
            )
            status = page.locator("#filteredMarkdownExportStatus").inner_text()
            assert EMPTY_FILTER_STATUS in status, status
            page.locator(EXPORT_BUTTON).evaluate("button => button.click()")
            page.wait_for_timeout(100)
            assert len(export_requests) == 1, (
                "An empty filtered result unexpectedly requested another export: "
                f"{export_requests}"
            )
            assert snapshot_clips(database_path) == clips_before_export, (
                "Filtering or export changed the clips table."
            )
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            context.close()
            return len(saved_clips)
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-clip-markdown-") as directory:
        workspace = Path(directory)
        api_workspace = workspace / "api"
        api_workspace.mkdir()
        api_database_path = api_workspace / "clipnest.sqlite3"
        server, api_base_url = start_server(api_database_path)
        try:
            verify_api_export(api_base_url, api_database_path, api_workspace)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest API server output:\n{details}", file=sys.stderr)

        ui_workspace = workspace / "ui"
        ui_workspace.mkdir()
        database_path = ui_workspace / "clipnest.sqlite3"
        download_directory = ui_workspace / "downloads"
        download_directory.mkdir()
        server, base_url = start_server(database_path)
        try:
            clip_count = run_browser_smoke(
                base_url, database_path, download_directory
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

    print(
        "ClipNest API 与筛选 Markdown 导出烟测通过："
        f"已创建 {clip_count} 条剪藏，筛选内容下载成功且数据未被修改；"
        "既有归档筛选及空导出 API 契约通过，UI 空结果未发起导出请求。"
    )


if __name__ == "__main__":
    main()
