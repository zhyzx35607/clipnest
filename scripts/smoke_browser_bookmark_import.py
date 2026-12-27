#!/usr/bin/env python3
"""通过真实 Chromium 验证浏览器书签预览、取消和导入。"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SEED_URL = "https://already.example.test/guide"
GUIDE_URL = "https://docs.example.test/migration"
SEED_CLIP = {"url": SEED_URL, "title": "数据库已有收藏", "tags": ["预置标签"]}
EXPECTED_CLIPS = {
    GUIDE_URL: "迁移操作指南",
}
EXPECTED_TAGS = {
    GUIDE_URL: {"工程 / 参考资料"},
}


class BookmarkTargetHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.server.bookmark_hits.append(self.path)
        self.send_response(204)
        self.end_headers()

    def log_message(self, format_string: str, *args: object) -> None:
        return


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def start_bookmark_target() -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), BookmarkTargetHandler)
    server.bookmark_hits = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, thread, f"http://{host}:{port}/bookmarks/must-not-fetch"


def request(base_url: str, path: str, body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request_object = Request(
        f"{base_url}{path}",
        data=data,
        method="POST" if data is not None else "GET",
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urlopen(request_object, timeout=15) as response:
            content = response.read()
            return json.loads(content) if content else None
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"{request_object.method} {path} returned {error.code}: {details}"
        ) from error


def request_expect_http_error(
    base_url: str,
    path: str,
    body: dict[str, Any] | None = None,
    raw_body: bytes | None = None,
    expected_status: int = 422,
) -> Any:
    if body is not None and raw_body is not None:
        raise ValueError("body and raw_body are mutually exclusive")
    data = (
        json.dumps(body, ensure_ascii=False).encode("utf-8")
        if body is not None
        else raw_body
    )
    request_object = Request(
        f"{base_url}{path}",
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request_object, timeout=15) as response:
            response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        assert error.code == expected_status, (
            f"POST {path} returned {error.code}, expected {expected_status}: {details}"
        )
        try:
            return json.loads(details)
        except json.JSONDecodeError as decode_error:
            raise AssertionError(
                f"POST {path} returned non-JSON error details: {details}"
            ) from decode_error
    raise AssertionError(f"POST {path} unexpectedly succeeded")


def assert_failed_http_requests_are_read_only(
    base_url: str, database_path: Path
) -> None:
    valid_html = '<A HREF="https://valid.example.test/item">有效示例</A>'
    requests = (
        ("缺少来源", {}, None),
        (
            "同时提供 HTML 和 JSON",
            {"html": valid_html, "json_backup": {"folders": []}},
            None,
        ),
        (
            "JSON 书签结构无效",
            {"json_backup": {"folders": "invalid"}},
            None,
        ),
        (
            "文件夹模式无效",
            {"html": valid_html, "folder_mode": "invalid"},
            None,
        ),
        *(
            (
                f"HTML 禁止更新已有收藏（{folder_mode}）",
                {
                    "html": valid_html,
                    "folder_mode": folder_mode,
                    "duplicate_mode": "update",
                },
                None,
            )
            for folder_mode in ("tags", "collections")
        ),
        ("请求 JSON 格式损坏", None, b'{"html":'),
    )
    before = database_snapshot(database_path)
    for endpoint in ("/api/bookmark-import/preview", "/api/bookmark-import/confirm"):
        for label, body, raw_body in requests:
            details = request_expect_http_error(
                base_url, endpoint, body=body, raw_body=raw_body
            )
            assert details, f"{endpoint} {label} returned an empty error response"
            if body is not None and body.get("duplicate_mode") == "update":
                assert "duplicate_mode=skip" in json.dumps(details), details
            after = database_snapshot(database_path)
            assert after == before, (
                f"{endpoint} {label} changed SQLite data after a rejected request"
            )


def start_server(database_path: Path) -> tuple[subprocess.Popen[str], str]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    network_attempts_path = database_path.with_name("network-attempts.log")
    environment["CLIPNEST_NETWORK_AUDIT_PATH"] = str(network_attempts_path)
    launcher = """
import ipaddress
import os
import runpy
import socket

audit_path = os.environ["CLIPNEST_NETWORK_AUDIT_PATH"]
loopback_names = {"localhost", "127.0.0.1", "::1"}
original_getaddrinfo = socket.getaddrinfo

def record_attempt(host):
    with open(audit_path, "a", encoding="utf-8") as audit:
        audit.write(f"{host}\\n")

def is_loopback(host):
    if host in loopback_names:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False

def guarded_getaddrinfo(host, *args, **kwargs):
    if not is_loopback(host):
        record_attempt(host)
        raise OSError("outbound network disabled during bookmark import smoke")
    return original_getaddrinfo(host, *args, **kwargs)

def guarded_connect(connection, address):
    host = address[0] if isinstance(address, tuple) else address
    record_attempt(host)
    raise OSError("outbound network disabled during bookmark import smoke")

socket.getaddrinfo = guarded_getaddrinfo
socket.socket.connect = guarded_connect
runpy.run_module("uvicorn", run_name="__main__")
"""
    server = subprocess.Popen(
        [
            sys.executable,
            "-c",
            launcher,
            "clipnest.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )

    for _ in range(300):
        if server.poll() is not None:
            details = stop_server(server)
            raise RuntimeError(f"FastAPI server exited during startup:\n{details}")
        try:
            with urlopen(f"{base_url}/", timeout=2) as response:
                if response.status == 200:
                    return server, base_url
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    details = stop_server(server)
    raise RuntimeError(f"FastAPI server did not become ready within 30 seconds:\n{details}")


def stop_server(server: subprocess.Popen[str]) -> str:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    details = server.stderr.read() if server.stderr is not None else ""
    if server.stderr is not None:
        server.stderr.close()
    return details


def database_snapshot(database_path: Path) -> dict[str, tuple[tuple[Any, ...], ...]]:
    with sqlite3.connect(database_path) as connection:
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' ORDER BY name"
            )
        ]
        snapshot = {}
        for table_name in table_names:
            quoted_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_name}"').fetchall()
            snapshot[table_name] = tuple(sorted(rows, key=repr))
        return snapshot


def clip_storage_state(
    database_path: Path, clip_url: str
) -> tuple[
    tuple[Any, ...] | None,
    tuple[tuple[Any, ...], ...],
    tuple[tuple[Any, ...], ...],
]:
    with sqlite3.connect(database_path) as connection:
        clip = connection.execute(
            "SELECT * FROM clips WHERE url = ?", (clip_url,)
        ).fetchone()
        if clip is None:
            return None, (), ()
        clip_tags = tuple(
            connection.execute(
                "SELECT * FROM clip_tags WHERE clip_id = ? ORDER BY tag", (clip[0],)
            ).fetchall()
        )
        clip_collections = tuple(
            connection.execute(
                "SELECT * FROM clip_collections WHERE clip_id = ? ORDER BY collection_id",
                (clip[0],),
            ).fetchall()
        )
        return tuple(clip), clip_tags, clip_collections


def assert_imported_list(
    base_url: str, bookmark_target_url: str, include_imported: bool = True
) -> None:
    clips = request(base_url, "/api/clips")
    by_url = {clip["url"]: clip["title"] for clip in clips}
    expected_clips = (
        {
            **EXPECTED_CLIPS,
            SEED_URL: SEED_CLIP["title"],
            bookmark_target_url: "中文收藏：开发手册",
        }
        if include_imported
        else {SEED_URL: SEED_CLIP["title"]}
    )
    assert len(clips) == len(expected_clips), f"unexpected saved clip count: {len(clips)}"
    assert by_url == expected_clips, f"unexpected saved clips: {by_url}"

    collections = request(base_url, "/api/collections")
    assert collections == [], f"tag-mode import should not create collections: {collections}"
    tags_by_url = {clip["url"]: set(clip["tags"]) for clip in clips}
    expected_tags = (
        {
            **EXPECTED_TAGS,
            SEED_URL: set(SEED_CLIP["tags"]),
            bookmark_target_url: {"工程 / 子目录"},
        }
        if include_imported
        else {SEED_URL: set(SEED_CLIP["tags"])}
    )
    assert tags_by_url == expected_tags, f"unexpected saved tags: {tags_by_url}"


def assert_sqlite_persistence(database_path: Path, bookmark_target_url: str) -> None:
    snapshot = database_snapshot(database_path)
    with sqlite3.connect(database_path) as connection:
        clips = dict(connection.execute("SELECT url, title FROM clips").fetchall())
        tags: dict[str, set[str]] = {url: set() for url in clips}
        for url, tag in connection.execute(
            "SELECT clips.url, clip_tags.tag "
            "FROM clips JOIN clip_tags ON clip_tags.clip_id = clips.id"
        ):
            tags[url].add(tag)
        collections = connection.execute("SELECT name FROM collections").fetchall()
    expected_clips = {
        **EXPECTED_CLIPS,
        SEED_URL: SEED_CLIP["title"],
        bookmark_target_url: "中文收藏：开发手册",
    }
    expected_tags = {
        **EXPECTED_TAGS,
        SEED_URL: set(SEED_CLIP["tags"]),
        bookmark_target_url: {"工程 / 子目录"},
    }
    assert clips == expected_clips, f"SQLite clips differ from expected: {clips}"
    assert tags == expected_tags, f"SQLite tags differ from expected: {tags}"
    assert collections == [], f"tag-mode import should not create collections: {collections}"
    assert len(snapshot["clips"]) == 3


def assert_no_outbound_network_attempts(audit_path: Path) -> None:
    attempts = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
    assert not attempts.strip(), (
        "bookmark import attempted outbound network access, including possible "
        f"remote/model requests: {attempts.strip()}"
    )


def run_browser_check(
    base_url: str,
    html_path: Path,
    database_path: Path,
    bookmark_target_url: str,
    mode: str,
) -> tuple[list[str], str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required for the browser import smoke check"
        ) from error

    try:
        from playwright.sync_api import expect
    except ImportError as error:
        raise RuntimeError("Python Playwright assertions are unavailable") from error

    with sync_playwright() as playwright:
        chromium = playwright.chromium
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
        if executable is None:
            executable = chromium.executable_path
        executable_path = Path(executable)
        browser_root = Path(
            os.environ.get(
                "PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"
            )
        )
        if not executable_path.is_file():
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
                executable_path = candidates[0]
            else:
                raise RuntimeError(
                    "No cached Chromium executable found "
                    f"(checked {executable_path} and {browser_root})"
                )

        errors: list[str] = []
        observed_external_requests: list[str] = []
        browser = chromium.launch(
            headless=True,
            executable_path=str(executable_path),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
            screenshots_path = html_path.parent / "screenshots"
            screenshots_path.mkdir(exist_ok=True)
            page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
            page.on(
                "console",
                lambda message: errors.append(f"console.error: {message.text}")
                if message.type == "error"
                else None,
            )
            page.on(
                "response",
                lambda response: errors.append(f"HTTP {response.status}: {response.url}")
                if response.status >= 500
                else None,
            )
            page.context.on(
                "request",
                lambda browser_request: observed_external_requests.append(
                    browser_request.url
                )
                if urlsplit(browser_request.url).netloc != urlsplit(base_url).netloc
                else None,
            )

            def assert_visible_saved_list(expected_clip_count: int) -> None:
                cards = page.locator("#clipList .clip-card")
                expect(cards).to_have_count(expected_clip_count)
                clips = cards.evaluate_all(
                    "cards => cards.map(card => ({"
                    "title: card.querySelector('.clip-title')?.textContent.trim(),"
                    "url: card.querySelector('.clip-source-link')?.getAttribute('href')"
                    "}))"
                )
                clips_by_url = {clip["url"]: clip["title"] for clip in clips}
                expected_clips = {
                    **EXPECTED_CLIPS,
                    SEED_URL: SEED_CLIP["title"],
                    bookmark_target_url: "中文收藏：开发手册",
                }
                assert clips_by_url == expected_clips, (
                    "the visible clip list should contain imported bookmarks; "
                    f"got {clips_by_url}"
                )

            def assert_preview_summary(
                new_count: int, existing_count: int
            ) -> None:
                file_duplicate_count = 1
                duplicate_count = existing_count + file_duplicate_count
                summary = (
                    "5 个书签 · "
                    f"{new_count} 个可导入 · "
                    f"{duplicate_count} 个重复项（重复项将跳过） · "
                    "1 个无效或不支持项"
                )
                assert page.locator("#bookmarkImportSummary").text_content() == summary
                assert page.locator("#bookmarkImportNewCount").text_content() == (
                    f"新增 {new_count} 项"
                )
                assert page.locator("#bookmarkImportExistingCount").text_content() == (
                    f"库内已存在 {existing_count} 项"
                )
                assert page.locator("#bookmarkImportFileDuplicateCount").text_content() == (
                    "文件内重复 1 项"
                )
                assert page.locator(".bookmark-import-item").count() == 5
                for status, category, count in (
                    ("new", "新增书签", new_count),
                    ("existing", "库内已存在", existing_count),
                    ("file_duplicate", "文件内重复", file_duplicate_count),
                    ("invalid", "无效或不支持", 1),
                ):
                    rows = page.locator(f'.bookmark-import-item[data-status="{status}"]')
                    assert rows.count() == count
                    assert rows.locator(".bookmark-import-item-category").all_text_contents() == (
                        [category] * count
                    )
                assert page.locator(
                    ".bookmark-import-item-status.is-duplicate"
                ).count() == duplicate_count + 1
                assert page.locator(
                    ".bookmark-import-item-status"
                ).filter(has_text="可导入").count() == new_count
                assert page.locator(
                    ".bookmark-import-item-status"
                ).filter(has_text="重复，将跳过").count() == duplicate_count
                assert page.locator(
                    ".bookmark-import-item-status"
                ).filter(has_text="无效或不支持，无法导入").count() == 1
                assert page.locator(".bookmark-import-file-duplicate").text_content() == (
                    "与源文件第 1 项网址相同；此项将跳过，不会创建第二条收藏。"
                )
                details = page.locator("#bookmarkImportDetails")
                details_summary = page.locator("#bookmarkImportDetailsSummary")
                assert details_summary.text_content() == "链接明细（5 项，可展开或收起）"
                assert details.get_attribute("open") is not None
                details_summary.click()
                assert not page.locator("#bookmarkImportList").is_visible()
                details_summary.click()
                assert page.locator("#bookmarkImportList").is_visible()

            def preview() -> None:
                before_preview = database_snapshot(database_path)
                saved_clips = request(base_url, "/api/clips")
                page.locator("#bookmarkImportFile").set_input_files(
                    str(html_path.resolve())
                )
                page.wait_for_function(
                    "() => !document.querySelector('#previewBookmarkImport').disabled"
                )
                with page.expect_response(
                    lambda response: response.url == f"{base_url}/api/bookmark-import/preview"
                    and response.request.method == "POST"
                ) as preview_response_info:
                    page.locator("#previewBookmarkImport").click()
                preview_response = preview_response_info.value
                assert preview_response.status == 200, preview_response.text()
                result = preview_response.json()
                expected_new_count = 0 if mode == "repeat" else 2
                expected_existing_count = 3 if mode == "repeat" else 1
                for key, value in {
                    "count": 4,
                    "valid_count": 4,
                    "total_count": 5,
                    "invalid_count": 1,
                    "new_count": expected_new_count,
                    "existing_count": expected_existing_count,
                    "file_duplicate_count": 1,
                    "duplicate_count": expected_existing_count + 1,
                    "importable_count": expected_new_count,
                    "folder_mode": "tags",
                    "duplicate_mode": "skip",
                }.items():
                    assert result[key] == value, result
                bookmarks = result["bookmarks"]
                expected_statuses = (
                    ["existing", "existing", "file_duplicate", "existing"]
                    if mode == "repeat"
                    else ["new", "new", "file_duplicate", "existing"]
                )
                assert [bookmark["status"] for bookmark in bookmarks] == expected_statuses
                assert [bookmark["index"] for bookmark in bookmarks] == [0, 1, 2, 3]
                assert [bookmark["duplicate_of_index"] for bookmark in bookmarks] == (
                    [None, None, 0, None]
                )
                assert len(result["invalid_bookmarks"]) == 1, result
                assert result["invalid_bookmarks"][0]["index"] == 4, result
                assert result["invalid_bookmarks"][0]["valid"] is False, result
                for bookmark in bookmarks:
                    assert bookmark["valid"] is True, bookmark
                    assert bookmark["duplicate"] is (bookmark["status"] != "new"), bookmark
                    expected_matches = [
                        {"id": clip["id"], "title": clip["title"], "url": clip["url"]}
                        for clip in saved_clips
                        if clip["url"] == bookmark["url"]
                    ]
                    assert bookmark["existing_clips"] == expected_matches, bookmark
                page.wait_for_function(
                    "() => document.querySelector('#bookmarkImportStatus').textContent"
                    ".startsWith('预览已完成；')"
                )
                assert database_snapshot(database_path) == before_preview, (
                    "preview changed SQLite tables before confirmation"
                )
                assert_imported_list(
                    base_url, bookmark_target_url, include_imported=mode == "repeat"
                )
                assert page.locator(".bookmark-import-item").evaluate_all(
                    "rows => rows.map(row => row.dataset.status)"
                ) == [*expected_statuses, "invalid"]
                for index, bookmark in enumerate(bookmarks):
                    row = page.locator(".bookmark-import-item").nth(index)
                    links = row.locator(".bookmark-import-existing-link")
                    assert links.count() == len(bookmark["existing_clips"]), bookmark
                    for match_index, existing_clip in enumerate(bookmark["existing_clips"]):
                        link = links.nth(match_index)
                        assert link.get_attribute("href") == f"/?clip={existing_clip['id']}"
                        assert link.text_content() == f"打开已有收藏：{existing_clip['title']}"
                        assert link.get_attribute("target") == "_blank"
                        assert link.get_attribute("rel") == "noopener noreferrer"
                    if bookmark["duplicate"]:
                        assert row.locator(".bookmark-import-item-target").text_content().endswith(
                            "（此项将跳过，不更改标签）"
                        )

            def confirm(expected_imported_count: int, expected_skipped_count: int) -> None:
                with page.expect_response(
                    lambda response: response.url == f"{base_url}/api/bookmark-import/confirm"
                    and response.request.method == "POST"
                ) as confirmation_info:
                    page.locator("#confirmBookmarkImport").click()
                confirmation_response = confirmation_info.value
                assert confirmation_response.status == 200, confirmation_response.text()
                result = confirmation_response.json()
                assert result["imported_count"] == expected_imported_count, result
                assert result["updated_count"] == 0, result
                assert result["skipped_count"] == expected_skipped_count, result
                assert result["invalid_count"] == 1, result
                assert len(result["clip_ids"]) == expected_imported_count, result
                assert result["updated_clip_ids"] == [], result
                assert result["collections"] == [], result
                page.wait_for_function(
                    "() => document.querySelector('#bookmarkImportStatus').textContent"
                    ".startsWith('导入完成：')"
                )

            if mode == "cancel":
                page.goto(f"{base_url}/?settings=1", wait_until="domcontentloaded")
                assert page.locator("#bookmarkImportFolderMode").input_value() == "tags"
                assert page.locator("#bookmarkImportDuplicateMode").input_value() == "skip"
                preview()
                assert page.locator("#bookmarkImportDuplicateMode").is_disabled()
                assert_preview_summary(new_count=2, existing_count=1)
                duplicate = page.locator(".bookmark-import-item").filter(
                    has_text="重复书签：中文收藏"
                )
                assert duplicate.locator(".bookmark-import-item-status").text_content() == (
                    "重复，将跳过"
                )
                assert duplicate.locator(".bookmark-import-item-folders").text_content() == (
                    "文件夹：归档"
                )
                nested = page.locator(".bookmark-import-item").filter(
                    has_text="中文收藏：开发手册"
                )
                assert nested.locator(".bookmark-import-item-folders").text_content() == (
                    "文件夹：工程 / 子目录"
                )
                guide = page.locator(".bookmark-import-item").filter(
                    has_text="迁移操作指南"
                )
                assert guide.locator(".bookmark-import-item-folders").text_content() == (
                    "文件夹：工程 / 参考资料"
                )
                unsupported = page.locator(".bookmark-import-item").filter(
                    has_text="不支持的脚本书签"
                )
                assert unsupported.locator(
                    ".bookmark-import-item-status"
                ).text_content() == "无效或不支持，无法导入"
                page.screenshot(path=str(screenshots_path / "preview.png"), full_page=True)

                existing_link = page.locator(
                    '.bookmark-import-item[data-status="existing"] .bookmark-import-existing-link'
                )
                with page.expect_popup() as existing_page_info:
                    existing_link.click()
                existing_page = existing_page_info.value
                try:
                    existing_page.locator("#detailDialog[open]").wait_for(state="visible")
                    assert existing_page.locator("#detailTitle").text_content().strip() == (
                        SEED_CLIP["title"]
                    )
                    assert existing_page.locator("#detailBody a.detail-url").get_attribute("href") == (
                        SEED_URL
                    )
                finally:
                    existing_page.close()

                page.locator("#cancelBookmarkImport").click()
                assert page.locator("#bookmarkImportStatus").text_content() == (
                    "已取消预览；收藏库未发生更改。"
                )
                assert page.locator("#bookmarkImportPreview").is_hidden()
                assert page.locator("#confirmBookmarkImport").is_disabled()
                assert page.locator("#bookmarkImportFile").input_value() == ""
                assert_imported_list(
                    base_url, bookmark_target_url, include_imported=False
                )
                page.screenshot(path=str(screenshots_path / "cancel.png"), full_page=True)
            elif mode == "confirm":
                page.goto(f"{base_url}/?settings=1", wait_until="domcontentloaded")
                preview()
                assert_preview_summary(new_count=2, existing_count=1)
                confirm(expected_imported_count=2, expected_skipped_count=3)
                assert page.locator("#bookmarkImportStatus").text_content().strip() == (
                    "导入完成：新增 2 条，更新 0 条，跳过 3 条，其中无效或不支持 1 条。"
                )
                page.locator("#bookmarkImportReturn").click()
                page.locator("#homeView").wait_for(state="visible")
                assert_visible_saved_list(3)
                page.screenshot(
                    path=str(screenshots_path / "imported-list.png"), full_page=True
                )
                page.locator("#queryFilter").fill(bookmark_target_url)
                page.locator("#filterForm").evaluate("form => form.requestSubmit()")
                imported_title = page.locator("#clipList .clip-title").filter(
                    has_text="中文收藏：开发手册"
                )
                expect(imported_title).to_be_visible()
                expect(page.locator("#clipList .clip-card")).to_have_count(1)
                imported_title.click()
                page.locator('#detailDialog[open]').wait_for(state="visible")
                assert page.locator("#detailTitle").text_content().strip() == (
                    "中文收藏：开发手册"
                )
                assert page.locator("#detailBody a.detail-url").get_attribute("href") == (
                    bookmark_target_url
                )
                page.screenshot(
                    path=str(screenshots_path / "imported-detail.png"), full_page=True
                )
            elif mode == "list":
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#homeView").wait_for(state="visible")
                assert_visible_saved_list(3)
                page.screenshot(
                    path=str(screenshots_path / "restarted-list.png"), full_page=True
                )
            elif mode == "repeat":
                page.goto(f"{base_url}/?settings=1", wait_until="domcontentloaded")
                preview()
                assert_preview_summary(new_count=0, existing_count=3)
                confirm(expected_imported_count=0, expected_skipped_count=5)
                assert page.locator("#bookmarkImportStatus").text_content().strip() == (
                    "导入完成：新增 0 条，更新 0 条，跳过 5 条，其中无效或不支持 1 条。"
                )
                page.locator("#bookmarkImportReturn").click()
                page.locator("#homeView").wait_for(state="visible")
                assert_visible_saved_list(3)
            else:
                raise ValueError(f"Unknown browser smoke mode: {mode}")

            assert not errors, f"browser errors detected: {'; '.join(errors)}"
            return observed_external_requests, browser.version
        finally:
            browser.close()


def main() -> None:
    if not __debug__:
        raise RuntimeError("Browser bookmark import smoke requires enabled assertions")
    temporary_path = Path(
        tempfile.mkdtemp(prefix="clipnest-browser-bookmark-import-")
    )
    html_path = temporary_path / "浏览器导出格式测试书签.html"
    database_path = temporary_path / "clipnest.sqlite3"
    network_attempts_path = database_path.with_name("network-attempts.log")
    record_path = temporary_path / "browser-run-record.txt"
    snapshots_path = temporary_path / "database-snapshots.json"
    bookmark_target_server, bookmark_target_thread, bookmark_target_url = (
        start_bookmark_target()
    )
    bookmark_html = f"""<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>浏览器书签迁移实测</TITLE>
<H1>书签</H1>
<DL><p>
  <DT><H3>工程</H3>
  <DL><p>
    <DT><H3>子目录</H3>
    <DL><p>
      <DT><A HREF="{bookmark_target_url}">中文收藏：开发手册</A>
    </DL><p>
    <DT><H3>参考资料</H3>
    <DL><p>
      <DT><A HREF="{GUIDE_URL}">迁移操作指南</A>
    </DL><p>
  </DL><p>
  <DT><H3>归档</H3>
  <DL><p>
    <DT><A HREF="{bookmark_target_url}">重复书签：中文收藏</A>
  </DL><p>
  <DT><H3>已有收藏</H3>
  <DL><p>
    <DT><A HREF="{SEED_URL}">已有收藏的重复条目</A>
  </DL><p>
  <DT><H3>格式检查</H3>
  <DL><p>
    <DT><A HREF="javascript:alert('不支持')">不支持的脚本书签</A>
  </DL><p>
</DL><p>
"""
    html_path.write_text(bookmark_html, encoding="utf-8")
    checks: list[str] = []
    snapshots: dict[str, dict[str, tuple[tuple[Any, ...], ...]]] = {}
    observed_requests: list[str] = []
    browser_version = "unknown"
    server: subprocess.Popen[str] | None = None

    def record_check(message: str) -> None:
        checks.append(message)
        print(f"PASS: {message}", flush=True)
        network_attempts = (
            network_attempts_path.read_text(encoding="utf-8").strip()
            if network_attempts_path.exists()
            else "无"
        )
        record_path.write_text(
            "ClipNest 浏览器书签迁移实跑记录\n"
            f"时间（UTC）：{datetime.now(timezone.utc).isoformat()}\n"
            f"命令：python scripts/{Path(sys.argv[0]).name}\n"
            f"Python：{sys.version.split()[0]}；assertions_enabled={__debug__}\n"
            f"Chromium：{browser_version}\n"
            f"书签文件：{html_path.name}\n"
            f"SQLite：{database_path.name}\n"
            f"已完成检查：{'；'.join(checks) or '尚无'}\n"
            f"浏览器捕获的跨源请求：{observed_requests!r}\n"
            f"本地监测服务器收到的请求：{bookmark_target_server.bookmark_hits!r}\n"
            f"服务端出站连接或非回环解析尝试：{network_attempts}\n",
            encoding="utf-8",
        )
        snapshots_path.write_text(
            json.dumps(snapshots, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    try:
        server, base_url = start_server(database_path)
        seed_clip = request(
            base_url,
            "/api/clips",
            {
                "url": SEED_URL,
                "title": SEED_CLIP["title"],
                "tags": SEED_CLIP["tags"],
                "source_type": "link",
            },
        )
        assert request(base_url, f"/api/clips/{seed_clip['id']}/snapshot") is None
        snapshots["before_rejected_http_requests"] = database_snapshot(database_path)
        assert_failed_http_requests_are_read_only(base_url, database_path)
        snapshots["after_rejected_http_requests"] = database_snapshot(database_path)
        record_check("预览和确认的无效 HTTP 请求均返回 422，且 SQLite 全表快照不变")
        before_cancel = database_snapshot(database_path)
        snapshots["before_cancel"] = before_cancel
        cancel_requests, browser_version = run_browser_check(
            base_url, html_path, database_path, bookmark_target_url, "cancel"
        )
        observed_requests.extend(cancel_requests)
        after_cancel = database_snapshot(database_path)
        snapshots["after_cancel"] = after_cancel
        assert after_cancel == before_cancel, "canceling preview changed the SQLite database"
        assert_imported_list(base_url, bookmark_target_url, include_imported=False)
        record_check("预览及取消均未改变 SQLite 全表快照，且仅保留预置收藏")

        original_clip_state = clip_storage_state(database_path, SEED_URL)
        assert original_clip_state[0] is not None, "seed clip was not stored"
        import_requests, browser_version = run_browser_check(
            base_url, html_path, database_path, bookmark_target_url, "confirm"
        )
        observed_requests.extend(import_requests)
        assert_imported_list(base_url, bookmark_target_url)
        assert clip_storage_state(database_path, SEED_URL) == original_clip_state, (
            "successful import changed the pre-existing clip or its associations"
        )
        after_import = database_snapshot(database_path)
        snapshots["after_import"] = after_import
        assert_sqlite_persistence(database_path, bookmark_target_url)
        record_check(
            "确认新增 2 条并跳过 3 条，嵌套文件夹标签正确，原有收藏行及关联未变，"
            "新收藏可搜索并直达详情"
        )

        repeat_requests, browser_version = run_browser_check(
            base_url, html_path, database_path, bookmark_target_url, "repeat"
        )
        observed_requests.extend(repeat_requests)
        assert_imported_list(base_url, bookmark_target_url)
        after_repeat = database_snapshot(database_path)
        snapshots["after_repeat"] = after_repeat
        assert after_repeat == after_import, "re-import created or changed SQLite rows"
        record_check("重复导入新增及更新均为 0、跳过 5 条，SQLite 全表快照不变")

        details = stop_server(server)
        server = None
        if details.strip():
            print(details, file=sys.stderr)
        restarted_server, restarted_url = start_server(database_path)
        try:
            restart_requests, browser_version = run_browser_check(
                restarted_url, html_path, database_path, bookmark_target_url, "list"
            )
            observed_requests.extend(restart_requests)
            assert_imported_list(restarted_url, bookmark_target_url)
            assert clip_storage_state(database_path, SEED_URL) == original_clip_state, (
                "server restart changed the pre-existing clip or its associations"
            )
            snapshots["after_restart"] = database_snapshot(database_path)
            assert snapshots["after_restart"] == after_import, (
                "server restart changed SQLite rows"
            )
            record_check("重启服务后收藏列表仍可见 3 条收藏，SQLite 全表快照不变")
        finally:
            details = stop_server(restarted_server)
            if details.strip():
                print(details, file=sys.stderr)

        bookmark_target_server.shutdown()
        bookmark_target_server.server_close()
        bookmark_target_thread.join(timeout=5)
        assert not observed_requests, (
            "the browser requested an imported bookmark URL: "
            f"{observed_requests}"
        )
        assert not bookmark_target_server.bookmark_hits, (
            "the app or browser fetched an imported bookmark URL: "
            f"{bookmark_target_server.bookmark_hits}"
        )
        assert_no_outbound_network_attempts(network_attempts_path)
        record_check("浏览器与服务端均未发起书签网址、远程抓取或模型请求")
    finally:
        if server is not None:
            details = stop_server(server)
            if details.strip():
                print(details, file=sys.stderr)
        if bookmark_target_thread.is_alive():
            bookmark_target_server.shutdown()
            bookmark_target_server.server_close()
            bookmark_target_thread.join(timeout=5)

    print(
        "真实 Chromium 书签迁移烟测通过："
        f"{'；'.join(checks)}；书签文件={html_path}；SQLite={database_path}；"
        f"运行记录={record_path}"
    )


if __name__ == "__main__":
    main()
