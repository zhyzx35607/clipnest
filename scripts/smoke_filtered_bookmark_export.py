#!/usr/bin/env python3
"""通过真实浏览器验证筛选收藏书签 HTML 导出与导入。"""

from __future__ import annotations

import argparse
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from smoke_bookmark_html_export import parse_bookmarks
from smoke_code_snippet_preview import (
    chromium_executable,
    request_json,
    start_server,
    stop_server,
)


COLLECTION_NAME = "筛选导出 & Round Trip"
FILTER_TAGS = ("精读", "计划")
EXPECTED_BOOKMARKS = (
    (
        "研究 <猫 & ‘书签’>",
        "https://research.example.test/中文/猫?topic=书签&part=1",
    ),
    (
        "研究路线：第二条",
        "https://research.example.test/研究/第二条",
    ),
)
UNMATCHED_BOOKMARK = (
    "不应导出：《临时》",
    "https://research.example.test/other-tag",
)


def sqlite_value(value: object) -> tuple[str, object]:
    if isinstance(value, bytes):
        return "blob", value.hex()
    return type(value).__name__, value


def snapshot_database(database_path: Path) -> dict[str, tuple[tuple[tuple[str, object], ...], ...]]:
    database_uri = f"{database_path.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(database_uri, uri=True) as connection:
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        snapshot: dict[str, tuple[tuple[tuple[str, object], ...], ...]] = {}
        for table_name in table_names:
            quoted_table_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_table_name}"').fetchall()
            snapshot[table_name] = tuple(
                sorted(
                    (tuple(sqlite_value(value) for value in row) for row in rows),
                    key=repr,
                )
            )
    return snapshot


def create_source_data(base_url: str) -> None:
    collection = request_json(
        base_url,
        "/api/collections",
        method="POST",
        payload={"name": COLLECTION_NAME},
    )
    assert isinstance(collection, dict) and isinstance(collection.get("id"), int), (
        f"collection creation returned an unexpected response: {collection}"
    )
    collection_id = collection["id"]

    fixtures = (
        *((title, url, list(FILTER_TAGS)) for title, url in EXPECTED_BOOKMARKS),
        (UNMATCHED_BOOKMARK[0], UNMATCHED_BOOKMARK[1], ["精读", "临时"]),
    )
    for title, url, tags in fixtures:
        created = request_json(
            base_url,
            "/api/clips",
            method="POST",
            payload={
                "title": title,
                "url": url,
                "source_type": "link",
                "tags": tags,
                "collection_id": collection_id,
            },
        )
        assert isinstance(created, dict) and isinstance(created.get("id"), int), (
            f"bookmark creation returned an unexpected response: {created}"
        )


def assert_browser_download(
    base_url: str, download_path: Path, browser_temp_directory: str
) -> str:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    download_path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
            env={**os.environ, "TMPDIR": browser_temp_directory},
        )
        try:
            page = browser.new_page()
            browser_errors: list[str] = []
            export_requests: list[str] = []
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on(
                "console",
                lambda message: browser_errors.append(message.text)
                if message.type == "error"
                else None,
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
                "request",
                lambda request: export_requests.append(request.url)
                if urlsplit(request.url).path == "/api/clips/bookmarks.html"
                else None,
            )

            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#homeView").wait_for(state="visible")
            page.locator("#tagFilter").fill(", ".join(FILTER_TAGS))
            page.wait_for_function(
                "expectedCount => {"
                "  const button = document.querySelector('#downloadFilteredBookmarks');"
                "  return button && !button.disabled && "
                "    document.querySelectorAll('#clipList .clip-card').length === expectedCount;"
                "}",
                arg=len(EXPECTED_BOOKMARKS),
            )
            rendered_clips = page.locator("#clipList").inner_text()
            for title, _ in EXPECTED_BOOKMARKS:
                assert title in rendered_clips, f"filtered clip is missing from the UI: {title}"
            assert UNMATCHED_BOOKMARK[0] not in rendered_clips, (
                "the differently tagged bookmark should not match the AND filter"
            )

            with page.expect_download(timeout=15000) as download_info:
                page.locator("#downloadFilteredBookmarks").click()
            download = download_info.value
            assert download.suggested_filename == "bookmarks-filtered.html", (
                f"unexpected download filename: {download.suggested_filename}"
            )
            download.save_as(str(download_path))

            assert export_requests, "the filtered bookmark export route was not requested"
            export_url = export_requests[-1]
            parsed_export_url = urlsplit(export_url)
            assert parsed_export_url.path == "/api/clips/bookmarks.html", export_url
            query_tags = [
                value
                for key, value in parse_qsl(parsed_export_url.query, keep_blank_values=True)
                if key == "tags"
            ]
            assert query_tags == list(FILTER_TAGS), (
                f"expected repeated tag filters {FILTER_TAGS}, got {query_tags}: {export_url}"
            )
            assert not browser_errors, (
                f"browser errors detected: {'; '.join(browser_errors)}"
            )
            return export_url
        finally:
            browser.close()


def assert_export_contents(html_content: str) -> None:
    parser = parse_bookmarks(html_content)
    exported = {
        (title, url)
        for _, title, url in parser.bookmarks
    }
    expected = set(EXPECTED_BOOKMARKS)
    assert exported == expected and len(parser.bookmarks) == len(expected), (
        f"exported bookmarks differ from the filtered set: {parser.bookmarks}"
    )
    assert all(folder_path == (COLLECTION_NAME,) for folder_path, _, _ in parser.bookmarks), (
        f"exported bookmarks have unexpected folders: {parser.bookmarks}"
    )
    assert UNMATCHED_BOOKMARK[0] not in html_content, (
        "the unmatched bookmark must not be present in the downloaded HTML"
    )


def assert_import_roundtrip(base_url: str, html_content: str) -> dict[str, Any]:
    result = request_json(
        base_url,
        "/api/bookmark-import/confirm",
        method="POST",
        payload={
            "html": html_content,
            "folder_mode": "collections",
            "duplicate_mode": "skip",
        },
    )
    assert isinstance(result, dict), f"bookmark import returned an unexpected response: {result}"
    assert result.get("imported_count") == len(EXPECTED_BOOKMARKS), result
    assert result.get("updated_count") == 0, result
    assert result.get("skipped_count") == 0, result
    assert result.get("invalid_count") == 0, result

    collections = request_json(base_url, "/api/collections")
    assert isinstance(collections, list), f"collection listing failed: {collections}"
    collection_names_by_id = {
        int(collection["id"]): str(collection["name"]) for collection in collections
    }
    assert set(collection_names_by_id.values()) == {COLLECTION_NAME}, (
        f"roundtrip created unexpected collections: {collection_names_by_id}"
    )

    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list), f"bookmark listing failed: {clips}"
    clips_by_url = {clip.get("url"): clip for clip in clips}
    expected_by_url = {url: title for title, url in EXPECTED_BOOKMARKS}
    assert set(clips_by_url) == set(expected_by_url), (
        f"roundtrip bookmarks differ from export: {clips_by_url}"
    )
    for url, title in expected_by_url.items():
        clip = clips_by_url[url]
        assert clip.get("title") == title, f"roundtrip title differs for {url}: {clip}"
        imported_collection_names = {
            collection_names_by_id[int(collection_id)]
            for collection_id in clip.get("collection_ids", [])
        }
        assert imported_collection_names == {COLLECTION_NAME}, (
            f"roundtrip folder differs for {url}: {imported_collection_names}"
        )
    return result


def run_smoke(download_path: Path) -> None:
    download_path = download_path.expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix="clipnest-filtered-bookmark-export-") as directory:
        temporary_path = Path(directory)
        source_database_path = temporary_path / "source.sqlite3"
        chromium_temp_directory = temporary_path / "chromium-temp"
        chromium_temp_directory.mkdir()
        chromium_temp_fd = os.open(
            chromium_temp_directory,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
        )
        short_chromium_temp_directory = f"/proc/{os.getpid()}/fd/{chromium_temp_fd}"
        source_server, source_base_url = start_server(source_database_path)
        try:
            create_source_data(source_base_url)
            source_before_export = snapshot_database(source_database_path)
            assert_browser_download(
                source_base_url, download_path, short_chromium_temp_directory
            )
            downloaded_html = download_path.read_text(encoding="utf-8")
            assert_export_contents(downloaded_html)
            source_after_export = snapshot_database(source_database_path)
            assert source_after_export == source_before_export, (
                "filtered bookmark export changed source database table contents"
            )
        finally:
            stop_server(source_server)
            os.close(chromium_temp_fd)

        destination_database_path = temporary_path / "destination.sqlite3"
        destination_server, destination_base_url = start_server(destination_database_path)
        try:
            import_result = assert_import_roundtrip(destination_base_url, downloaded_html)
        finally:
            stop_server(destination_server)

        source_after_import = snapshot_database(source_database_path)
        assert source_after_import == source_before_export, (
            "round-trip import changed source database table contents"
        )

    print(f"实际下载的书签 HTML：{download_path}")
    print(
        "往返导入验证通过："
        f"已将 {import_result['imported_count']} 条书签导入另一个 SQLite 数据库；"
        "源数据库内容保持不变。"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--download-path",
        type=Path,
        default=Path(tempfile.gettempdir()) / "clipnest-filtered-bookmarks-smoke.html",
        help="保存浏览器实际下载文件的路径",
    )
    arguments = parser.parse_args()
    run_smoke(arguments.download_path)


if __name__ == "__main__":
    main()
