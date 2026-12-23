#!/usr/bin/env python3
"""Smoke-test bookmark export scopes through the browser UI and import API."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qs, quote, urlparse

from smoke_clipnest_bookmark_html_export import (
    BookmarkHTMLParser,
    create_collection,
    request_json,
    start_server,
    stop_server,
)


COLLECTION_NAME = "阅读清单 📚"
CHILD_COLLECTION_NAME = f"{COLLECTION_NAME} / 深入阅读"
OUTSIDE_COLLECTION_NAME = "工作参考"
EMPTY_COLLECTION_NAME = "空收藏集"
BODY_SENTINEL = "SMOKE_PRIVATE_BODY_SENTINEL_DO_NOT_EXPORT"
PRIVATE_NOTES = (
    "保留这段中文备注，以及标点！",
    "Unclassified notes with Unicode: naïve résumé.",
    "Child collection note.",
    "Outside collection note.",
    "Unselected notes.",
)

ROOT_BOOKMARK = {
    "folder_path": (COLLECTION_NAME,),
    "title": '中文书签："人工智能" & <设计>',
    "url": "https://example.test/阅读/ai-design?source=smoke&label=%22quoted%22",
    "tags": ["阅读", "人工智能"],
    "notes": "保留这段中文备注，以及标点！",
    "content": f"{BODY_SENTINEL} root bookmark body",
}
UNCLASSIFIED_BOOKMARK = {
    "folder_path": ("未分类",),
    "title": "Unclassified bookmark – café",
    "url": "https://example.test/unclassified/cafe?from=smoke",
    "tags": ["reference", "café"],
    "notes": "Unclassified notes with Unicode: naïve résumé.",
    "content": f"{BODY_SENTINEL} unclassified bookmark body",
}
CHILD_BOOKMARK = {
    "folder_path": (COLLECTION_NAME, "深入阅读"),
    "title": "子收藏集中的书签",
    "url": "https://example.test/child?scope=smoke",
    "tags": ["child"],
    "notes": "Child collection note.",
    "content": f"{BODY_SENTINEL} child bookmark body",
}
OUTSIDE_BOOKMARK = {
    "folder_path": (OUTSIDE_COLLECTION_NAME,),
    "title": "范围外的收藏集书签",
    "url": "https://example.test/outside?scope=smoke",
    "tags": ["outside"],
    "notes": "Outside collection note.",
    "content": f"{BODY_SENTINEL} outside bookmark body",
}
UNSELECTED_BOOKMARK = {
    "folder_path": (COLLECTION_NAME,),
    "title": "不可导出的未选书签",
    "url": "https://example.test/unselected?should=not-export",
    "tags": ["unselected"],
    "notes": "Unselected notes.",
    "content": f"{BODY_SENTINEL} unselected bookmark body",
}
TEXT_ONLY_BOOKMARK = {
    "title": "已选中的无网址笔记",
    "content": f"{BODY_SENTINEL} selected text-only record",
}
SELECTED_BOOKMARKS = (ROOT_BOOKMARK, UNCLASSIFIED_BOOKMARK)
ALL_LIBRARY_BOOKMARKS = (
    ROOT_BOOKMARK,
    CHILD_BOOKMARK,
    OUTSIDE_BOOKMARK,
    UNCLASSIFIED_BOOKMARK,
    UNSELECTED_BOOKMARK,
)
DESCENDANT_BOOKMARKS = (ROOT_BOOKMARK, CHILD_BOOKMARK, UNSELECTED_BOOKMARK)
EXPECTED_FILENAME_BY_EXPORT = {
    "selected_html": "bookmarks-selected.html",
    "selected_json": "bookmarks-selected.json",
    "all_html": "bookmarks-all.html",
}


def create_clip(
    base_url: str,
    *,
    title: str,
    content: str,
    url: str | None = None,
    collection_id: int | None = None,
    tags: list[str] | None = None,
    notes: str = "",
    source_type: str = "link",
) -> int:
    payload: dict[str, Any] = {
        "title": title,
        "content": content,
        "source_type": source_type,
        "tags": tags or [],
        "notes": notes,
    }
    if url is not None:
        payload["url"] = url
    if collection_id is not None:
        payload["collection_id"] = collection_id
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload=payload,
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("title") == title, created
    assert created.get("url") == (url or ""), created
    return created["id"]


def parse_html(content: str) -> BookmarkHTMLParser:
    parser = BookmarkHTMLParser()
    parser.feed(content)
    parser.close()
    return parser


def expected_html_entries(
    bookmarks: Iterable[dict[str, Any]],
) -> set[tuple[tuple[str, ...], str, str]]:
    return {
        (
            tuple(bookmark["folder_path"]),
            str(bookmark["title"]),
            str(bookmark["url"]),
        )
        for bookmark in bookmarks
    }


def assert_html_export(
    content: str,
    expected_bookmarks: Iterable[dict[str, Any]],
    *,
    excluded_titles: Iterable[str] = (),
) -> None:
    expected_bookmarks = tuple(expected_bookmarks)
    parser = parse_html(content)
    expected = expected_html_entries(expected_bookmarks)
    actual = set(parser.bookmarks)
    expected_folders = {
        folder for bookmark in expected_bookmarks for folder in bookmark["folder_path"]
    }
    assert actual == expected, f"HTML bookmark entries differ: {parser.bookmarks}"
    assert len(parser.bookmarks) == len(expected), parser.bookmarks
    assert set(parser.folder_headings) == expected_folders, parser.folder_headings
    assert len(parser.folder_headings) == len(expected_folders), parser.folder_headings
    for title in excluded_titles:
        assert title not in content, f"Unexpected HTML bookmark: {title}"
    assert BODY_SENTINEL not in content, "HTML export must omit saved clip bodies"
    for private_note in PRIVATE_NOTES:
        assert private_note not in content, "HTML export must omit private notes"


def assert_exported_dates(
    content: str, expected_bookmarks: Iterable[dict[str, Any]], created_at_by_url: dict[str, str]
) -> None:
    for bookmark in expected_bookmarks:
        created_at = datetime.fromisoformat(
            created_at_by_url[str(bookmark["url"])].replace("Z", "+00:00")
        )
        assert f'ADD_DATE="{int(created_at.timestamp())}"' in content, bookmark


def assert_json_export(content: str) -> None:
    document = json.loads(content)
    assert isinstance(document, dict) and set(document) == {"folders"}, document
    folders = document["folders"]
    assert isinstance(folders, list), folders
    actual: dict[str, list[dict[str, Any]]] = {}
    for folder in folders:
        assert isinstance(folder, dict) and set(folder) == {"name", "bookmarks"}, folder
        name = folder["name"]
        assert isinstance(name, str) and name not in actual, folder
        records = folder["bookmarks"]
        assert isinstance(records, list), folder
        actual[name] = records

    expected = {
        str(bookmark["folder_path"][0]): [
            {
                "title": bookmark["title"],
                "url": bookmark["url"],
                "tags": sorted(
                    bookmark["tags"], key=lambda tag: (tag.casefold(), tag)
                ),
                "notes": bookmark["notes"],
            }
        ]
        for bookmark in SELECTED_BOOKMARKS
    }
    assert actual == expected, f"JSON bookmark fields differ: {actual}"
    assert TEXT_ONLY_BOOKMARK["title"] not in content, content
    assert UNSELECTED_BOOKMARK["title"] not in content, content
    assert BODY_SENTINEL not in content, "JSON export must omit saved clip bodies"


def locate_chromium(playwright: Any) -> Path:
    executable = os.environ.get(
        "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", playwright.chromium.executable_path
    )
    executable_path = Path(executable)
    browser_root = Path(
        os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"
        )
    )
    if executable_path.is_file():
        return executable_path

    candidates = sorted(
        (
            *browser_root.glob("chromium-*/chrome-linux/chrome"),
            *browser_root.glob("chromium-*/chrome-linux64/chrome"),
        ),
        key=lambda candidate: int(
            candidate.parent.parent.name.removeprefix("chromium-")
        ),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    raise RuntimeError(
        "No cached Chromium executable found "
        f"(checked {executable_path} and {browser_root})"
    )


def assert_browser_downloads(
    base_url: str,
    selected_ids: list[int],
    expected_clip_count: int,
    root_collection_id: int,
    empty_collection_id: int,
    output_paths: dict[str, Path],
    screenshot_path: Path,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required for the bookmark UI smoke check"
        ) from error

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(locate_chromium(playwright)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(accept_downloads=True)
            browser_errors: list[str] = []
            export_requests: list[str] = []
            export_responses: list[dict[str, Any]] = []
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

            def capture_export_response(response: Any) -> None:
                parsed = urlparse(response.url)
                if parsed.path == "/api/bookmarks.html" or parsed.path == "/api/bookmarks.json":
                    export_responses.append(
                        {
                            "path": parsed.path,
                            "query": parse_qs(parsed.query),
                            "headers": response.headers,
                        }
                    )
                elif parsed.path.endswith("/bookmarks.html"):
                    export_responses.append(
                        {
                            "path": parsed.path,
                            "query": parse_qs(parsed.query),
                            "headers": response.headers,
                        }
                    )

            page.on("response", capture_export_response)
            page.on(
                "request",
                lambda request: export_requests.append(request.url)
                if urlparse(request.url).path
                in {
                    "/api/bookmarks.html",
                    "/api/bookmarks.json",
                }
                or urlparse(request.url).path.endswith("/bookmarks.html")
                else None,
            )

            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#homeView").wait_for(state="visible")
            page.wait_for_function(
                "expectedCount => "
                "document.querySelectorAll('#clipList .clip-card').length === expectedCount",
                arg=expected_clip_count,
            )
            for clip_id in selected_ids:
                page.locator(f'#clipList input[data-clip-id="{clip_id}"]').check()

            def download(button_selector: str, export_name: str) -> None:
                button = page.locator(button_selector)
                button.wait_for(state="visible")
                assert button.is_enabled(), f"{export_name} export should be enabled"
                response_count = len(export_responses)
                with page.expect_download(timeout=15000) as download_info:
                    button.click()
                browser_download = download_info.value
                expected_filename = output_paths[export_name].name
                assert browser_download.suggested_filename == expected_filename, (
                    browser_download.suggested_filename,
                    expected_filename,
                )
                browser_download.save_as(str(output_paths[export_name]))
                page.wait_for_function(
                    "() => document.querySelector('#successNotice').textContent.includes('1 个无效链接已在导出中省略')"
                )
                assert len(export_responses) == response_count + 1, export_responses

            download("#exportSelectedBookmarks", "selected_html")
            download("#exportSelectedBookmarksJson", "selected_json")
            download("#exportAllBookmarks", "all_html")

            collection_button = page.locator(
                '#collectionList button[data-action="select-collection"]'
                f'[data-id="{root_collection_id}"]'
            )
            collection_button.click()
            page.locator("#exportCollectionBookmarks").screenshot(
                path=str(screenshot_path)
            )
            download("#exportCollectionBookmarks", "collection_html")

            empty_collection_button = page.locator(
                '#collectionList button[data-action="select-collection"]'
                f'[data-id="{empty_collection_id}"]'
            )
            empty_collection_button.click()
            page.locator("#pageTitle").filter(has_text=EMPTY_COLLECTION_NAME).wait_for()
            with page.expect_response(
                lambda response: urlparse(response.url).path
                == f"/api/collections/{empty_collection_id}/bookmarks.html"
            ) as empty_export_info:
                page.locator("#exportCollectionBookmarks").click()
            empty_export_response = empty_export_info.value
            assert empty_export_response.status == 422, empty_export_response.status
            empty_export_detail = empty_export_response.json()["detail"]
            assert "没有可导出的有效网页链接" in empty_export_detail, empty_export_detail
            page.locator("#notice").wait_for(state="visible")
            assert page.locator("#notice").inner_text() == empty_export_detail

            expected_requests = [
                ("/api/bookmarks.html", set(selected_ids)),
                ("/api/bookmarks.json", set(selected_ids)),
                ("/api/bookmarks.html", None),
                (
                    f"/api/collections/{root_collection_id}/bookmarks.html",
                    None,
                ),
                (
                    f"/api/collections/{empty_collection_id}/bookmarks.html",
                    None,
                ),
            ]
            assert len(export_requests) == len(expected_requests), export_requests
            assert len(export_responses) == len(expected_requests), export_responses
            for request_url, (expected_path, expected_ids) in zip(
                export_requests, expected_requests
            ):
                parsed = urlparse(request_url)
                assert parsed.path == expected_path, request_url
                query = parse_qs(parsed.query)
                if expected_ids is not None:
                    assert {int(value) for value in query.get("clip_ids", [])} == expected_ids, (
                        request_url
                    )
                elif expected_path.endswith("/bookmarks.html") and expected_path.startswith(
                    "/api/collections/"
                ):
                    assert query == {"include_descendants": ["true"]}, request_url
                else:
                    assert query == {}, request_url

            expected_headers = (
                (
                    "text/html; charset=utf-8",
                    f"attachment; filename={EXPECTED_FILENAME_BY_EXPORT['selected_html']}",
                ),
                (
                    "application/json; charset=utf-8",
                    f"attachment; filename={EXPECTED_FILENAME_BY_EXPORT['selected_json']}",
                ),
                (
                    "text/html; charset=utf-8",
                    f"attachment; filename={EXPECTED_FILENAME_BY_EXPORT['all_html']}",
                ),
                (
                    "text/html; charset=utf-8",
                    f"attachment; filename*=UTF-8''{quote(f'{COLLECTION_NAME}.html', safe='')}",
                ),
            )
            for response, (content_type, filename) in zip(
                export_responses[: len(expected_headers)], expected_headers
            ):
                headers = response["headers"]
                assert headers.get("content-type") == content_type, headers
                assert headers.get("content-disposition") == filename, headers
                assert headers.get("x-clipnest-invalid-url-count") == "1", headers
            assert export_responses[-1]["headers"].get("content-type") == "application/json", export_responses[-1]
            expected_console_error = (
                "Failed to load resource: the server responded with a status of 422 "
                "(Unprocessable Entity)"
            )
            assert browser_errors.count(expected_console_error) <= 1, browser_errors
            assert all(error == expected_console_error for error in browser_errors), (
                "; ".join(browser_errors)
            )
        finally:
            browser.close()


def assert_import_roundtrip(
    base_url: str,
    expected_bookmarks: Iterable[dict[str, Any]],
    *,
    html_content: str | None = None,
    json_content: str | None = None,
) -> None:
    expected_bookmarks = tuple(expected_bookmarks)
    assert (html_content is None) != (json_content is None)
    payload: dict[str, Any] = {
        "folder_mode": "collections",
        "duplicate_mode": "skip",
    }
    if html_content is not None:
        payload["html"] = html_content
    else:
        payload["json_backup"] = json.loads(json_content or "")

    result = request_json(
        base_url,
        "/api/bookmark-import/confirm",
        method="POST",
        payload=payload,
    )
    assert isinstance(result, dict), result
    assert result.get("imported_count") == len(expected_bookmarks), result
    assert result.get("updated_count") == 0, result
    assert result.get("skipped_count") == 0, result
    assert result.get("invalid_count") == 0, result

    collections = request_json(base_url, "/api/collections")
    assert isinstance(collections, list), collections
    collection_names_by_id = {
        int(collection["id"]): str(collection["name"]) for collection in collections
    }
    expected_folders = {
        " / ".join(bookmark["folder_path"]) for bookmark in expected_bookmarks
    }
    assert set(collection_names_by_id.values()) == expected_folders, collections

    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list) and len(clips) == len(expected_bookmarks), clips
    clips_by_url = {clip.get("url"): clip for clip in clips}
    expected_by_url = {bookmark["url"]: bookmark for bookmark in expected_bookmarks}
    assert set(clips_by_url) == set(expected_by_url), clips_by_url
    for url, bookmark in expected_by_url.items():
        clip = clips_by_url[url]
        assert clip.get("title") == bookmark["title"], clip
        collection_names = {
            collection_names_by_id[int(collection_id)]
            for collection_id in clip.get("collection_ids", [])
        }
        assert collection_names == {" / ".join(bookmark["folder_path"])}, clip
        if json_content is not None:
            assert set(clip.get("tags", [])) == set(bookmark["tags"]), clip
            assert clip.get("notes") == bookmark["notes"], clip

    repeated_result = request_json(
        base_url,
        "/api/bookmark-import/confirm",
        method="POST",
        payload=payload,
    )
    assert isinstance(repeated_result, dict), repeated_result
    assert repeated_result.get("imported_count") == 0, repeated_result
    assert repeated_result.get("updated_count") == 0, repeated_result
    assert repeated_result.get("skipped_count") == len(expected_bookmarks), repeated_result
    assert repeated_result.get("invalid_count") == 0, repeated_result
    repeated_clips = request_json(base_url, "/api/clips")
    assert isinstance(repeated_clips, list) and len(repeated_clips) == len(expected_bookmarks), repeated_clips


def stop_and_report(server: Any) -> None:
    details = stop_server(server)
    if details.strip():
        print(details.rstrip())


def run_smoke() -> Path:
    evidence_directory = Path(
        os.environ.get("CLIPNEST_BOOKMARK_EXPORT_EVIDENCE_DIR")
        or tempfile.mkdtemp(prefix="clipnest-bookmark-export-evidence-")
    )
    evidence_directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-ui-export-") as directory:
        temporary_path = Path(directory)
        server, base_url = start_server(temporary_path / "source.sqlite3")
        try:
            root_collection_id = create_collection(base_url, COLLECTION_NAME)
            create_collection(base_url, CHILD_COLLECTION_NAME)
            outside_collection_id = create_collection(base_url, OUTSIDE_COLLECTION_NAME)
            empty_collection_id = create_collection(base_url, EMPTY_COLLECTION_NAME)
            collection_ids_by_name = {
                COLLECTION_NAME: root_collection_id,
                CHILD_COLLECTION_NAME: next(
                    int(collection["id"])
                    for collection in request_json(base_url, "/api/collections")
                    if collection["name"] == CHILD_COLLECTION_NAME
                ),
                OUTSIDE_COLLECTION_NAME: outside_collection_id,
            }

            selected_ids: list[int] = []
            for bookmark in SELECTED_BOOKMARKS:
                collection_name = bookmark["folder_path"][0]
                clip_id = create_clip(
                    base_url,
                    title=str(bookmark["title"]),
                    url=str(bookmark["url"]),
                    content=str(bookmark["content"]),
                    collection_id=collection_ids_by_name.get(collection_name),
                    tags=list(bookmark["tags"]),
                    notes=str(bookmark["notes"]),
                )
                selected_ids.append(clip_id)

            for bookmark in (CHILD_BOOKMARK, OUTSIDE_BOOKMARK, UNSELECTED_BOOKMARK):
                collection_name = " / ".join(bookmark["folder_path"])
                create_clip(
                    base_url,
                    title=str(bookmark["title"]),
                    url=str(bookmark["url"]),
                    content=str(bookmark["content"]),
                    collection_id=collection_ids_by_name[collection_name],
                    tags=list(bookmark["tags"]),
                    notes=str(bookmark["notes"]),
                )

            selected_ids.append(
                create_clip(
                    base_url,
                    title=str(TEXT_ONLY_BOOKMARK["title"]),
                    content=str(TEXT_ONLY_BOOKMARK["content"]),
                    collection_id=root_collection_id,
                    source_type="text",
                )
            )
            clips_before = request_json(base_url, "/api/clips")
            collections_before = request_json(base_url, "/api/collections")
            assert isinstance(clips_before, list), clips_before
            assert isinstance(collections_before, list), collections_before
            assert len(clips_before) == 6, clips_before

            output_paths = {
                "selected_html": evidence_directory
                / EXPECTED_FILENAME_BY_EXPORT["selected_html"],
                "selected_json": evidence_directory
                / EXPECTED_FILENAME_BY_EXPORT["selected_json"],
                "all_html": evidence_directory / EXPECTED_FILENAME_BY_EXPORT["all_html"],
                "collection_html": evidence_directory
                / f"bookmarks-{root_collection_id}.html",
            }
            screenshot_path = evidence_directory / "collection-bookmark-export-button.png"
            assert_browser_downloads(
                base_url,
                selected_ids,
                len(clips_before),
                root_collection_id,
                empty_collection_id,
                output_paths,
                screenshot_path,
            )
            clips_after = request_json(base_url, "/api/clips")
            collections_after = request_json(base_url, "/api/collections")
            assert clips_after == clips_before, "bookmark export mutated clip API state"
            assert collections_after == collections_before, (
                "bookmark export mutated collection API state"
            )

            selected_html = output_paths["selected_html"].read_text(encoding="utf-8")
            selected_json = output_paths["selected_json"].read_text(encoding="utf-8")
            all_html = output_paths["all_html"].read_text(encoding="utf-8")
            collection_html = output_paths["collection_html"].read_text(
                encoding="utf-8"
            )
            created_at_by_url = {
                str(clip["url"]): str(clip["created_at"])
                for clip in clips_before
                if clip.get("url")
            }
            assert_html_export(
                selected_html,
                SELECTED_BOOKMARKS,
                excluded_titles=(
                    TEXT_ONLY_BOOKMARK["title"],
                    UNSELECTED_BOOKMARK["title"],
                    CHILD_BOOKMARK["title"],
                    OUTSIDE_BOOKMARK["title"],
                ),
            )
            assert_json_export(selected_json)
            assert_html_export(
                all_html,
                ALL_LIBRARY_BOOKMARKS,
                excluded_titles=(TEXT_ONLY_BOOKMARK["title"],),
            )
            assert_html_export(
                collection_html,
                DESCENDANT_BOOKMARKS,
                excluded_titles=(
                    TEXT_ONLY_BOOKMARK["title"],
                    OUTSIDE_BOOKMARK["title"],
                    UNCLASSIFIED_BOOKMARK["title"],
                ),
            )
            assert_exported_dates(selected_html, SELECTED_BOOKMARKS, created_at_by_url)
            assert_exported_dates(all_html, ALL_LIBRARY_BOOKMARKS, created_at_by_url)
            assert_exported_dates(
                collection_html, DESCENDANT_BOOKMARKS, created_at_by_url
            )
        finally:
            stop_and_report(server)

        restore_cases = (
            ("selected-html", SELECTED_BOOKMARKS, {"html_content": selected_html}),
            ("selected-json", SELECTED_BOOKMARKS, {"json_content": selected_json}),
            ("all-html", ALL_LIBRARY_BOOKMARKS, {"html_content": all_html}),
            ("collection-html", DESCENDANT_BOOKMARKS, {"html_content": collection_html}),
        )
        for name, expected_bookmarks, import_content in restore_cases:
            restore_server, restore_url = start_server(
                temporary_path / f"{name}-restore.sqlite3"
            )
            try:
                assert_import_roundtrip(
                    restore_url,
                    expected_bookmarks,
                    **import_content,
                )
            finally:
                stop_and_report(restore_server)
    return evidence_directory


def main() -> None:
    evidence_directory = run_smoke()
    print(
        "PASS: selected, all-library, and descendant HTML exports plus selected JSON "
        "preserved folders, omitted text-only clips, showed Chinese feedback for an "
        "empty folder scope, excluded clip bodies and private notes, preserved saved "
        "dates, left source data unchanged, and roundtripped through import without "
        "creating duplicates."
    )
    print(f"Evidence saved in: {evidence_directory}")


if __name__ == "__main__":
    main()
