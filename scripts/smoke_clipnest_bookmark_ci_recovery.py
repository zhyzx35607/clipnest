#!/usr/bin/env python3
"""Verify bookmark preview and confirmation in real cached Chromium."""

from __future__ import annotations

import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
EXISTING_URL = "https://already.example.test/recovery-existing"
IMPORTED_URL = "https://docs.example.test/recovery-target"
SECOND_IMPORTED_URL = "https://docs.example.test/recovery-reference"
NESTED_FOLDER = "工程 / 参考资料"
EXISTING_CLIP = {
    "url": EXISTING_URL,
    "title": "预置收藏",
    "tags": ["预置标签"],
    "source_type": "link",
}
EXPECTED_CLIPS = {
    EXISTING_URL: "预置收藏",
    IMPORTED_URL: "CI 恢复验证书签",
    SECOND_IMPORTED_URL: "CI 恢复参考书签",
}
EXPECTED_TAGS = {
    EXISTING_URL: {"预置标签"},
    IMPORTED_URL: {NESTED_FOLDER},
    SECOND_IMPORTED_URL: {"工程 / 子目录"},
}
BOOKMARK_HTML = f'''<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>ClipNest CI 恢复书签</TITLE>
<H1>书签</H1>
<DL><p>
  <DT><H3>工程</H3>
  <DL><p>
    <DT><H3>参考资料</H3>
    <DL><p>
      <DT><A HREF="{IMPORTED_URL}">CI 恢复验证书签</A>
    </DL><p>
    <DT><H3>子目录</H3>
    <DL><p>
      <DT><A HREF="{SECOND_IMPORTED_URL}">CI 恢复参考书签</A>
    </DL><p>
  </DL><p>
  <DT><H3>另一个文件夹</H3>
  <DL><p>
    <DT><A HREF="{IMPORTED_URL}">文件内重复书签</A>
  </DL><p>
  <DT><H3>已存在</H3>
  <DL><p>
    <DT><A HREF="{EXISTING_URL}">已有收藏重复项</A>
  </DL><p>
  <DT><H3>格式检查</H3>
  <DL><p>
    <DT><A HREF="javascript:alert('unsupported')">无效脚本书签</A>
  </DL><p>
</DL><p>
'''


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request_object = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request_object, timeout=15) as response:
            content = response.read()
            return json.loads(content) if content else None
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"{method} {path} returned HTTP {error.code}: {details}"
        ) from error


def database_snapshot(database_path: Path) -> dict[str, tuple[tuple[Any, ...], ...]]:
    with sqlite3.connect(database_path) as connection:
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        snapshot = {}
        for table_name in table_names:
            quoted_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_name}"').fetchall()
            snapshot[table_name] = tuple(sorted(rows, key=repr))
        return snapshot


def stop_server(server: subprocess.Popen[str]) -> None:
    if server.poll() is None:
        server.send_signal(signal.SIGINT)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def start_server(
    database_path: Path, log_path: Path
) -> tuple[subprocess.Popen[str], str]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    with log_path.open("w", encoding="utf-8") as server_log:
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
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
            stderr=server_log,
            text=True,
            encoding="utf-8",
        )

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if server.poll() is not None:
            stop_server(server)
            raise RuntimeError(
                "ClipNest exited during startup:\n" + log_path.read_text(encoding="utf-8")
            )
        try:
            with urlopen(f"{base_url}/", timeout=2) as response:
                if response.status == 200:
                    return server, base_url
        except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
            time.sleep(0.1)

    stop_server(server)
    raise RuntimeError(
        "ClipNest did not become ready within 30 seconds:\n"
        + log_path.read_text(encoding="utf-8")
    )


def locate_cached_chromium(playwright: Any) -> Path:
    browser_root = Path(
        os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"
        )
    ).expanduser().resolve()
    candidates = [
        Path(playwright.chromium.executable_path),
        *browser_root.glob("chromium-*/chrome-linux/chrome"),
        *browser_root.glob("chromium-*/chrome-linux64/chrome"),
    ]
    valid_candidates = [
        candidate.resolve()
        for candidate in candidates
        if candidate.is_file()
        and candidate.resolve().is_relative_to(browser_root)
    ]
    if not valid_candidates:
        raise RuntimeError(
            "No cached Chromium executable found under "
            f"{browser_root}; this smoke never installs a browser"
        )
    return valid_candidates[0]


def assert_api_and_database(
    base_url: str, database_path: Path
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    clips = request(base_url, "/api/clips")
    assert len(clips) == 3, f"unexpected API clip count: {clips}"
    by_url = {clip["url"]: clip["title"] for clip in clips}
    tags_by_url = {clip["url"]: set(clip["tags"]) for clip in clips}
    assert by_url == EXPECTED_CLIPS, f"unexpected API clips: {by_url}"
    assert tags_by_url == EXPECTED_TAGS, f"unexpected API tags: {tags_by_url}"
    collections = request(base_url, "/api/collections")
    assert collections == [], f"tag-mode import must not create collections: {collections}"

    with sqlite3.connect(database_path) as connection:
        rows = connection.execute("SELECT url, title FROM clips").fetchall()
        clip_tags = connection.execute(
            "SELECT clips.url, clip_tags.tag "
            "FROM clips JOIN clip_tags ON clip_tags.clip_id = clips.id"
        ).fetchall()
        collection_rows = connection.execute(
            "SELECT id, name FROM collections ORDER BY id"
        ).fetchall()
        memberships = connection.execute(
            "SELECT collection_id, clip_id FROM clip_collections ORDER BY collection_id, clip_id"
        ).fetchall()
    database_clips = dict(rows)
    assert len(rows) == 3, f"unexpected SQLite clip count: {rows}"
    database_tags: dict[str, set[str]] = {url: set() for url in database_clips}
    for url, tag in clip_tags:
        database_tags[url].add(tag)
    assert database_clips == EXPECTED_CLIPS, f"unexpected SQLite clips: {database_clips}"
    assert database_tags == EXPECTED_TAGS, f"unexpected SQLite tags: {database_tags}"
    assert collection_rows == [], f"unexpected SQLite collections: {collection_rows}"
    assert memberships == [], f"unexpected collection memberships: {memberships}"
    return clips, collections


def run_browser_check(
    base_url: str,
    html_path: Path,
    database_path: Path,
    artifacts: Path,
) -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("Python Playwright is required for this smoke check") from error

    errors: list[str] = []
    observed_requests: list[str] = []
    with sync_playwright() as playwright:
        executable_path = locate_cached_chromium(playwright)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable_path),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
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
            page.on("request", lambda browser_request: observed_requests.append(browser_request.url))
            page.goto(f"{base_url}/?settings=1", wait_until="domcontentloaded")
            assert page.locator("#bookmarkImportFolderMode").input_value() == "tags"
            assert page.locator("#bookmarkImportDuplicateMode").input_value() == "skip"

            before_preview = database_snapshot(database_path)
            page.locator("#bookmarkImportFile").set_input_files(str(html_path.resolve()))
            page.wait_for_function(
                "() => !document.querySelector('#previewBookmarkImport').disabled"
            )
            with page.expect_response(
                lambda response: response.url == f"{base_url}/api/bookmark-import/preview"
                and response.request.method == "POST"
            ) as preview_response_info:
                page.locator("#previewBookmarkImport").click()
            preview_response = preview_response_info.value
            assert preview_response.status == 200, (
                f"preview returned HTTP {preview_response.status}"
            )
            preview = preview_response.json()
            page.wait_for_function(
                "() => document.querySelector('#bookmarkImportStatus').textContent"
                ".startsWith('预览已完成；')"
            )
            assert database_snapshot(database_path) == before_preview, (
                "bookmark preview changed SQLite before confirmation"
            )
            assert preview["count"] == 4, preview
            assert preview["total_count"] == 5, preview
            assert preview["valid_count"] == 4, preview
            assert preview["invalid_count"] == 1, preview
            assert preview["new_count"] == 2, preview
            assert preview["existing_count"] == 1, preview
            assert preview["file_duplicate_count"] == 1, preview
            assert preview["duplicate_count"] == 2, preview
            assert preview["importable_count"] == 2, preview
            assert preview["folder_mode"] == "tags", preview
            assert preview["duplicate_mode"] == "skip", preview
            assert [bookmark["status"] for bookmark in preview["bookmarks"]] == (
                ["new", "new", "file_duplicate", "existing"]
            )
            assert [bookmark["duplicate_of_index"] for bookmark in preview["bookmarks"]] == (
                [None, None, 0, None]
            )
            saved_clips = request(base_url, "/api/clips")
            assert len(saved_clips) == 1, saved_clips
            for bookmark in preview["bookmarks"]:
                assert bookmark["valid"] is True, bookmark
                assert bookmark["duplicate"] is (bookmark["status"] != "new"), bookmark
                assert bookmark["existing_clips"] == [
                    {"id": clip["id"], "title": clip["title"], "url": clip["url"]}
                    for clip in saved_clips
                    if clip["url"] == bookmark["url"]
                ], bookmark
            assert len(preview["invalid_bookmarks"]) == 1, preview
            assert preview["invalid_bookmarks"][0]["index"] == 4, preview
            assert preview["invalid_bookmarks"][0]["valid"] is False, preview
            assert page.locator("#bookmarkImportSummary").text_content() == (
                "5 个书签 · 2 个可导入 · 2 个重复项（重复项将跳过） · "
                "1 个无效或不支持项"
            )
            assert page.locator("#bookmarkImportNewCount").text_content() == "新增 2 项"
            assert page.locator("#bookmarkImportExistingCount").text_content() == "库内已存在 1 项"
            assert page.locator("#bookmarkImportFileDuplicateCount").text_content() == "文件内重复 1 项"
            assert page.locator("#bookmarkImportDuplicateMode").is_disabled()
            assert page.locator(".bookmark-import-item").count() == 5
            for status, category, count in (
                ("new", "新增书签", 2),
                ("existing", "库内已存在", 1),
                ("file_duplicate", "文件内重复", 1),
                ("invalid", "无效或不支持", 1),
            ):
                rows = page.locator(f'.bookmark-import-item[data-status="{status}"]')
                assert rows.count() == count
                assert rows.locator(".bookmark-import-item-category").all_text_contents() == (
                    [category] * count
                )
            assert page.locator(".bookmark-import-file-duplicate").text_content() == (
                "与源文件第 1 项网址相同；此项将跳过，不会创建第二条收藏。"
            )
            existing_link = page.locator(".bookmark-import-existing-link")
            assert existing_link.count() == 1
            assert existing_link.get_attribute("href") == f"/?clip={saved_clips[0]['id']}"
            assert existing_link.text_content() == f"打开已有收藏：{EXISTING_CLIP['title']}"
            assert existing_link.get_attribute("target") == "_blank"
            assert existing_link.get_attribute("rel") == "noopener noreferrer"
            assert page.locator(".bookmark-import-item-status").filter(
                has_text="重复，将跳过"
            ).count() == 2
            assert page.locator(".bookmark-import-item-status").filter(
                has_text="可导入"
            ).count() == 2
            assert page.locator(".bookmark-import-item-status").filter(
                has_text="无效或不支持，无法导入"
            ).count() == 1
            nested_item = page.locator(".bookmark-import-item").filter(
                has_text="CI 恢复验证书签"
            ).first
            assert nested_item.locator(".bookmark-import-item-folders").text_content() == (
                f"文件夹：{NESTED_FOLDER}"
            )
            page.screenshot(path=str(artifacts / "preview.png"), full_page=True)

            with page.expect_response(
                lambda response: response.url == f"{base_url}/api/bookmark-import/confirm"
                and response.request.method == "POST"
            ) as confirm_response_info:
                page.locator("#confirmBookmarkImport").click()
            confirm_response = confirm_response_info.value
            assert confirm_response.status == 200, (
                f"confirmation returned HTTP {confirm_response.status}"
            )
            confirmation = confirm_response.json()
            assert confirmation["imported_count"] == 2, confirmation
            assert confirmation["updated_count"] == 0, confirmation
            assert confirmation["skipped_count"] == 3, confirmation
            assert confirmation["invalid_count"] == 1, confirmation
            assert len(confirmation["clip_ids"]) == 2, confirmation
            assert confirmation["updated_clip_ids"] == [], confirmation
            assert confirmation["collections"] == [], confirmation
            page.wait_for_function(
                "() => document.querySelector('#bookmarkImportStatus').textContent"
                ".startsWith('导入完成：')"
            )
            assert page.locator("#bookmarkImportStatus").text_content().strip() == (
                "导入完成：新增 2 条，更新 0 条，跳过 3 条，其中无效或不支持 1 条。"
            )
            page.locator("#bookmarkImportReturn").click()
            page.locator("#homeView").wait_for(state="visible")
            cards = page.locator("#clipList .clip-card")
            assert cards.count() == 3, f"unexpected visible clip count: {cards.count()}"
            visible_clips = cards.evaluate_all(
                "cards => cards.map(card => ({"
                "title: card.querySelector('.clip-title')?.textContent.trim(),"
                "url: card.querySelector('.clip-source-link')?.getAttribute('href')"
                "}))"
            )
            visible_by_url = {clip["url"]: clip["title"] for clip in visible_clips}
            assert visible_by_url == EXPECTED_CLIPS, (
                f"unexpected visible clips: {visible_by_url}"
            )
            page.screenshot(path=str(artifacts / "confirmed-list.png"), full_page=True)
            assert not errors, f"browser errors detected: {'; '.join(errors)}"
            external_requests = [
                url for url in observed_requests
                if urlsplit(url).netloc != urlsplit(base_url).netloc
            ]
            assert external_requests == [], f"unexpected outbound browser requests: {external_requests}"
            return {
                "browser_version": browser.version,
                "chromium_executable": str(executable_path),
                "preview_response": preview,
                "confirmation_response": confirmation,
                "browser_requests": observed_requests,
            }
        finally:
            browser.close()


def main() -> None:
    if not __debug__:
        raise RuntimeError("Smoke verification requires Python assertions")
    temporary_path = Path(tempfile.mkdtemp(prefix="clipnest-bookmark-ci-recovery-"))
    artifacts = ROOT / "verification/browser-bookmark-import/recovery/real-browser"
    artifacts.mkdir(parents=True, exist_ok=True)
    html_path = temporary_path / "bookmarks.html"
    database_path = temporary_path / "clipnest.sqlite3"
    html_path.write_text(BOOKMARK_HTML, encoding="utf-8")
    server: subprocess.Popen[str] | None = None
    snapshots: dict[str, dict[str, tuple[tuple[Any, ...], ...]]] = {}
    evidence: dict[str, Any] = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": "temporary SQLite database",
        "bookmark_fixture": html_path.name,
        "checks": [],
    }

    try:
        server, base_url = start_server(database_path, artifacts / "server.log")
        seeded = request(base_url, "/api/clips", method="POST", payload=EXISTING_CLIP)
        assert seeded["url"] == EXISTING_URL, seeded
        assert seeded["tags"] == EXISTING_CLIP["tags"], seeded
        evidence["checks"].append("real app started against temporary SQLite and seeded a duplicate URL")

        snapshots["before_preview"] = database_snapshot(database_path)
        evidence.update(run_browser_check(base_url, html_path, database_path, artifacts))
        snapshots["after_preview_and_confirmation"] = database_snapshot(database_path)
        assert_api_and_database(base_url, database_path)
        assert request(base_url, f"/api/clips/{seeded['id']}") == seeded, (
            "confirmation changed the pre-existing clip"
        )
        payload = {"html": BOOKMARK_HTML, "folder_mode": "tags", "duplicate_mode": "skip"}
        repeated_preview = request(
            base_url, "/api/bookmark-import/preview", method="POST", payload=payload
        )
        for key, value in {
            "count": 4,
            "valid_count": 4,
            "total_count": 5,
            "new_count": 0,
            "existing_count": 3,
            "file_duplicate_count": 1,
            "duplicate_count": 4,
            "importable_count": 0,
            "invalid_count": 1,
        }.items():
            assert repeated_preview[key] == value, repeated_preview
        assert [bookmark["status"] for bookmark in repeated_preview["bookmarks"]] == (
            ["existing", "existing", "file_duplicate", "existing"]
        )
        repeated_confirmation = request(
            base_url, "/api/bookmark-import/confirm", method="POST", payload=payload
        )
        assert repeated_confirmation == {
            "imported_count": 0,
            "updated_count": 0,
            "skipped_count": 5,
            "invalid_count": 1,
            "clip_ids": [],
            "updated_clip_ids": [],
            "collections": [],
        }, repeated_confirmation
        snapshots["after_repeat"] = database_snapshot(database_path)
        assert snapshots["after_repeat"] == snapshots["after_preview_and_confirmation"], (
            "repeated preview or confirmation changed the complete SQLite snapshot"
        )
        assert_api_and_database(base_url, database_path)
        stop_server(server)
        server = None
        server, base_url = start_server(database_path, artifacts / "restart-server.log")
        assert_api_and_database(base_url, database_path)
        snapshots["after_restart"] = database_snapshot(database_path)
        assert snapshots["after_restart"] == snapshots["after_repeat"], (
            "server restart changed the complete SQLite snapshot"
        )
        evidence["repeated_preview_response"] = repeated_preview
        evidence["repeated_confirmation_response"] = repeated_confirmation
        evidence["checks"].extend(
            [
                "browser preview left the complete SQLite snapshot unchanged",
                "confirmation skipped in-database and in-file duplicates plus one invalid URL",
                "nested folder path persisted as a tag without creating collections",
                "UI, API, and SQLite records agree after confirmation",
                "re-import classified zero new, three existing, one file duplicate, and one invalid URL",
                "re-import and server restart left the complete SQLite snapshot unchanged",
                "browser emitted no outbound requests",
            ]
        )
        with sqlite3.connect(database_path) as connection:
            evidence["database_rows"] = {
                "clips": [
                    {"url": url, "title": title}
                    for url, title in connection.execute(
                        "SELECT url, title FROM clips ORDER BY url"
                    )
                ],
                "tags": [
                    {"url": url, "tag": tag}
                    for url, tag in connection.execute(
                        "SELECT clips.url, clip_tags.tag FROM clips "
                        "JOIN clip_tags ON clip_tags.clip_id = clips.id "
                        "ORDER BY clips.url, clip_tags.tag"
                    )
                ],
                "collections": connection.execute(
                    "SELECT id, name FROM collections ORDER BY id"
                ).fetchall(),
                "collection_memberships": connection.execute(
                    "SELECT collection_id, clip_id FROM clip_collections "
                    "ORDER BY collection_id, clip_id"
                ).fetchall(),
            }
        evidence["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        (artifacts / "database-snapshots.json").write_text(
            json.dumps(snapshots, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (artifacts / "database-verification.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print("PASS: browser bookmark preview did not modify SQLite")
        print("PASS: UI confirmation imported two nested-folder bookmarks and skipped three entries")
        print("PASS: API and SQLite contain the expected clips and tags, with no collections")
        print("PASS: re-import added or updated zero rows and restart preserved the complete database")
        print(f"Evidence: {artifacts}")
    finally:
        if server is not None:
            stop_server(server)


if __name__ == "__main__":
    main()
