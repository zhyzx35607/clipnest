#!/usr/bin/env python3
"""Exercise collection Markdown download through the real ClipNest UI."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from smoke_code_snippet_preview import (
    chromium_executable,
    request_json,
    start_server,
    stop_server,
)


COLLECTION_NAME = "收藏集 Markdown 导出烟测"
EMPTY_COLLECTION_NAME = "空 Markdown 导出烟测"
CLIP_TITLE = "Markdown 导出烟测正文"
CLIP_CONTENT = "第一行：下载内容应保持完整。\n第二行正文也应保留。"
CLIP_TAGS = ["导出验收", "中文标签"]
EMPTY_MESSAGE = "当前收藏集为空，暂无可下载的 Markdown 内容。"


def list_collection_clips(base_url: str, collection_id: int) -> list[dict[str, Any]]:
    query = urlencode({"collection": collection_id})
    clips = request_json(base_url, f"/api/clips?{query}")
    assert isinstance(clips, list), clips
    return clips


def collection_snapshot(base_url: str, collection_id: int) -> dict[str, Any]:
    collections = request_json(base_url, "/api/collections")
    assert isinstance(collections, list), collections
    collection = next(
        (
            item
            for item in collections
            if isinstance(item, dict) and item.get("id") == collection_id
        ),
        None,
    )
    assert collection is not None, f"Collection {collection_id} was not listed."
    return collection


def create_collection_in_ui(page: Any, name: str) -> int:
    page.locator("#collectionName").fill(name)
    with page.expect_response(
        lambda response: response.url.endswith("/api/collections")
        and response.request.method == "POST"
    ) as response_info:
        page.locator('#collectionForm button[type="submit"]').click()
    response = response_info.value
    assert response.status == 201, (
        f"Creating collection {name!r} returned HTTP {response.status}: "
        f"{response.text()}"
    )
    collection = response.json()
    assert isinstance(collection, dict) and isinstance(collection.get("id"), int), (
        collection
    )
    page.locator("#exportCollectionMarkdown").wait_for(state="visible")
    page.wait_for_function(
        "expected => document.querySelector('#pageTitle')?.textContent.trim() === expected",
        arg=name,
    )
    return collection["id"]


def create_clip_in_ui(page: Any, collection_id: int) -> int:
    page.locator("#clipTitle").fill(CLIP_TITLE)
    page.locator("#clipContent").fill(CLIP_CONTENT)
    page.locator("#clipTags").fill(", ".join(CLIP_TAGS))
    with page.expect_response(
        lambda response: response.url.endswith("/api/clips")
        and response.request.method == "POST"
    ) as clip_response_info:
        with page.expect_response(
            lambda response: f"/api/collections/{collection_id}/clips/"
            in response.url
            and response.request.method == "PUT"
        ) as membership_response_info:
            page.locator('#clipForm button[type="submit"]').click()

    clip_response = clip_response_info.value
    assert clip_response.status == 201, (
        f"Saving the UI clip returned HTTP {clip_response.status}: "
        f"{clip_response.text()}"
    )
    clip = clip_response.json()
    assert isinstance(clip, dict) and isinstance(clip.get("id"), int), clip
    membership_response = membership_response_info.value
    assert membership_response.status == 200, (
        f"Adding clip to collection returned HTTP {membership_response.status}: "
        f"{membership_response.text()}"
    )
    return clip["id"]


def run_browser_smoke(base_url: str, download_directory: Path) -> tuple[int, int]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        browser_errors: list[str] = []
        collection_markdown_responses: list[int] = []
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
            page.on(
                "pageerror",
                lambda error: browser_errors.append(f"pageerror: {error}"),
            )
            page.on(
                "response",
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.on(
                "response",
                lambda response: collection_markdown_responses.append(
                    response.status
                )
                if "/api/collections/" in response.url
                and response.url.endswith("/markdown")
                else None,
            )

            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            collection_id = create_collection_in_ui(page, COLLECTION_NAME)
            clip_id = create_clip_in_ui(page, collection_id)

            clips_before = list_collection_clips(base_url, collection_id)
            assert [clip.get("id") for clip in clips_before] == [clip_id], clips_before
            collection_before = collection_snapshot(base_url, collection_id)
            assert collection_before.get("clip_count") == 1, collection_before

            with page.expect_download() as download_info:
                page.locator("#exportCollectionMarkdown").click()
            download = download_info.value
            expected_filename = f"{COLLECTION_NAME}.md"
            assert download.suggested_filename == expected_filename, (
                download.suggested_filename
            )
            download_path = download_directory / expected_filename
            download.save_as(download_path)
            markdown = download_path.read_text(encoding="utf-8")
            for expected in (CLIP_TITLE, *CLIP_TAGS, *CLIP_CONTENT.splitlines()):
                assert expected in markdown, (
                    f"Markdown export did not contain {expected!r}:\n{markdown}"
                )

            page.locator("#successNotice").wait_for(state="visible")
            assert expected_filename in page.locator("#successNotice").inner_text()
            assert collection_markdown_responses == [200], (
                collection_markdown_responses
            )

            clips_after = list_collection_clips(base_url, collection_id)
            collection_after = collection_snapshot(base_url, collection_id)
            assert clips_after == clips_before, (
                "Collection clip data changed during Markdown export."
            )
            assert collection_after == collection_before, (
                "Collection metadata changed during Markdown export."
            )

            empty_collection_id = create_collection_in_ui(
                page, EMPTY_COLLECTION_NAME
            )
            empty_collection = collection_snapshot(base_url, empty_collection_id)
            assert empty_collection.get("clip_count") == 0, empty_collection
            assert list_collection_clips(base_url, empty_collection_id) == []
            page.locator("#exportCollectionMarkdown").click()
            page.locator("#notice").wait_for(state="visible")
            assert page.locator("#notice").inner_text().strip() == EMPTY_MESSAGE
            assert collection_markdown_responses == [200], (
                "Empty collection should show a UI message without requesting "
                f"an export: {collection_markdown_responses}"
            )

            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            context.close()
            return collection_id, empty_collection_id
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-collection-markdown-") as directory:
        workspace = Path(directory)
        database_path = workspace / "clipnest.sqlite3"
        download_directory = workspace / "downloads"
        download_directory.mkdir()
        server, base_url = start_server(database_path)
        try:
            collection_id, empty_collection_id = run_browser_smoke(
                base_url, download_directory
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

    print(
        "Collection Markdown export smoke passed: collection "
        f"{collection_id} downloaded without mutation and empty collection "
        f"{empty_collection_id} showed its no-content notice."
    )


if __name__ == "__main__":
    main()
