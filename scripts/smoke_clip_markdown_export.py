#!/usr/bin/env python3
"""通过真实 ClipNest 页面验证已选剪藏与筛选结果的 Markdown 导出。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from smoke_code_snippet_preview import (
    chromium_executable,
    stop_server,
)


ROOT = Path(__file__).resolve().parents[1]
SERVER_START_TIMEOUT_SECONDS = 30
SEARCH_TERM = "CLIP-MD-SMOKE"
NO_MATCH_TERM = "NO-SUCH-CLIP-MARKDOWN-SMOKE"
NO_FETCH_TERM = "CLIP-MD-MISSING-BODY-NO-FETCH"
EXPORT_BUTTON = "#downloadFilteredMarkdown"
SELECTED_EXPORT_BUTTON = "#downloadSelectedMarkdown"
EMPTY_SELECTION_HINT = "请先勾选要导出的剪藏"
EMPTY_FILTER_STATUS = "当前筛选结果为空，暂无可导出的 Markdown。"
SOURCE_DOMAIN = "docs.example.test"
SNAPSHOT_SEARCH_TERM = "快照正文检索词"
SNAPSHOT_CONTENT = f"只有离线快照保存了这段中文正文：{SNAPSHOT_SEARCH_TERM}。"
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
ADDITIONAL_CLIPS = (
    {
        "title": f"匹配但未勾选的中文收藏 {SEARCH_TERM}",
        "url": "https://other.example.test/matching-but-unselected",
        "content": "This matching but unselected body must not be exported.",
    },
    {
        "title": f"只有链接，没有正文 {SEARCH_TERM}",
        "url": "https://docs.example.test/link-without-saved-body",
        "content": "",
    },
    {
        "title": "原网站离线仍可导出的中文内容",
        "url": "https://docs.example.test/unavailable-original-source",
        "content": f"已保存的中文正文包含 {SEARCH_TERM}。\n原网站不可访问时也应原样导出。",
    },
)


def snapshot_database(database_path: Path) -> dict[str, tuple[tuple[Any, ...], ...]]:
    with sqlite3.connect(database_path) as connection:
        tables = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        return {
            name: tuple(
                tuple(row)
                for row in connection.execute(
                    f'SELECT * FROM "{name.replace(chr(34), chr(34) * 2)}" ORDER BY rowid'
                )
            )
            for (name,) in tables
        }


@contextmanager
def snapshot_source() -> Iterator[str]:
    class SnapshotPageHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = (
                "<!doctype html><html><head><meta charset='utf-8'>"
                "<title>本地快照来源</title></head><body>"
                f"<article><p>{SNAPSHOT_CONTENT}</p></article></body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), SnapshotPageHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/saved-offline-page"
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)


def start_no_fetch_source() -> tuple[ThreadingHTTPServer, threading.Thread, str, list[str]]:
    requests: list[str] = []

    class NoFetchHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            body = b"This response must never be fetched during export."
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), NoFetchHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    return (
        server,
        server_thread,
        f"http://127.0.0.1:{server.server_port}/must-not-fetch",
        requests,
    )


def markdown_text(value: str) -> str:
    normalized = value.replace("\r", " ").replace("\n", " ")
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>])", r"\\\1", normalized)


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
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
            content = response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} 返回 HTTP {error.code}: {details}"
        ) from error
    return json.loads(content.decode("utf-8"))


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
) -> dict[str, Any]:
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

    request_json(base_url, "/api/templates")
    before_clips = list_clips(base_url, archived="all")
    before_database = snapshot_database(database_path)
    assert_empty_export_rejected(base_url)
    downloaded = download_markdown(base_url, [clip["id"] for clip in active_matches])
    downloaded_path = directory / "selected-clips.md"
    downloaded_path.write_bytes(downloaded)
    markdown = downloaded_path.read_text(encoding="utf-8")
    assert markdown.encode("utf-8") == downloaded
    assert "共 2 条内容" in markdown

    assert_markdown(markdown, active_matches)

    for excluded in (
        "已归档 CLIP-MD-SMOKE",
        "Archived body should not be exported.",
        "不匹配的收藏",
        "Unrelated body.",
    ):
        assert excluded not in markdown, excluded

    assert list_clips(base_url, archived="all") == before_clips
    assert snapshot_database(database_path) == before_database
    return {
        "exported_clip_ids": [clip["id"] for clip in active_matches],
        "download_bytes": len(downloaded),
        "empty_export_status": 422,
        "archive_filters_verified": True,
        "clips_unchanged": True,
    }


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
        f"保存 {clip['title']!r} 返回 HTTP {response.status}："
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
        if clip["content"]:
            assert f"### 已保存正文\n\n{clip['content']}" in markdown, clip
        else:
            notice = {
                "web": "未保存网页正文。",
                "link": "仅保存了链接，未保存网页正文。",
            }.get(clip["source_type"], "未保存正文。")
            assert f"### 已保存内容\n\n{notice}" in markdown, clip

    excluded_clip = next(clip for clip in CLIPS if clip["title"] == "不匹配的收藏")
    for excluded in (
        excluded_clip["title"],
        excluded_clip["url"],
        excluded_clip["content"],
    ):
        assert excluded not in markdown, excluded


def wait_for_results(
    page: Any,
    count: int,
    source: str = "",
    expected_ids: list[int] | None = None,
) -> list[int]:
    page.wait_for_function(
        "expected => { const list = document.querySelector('#clipList'); const ids = [...(list?.querySelectorAll('input[data-clip-id]') ?? [])].map(element => Number(element.dataset.clipId)); return document.querySelector('#resultCount')?.textContent.trim() === `找到 ${expected.count} 条剪藏` && !list?.querySelector('.loading') && ids.length === expected.count && (!expected.ids || JSON.stringify(ids) === JSON.stringify(expected.ids)); }",
        arg={"count": count, "ids": expected_ids},
    )
    page.wait_for_function(
        "expected => document.querySelector('#sourceFilterStatus')?.textContent.trim() === expected",
        arg=f"来源网站：{source or '全部'}",
    )
    return page.locator("#clipList input[data-clip-id]").evaluate_all(
        "elements => elements.map(element => Number(element.dataset.clipId))"
    )


def assert_empty_selection(page: Any) -> None:
    assert page.locator(SELECTED_EXPORT_BUTTON).is_disabled()
    assert EMPTY_SELECTION_HINT in page.locator("#bulkExportStatus").inner_text()
    assert page.locator("#clipList input[data-clip-id]:checked").count() == 0
    assert page.locator("#clearExportSelection").is_disabled()
    assert not page.locator("#selectAllVisible").is_checked()
    assert not page.locator("#selectAllVisible").evaluate(
        "element => element.indeterminate"
    )


def assert_unreachable(url: str) -> None:
    try:
        with urlopen(url, timeout=2):
            raise AssertionError(f"快照来源应已离线：{url}")
    except (URLError, TimeoutError, OSError):
        return


def launch_server(database_path: Path) -> tuple[subprocess.Popen[str], str]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = int(listener.getsockname()[1])
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part
        for part in (str(ROOT / "src"), environment.get("PYTHONPATH", ""))
        if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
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
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    return server, base_url


def wait_for_server(server: subprocess.Popen[str], base_url: str) -> None:
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError("ClipNest 服务启动期间已退出。")
        try:
            with urlopen(f"{base_url}/api/clips", timeout=2) as response:
                if response.status == 200:
                    return
        except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
            time.sleep(0.1)
    raise RuntimeError(
        f"ClipNest 服务在 {SERVER_START_TIMEOUT_SECONDS} 秒内未就绪。"
    )


def start_server(database_path: Path) -> tuple[subprocess.Popen[str], str]:
    server, base_url = launch_server(database_path)
    try:
        wait_for_server(server, base_url)
    except BaseException:
        stop_server(server)
        raise
    return server, base_url


@contextmanager
def browser_temporary_directory() -> Iterator[dict[str, str]]:
    original_directory = Path.cwd()
    os.chdir(Path(tempfile.gettempdir()).resolve())
    try:
        yield {**os.environ, "TMPDIR": "."}
    finally:
        os.chdir(original_directory)


def run_browser_smoke(
    base_url: str, database_path: Path, download_directory: Path
) -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "需要 Python Playwright；请先安装仓库依赖，并准备已缓存的 Chromium 浏览器。"
        ) from error

    with browser_temporary_directory() as browser_environment:
        with sync_playwright() as playwright:
            executable = chromium_executable(playwright.chromium).resolve()
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(executable),
                args=["--no-sandbox", "--disable-dev-shm-usage"],
                env=browser_environment,
            )
            browser_errors: list[str] = []
            nonlocal_requests: list[str] = []
            export_payloads: list[dict[str, Any]] = []
            context = None
            page = None
            no_fetch_server: ThreadingHTTPServer | None = None
            no_fetch_thread: threading.Thread | None = None
            no_fetch_requests: list[str] = []
            try:
                context = browser.new_context(accept_downloads=True)
                page = context.new_page()
                local_host = urlparse(base_url).hostname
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

                def record_request(request: Any) -> None:
                    parsed = urlparse(request.url)
                    if parsed.scheme in {"http", "https"} and parsed.hostname not in {
                        local_host,
                        "localhost",
                    }:
                        nonlocal_requests.append(request.url)
                    if (
                        request.url.endswith("/api/bundle-export/download")
                        and request.method == "POST"
                    ):
                        export_payloads.append(request.post_data_json)

                page.on("request", record_request)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#clipForm").wait_for(state="visible")
                page.wait_for_function(
                    "() => !document.querySelector('#clipList .loading')"
                )
                page.wait_for_load_state("networkidle")

                (
                    no_fetch_server,
                    no_fetch_thread,
                    no_fetch_url,
                    no_fetch_requests,
                ) = start_no_fetch_source()
                saved_clips = [
                    save_clip_in_ui(page, clip) for clip in (*CLIPS, *ADDITIONAL_CLIPS)
                ]
                saved_clips.append(
                    save_clip_in_ui(
                        page,
                        {
                            "title": f"缺少正文不得抓取 {NO_FETCH_TERM}",
                            "url": no_fetch_url,
                            "content": "",
                        },
                    )
                )
                assert len({clip["id"] for clip in saved_clips}) == 7, saved_clips
                clips_by_id = {clip["id"]: clip for clip in saved_clips}
                source_clip = {
                    "title": "仅有离线快照的中文文章",
                    "url": "",
                    "content": "",
                }
                with snapshot_source() as source_url:
                    source_clip["url"] = source_url
                    snapshot_clip = save_clip_in_ui(page, source_clip)
                    saved_snapshot = request_json(
                        base_url,
                        f"/api/clips/{snapshot_clip['id']}/snapshot",
                        method="POST",
                    )
                    assert saved_snapshot.get("content") == SNAPSHOT_CONTENT, (
                        saved_snapshot
                    )
                    stored_snapshot_clip = request_json(
                        base_url, f"/api/clips/{snapshot_clip['id']}"
                    )
                    assert stored_snapshot_clip["content"] == "", stored_snapshot_clip
                    source_host = urlparse(source_url).hostname
                    assert source_host is not None
                assert_unreachable(source_url)
                clips_by_id[snapshot_clip["id"]] = snapshot_clip

                page.locator("#queryFilter").fill(SEARCH_TERM)
                wait_for_results(page, 5)
                removed_clip = saved_clips[3]
                survivor_clip = saved_clips[0]
                for clip in (removed_clip, survivor_clip):
                    page.locator(
                        f'#clipList input[data-clip-id="{clip["id"]}"]'
                    ).check()
                request_json(
                    base_url,
                    f"/api/clips/{removed_clip['id']}",
                    method="PATCH",
                    payload={"title": "暂时不匹配的中文收藏"},
                )
                page.locator('#filterForm button[type="submit"]').click()
                pruned_ids = wait_for_results(page, 4)
                assert removed_clip["id"] not in pruned_ids, pruned_ids
                checked_after_pruning = page.locator(
                    "#clipList input[data-clip-id]:checked"
                ).evaluate_all(
                    "elements => elements.map(element => Number(element.dataset.clipId))"
                )
                assert checked_after_pruning == [survivor_clip["id"]], checked_after_pruning
                assert "已选 1 条" in page.locator("#bulkExportStatus").inner_text()
                request_json(
                    base_url,
                    f"/api/clips/{removed_clip['id']}",
                    method="PATCH",
                    payload={"title": removed_clip["title"]},
                )
                page.locator('#filterForm button[type="submit"]').click()
                wait_for_results(page, 5)
                assert not page.locator(
                    f'#clipList input[data-clip-id="{removed_clip["id"]}"]'
                ).is_checked()
                assert page.locator(
                    f'#clipList input[data-clip-id="{survivor_clip["id"]}"]'
                ).is_checked()
                page.locator("#clearExportSelection").click()
                assert_empty_selection(page)

                request_json(base_url, "/api/templates")
                clips_before_export = snapshot_database(database_path)
                before_snapshot_path = download_directory.parent / "sqlite-before.json"
                before_snapshot_path.write_text(
                    json.dumps(clips_before_export, ensure_ascii=False, indent=2, default=_json_default),
                    encoding="utf-8",
                )

                page.locator("#queryFilter").fill(SEARCH_TERM)
                search_ids = wait_for_results(page, 5)
                expected_search_ids = {clip["id"] for clip in saved_clips if SEARCH_TERM in clip["title"] or SEARCH_TERM in clip["content"]}
                assert set(search_ids) == expected_search_ids, search_ids
                page.screenshot(path=str(download_directory / "01-search.png"), full_page=True)

                page.locator("#sourceFilter").fill(SOURCE_DOMAIN)
                source_ids = wait_for_results(page, 4, SOURCE_DOMAIN)
                expected_source_ids = {
                    saved_clips[index]["id"] for index in (0, 1, 4, 5)
                }
                assert set(source_ids) == expected_source_ids, source_ids
                source_links = page.locator(".clip-card .clip-source-link").evaluate_all(
                    "elements => elements.map(element => element.href)"
                )
                assert set(source_links) == {
                    clips_by_id[clip_id]["url"] for clip_id in source_ids
                }, source_links

                selected_ids = [
                    saved_clips[0]["id"],
                    saved_clips[5]["id"],
                    saved_clips[4]["id"],
                ]
                for clip_id in selected_ids:
                    page.locator(
                        f'#clipList input[data-clip-id="{clip_id}"]'
                    ).check()
                checked_ids = page.locator(
                    "#clipList input[data-clip-id]:checked"
                ).evaluate_all(
                    "elements => elements.map(element => Number(element.dataset.clipId))"
                )
                assert set(checked_ids) == set(selected_ids), checked_ids
                assert "已选 3 条" in page.locator("#bulkExportStatus").inner_text()
                selected_button = page.locator(SELECTED_EXPORT_BUTTON)
                assert selected_button.is_enabled()
                assert page.locator("#selectAllVisible").evaluate(
                    "element => element.indeterminate"
                )
                page.screenshot(path=str(download_directory / "02-selected.png"), full_page=True)

                def perform_download(
                    selector: str,
                    filename: str,
                    expected_ids: list[int],
                ) -> tuple[str, bytes, dict[str, Any]]:
                    button = page.locator(selector)
                    assert button.count() == 1, selector
                    assert button.is_enabled(), f"{selector} 不应禁用"
                    with page.expect_response(
                        lambda response: response.url.endswith(
                            "/api/bundle-export/download"
                        )
                        and response.request.method == "POST",
                        timeout=15000,
                    ) as response_info:
                        with page.expect_download() as download_info:
                            button.click()
                    response = response_info.value
                    assert response.status == 200, (
                        f"Markdown 导出返回 HTTP {response.status}：{response.url}"
                    )
                    content_type = response.header_value("content-type") or ""
                    assert content_type.startswith("text/markdown"), content_type
                    disposition = response.header_value("content-disposition") or ""
                    assert "attachment" in disposition.lower(), disposition
                    expected_payload = {
                        "clip_ids": expected_ids,
                        "template_ids": [],
                        "format": "markdown",
                    }
                    payload = response.request.post_data_json
                    assert payload == expected_payload, (payload, expected_payload)
                    response_bytes = response.body()
                    markdown = response_bytes.decode("utf-8")
                    assert_markdown(markdown, [clips_by_id[clip_id] for clip_id in expected_ids])
                    download = download_info.value
                    assert download.suggested_filename == "收藏导出.md", download.suggested_filename
                    download_path = download_directory / filename
                    download.save_as(download_path)
                    assert download_path.is_file(), download_path
                    assert download_path.read_bytes() == response_bytes
                    return markdown, response_bytes, {
                        "payload": payload,
                        "status": response.status,
                        "content_type": content_type,
                        "content_disposition": disposition,
                        "suggested_filename": download.suggested_filename,
                        "file": str(download_path),
                        "bytes": len(response_bytes),
                    }

                selected_markdown, _, selected_export = perform_download(
                    SELECTED_EXPORT_BUTTON, "selected-order.md", selected_ids
                )
                for clip in (*saved_clips, snapshot_clip):
                    if clip["id"] in selected_ids:
                        continue
                    for value in (clip["title"], clip["url"], clip["content"]):
                        if value:
                            assert value not in selected_markdown, value

                filtered_markdown_status = page.locator(
                    "#filteredMarkdownExportStatus"
                ).inner_text()
                assert "当前筛选结果共 4 条剪藏" in filtered_markdown_status, filtered_markdown_status
                filtered_markdown, _, filtered_export = perform_download(
                    EXPORT_BUTTON, "filtered-source.md", source_ids
                )
                assert all(
                    clips_by_id[clip_id]["content"] in filtered_markdown
                    for clip_id in source_ids
                    if clips_by_id[clip_id]["content"]
                )
                assert len(export_payloads) == 2, export_payloads

                page.locator("#sourceFilter").fill("other.example.test")
                other_ids = wait_for_results(page, 1, "other.example.test")
                assert other_ids == [saved_clips[3]["id"]], other_ids
                assert_empty_selection(page)
                assert len(export_payloads) == 2, export_payloads
                page.screenshot(path=str(download_directory / "03-other-domain.png"), full_page=True)

                page.locator("#clearFilters").click()
                all_ids = wait_for_results(page, 8)
                assert set(all_ids) == set(clips_by_id), all_ids
                assert_empty_selection(page)
                page.locator(
                    f'#clipList input[data-clip-id="{saved_clips[0]["id"]}"]'
                ).check()
                assert page.locator(SELECTED_EXPORT_BUTTON).is_enabled()
                page.locator("#clearExportSelection").click()
                assert_empty_selection(page)
                assert len(export_payloads) == 2, export_payloads

                page.locator("#queryFilter").fill(SNAPSHOT_SEARCH_TERM)
                page.locator("#sourceFilter").fill(source_host)
                snapshot_ids = wait_for_results(page, 1, source_host)
                assert snapshot_ids == [snapshot_clip["id"]], snapshot_ids
                page.locator(
                    f'#clipList input[data-clip-id="{snapshot_clip["id"]}"]'
                ).check()
                page.screenshot(path=str(download_directory / "04-snapshot-only.png"), full_page=True)
                expected_snapshot_clip = {
                    **snapshot_clip,
                    "content": SNAPSHOT_CONTENT,
                }
                clips_by_id[snapshot_clip["id"]] = expected_snapshot_clip
                _, _, snapshot_export = perform_download(
                    SELECTED_EXPORT_BUTTON,
                    "snapshot-only.md",
                    [snapshot_clip["id"]],
                )
                assert_unreachable(source_url)
                assert len(export_payloads) == 3, export_payloads

                page.locator("#queryFilter").fill(NO_FETCH_TERM)
                page.locator("#sourceFilter").fill(source_host)
                missing_body_ids = wait_for_results(
                    page, 1, source_host, [saved_clips[6]["id"]]
                )
                assert missing_body_ids == [saved_clips[6]["id"]], missing_body_ids
                assert_empty_selection(page)
                page.locator(
                    f'#clipList input[data-clip-id="{saved_clips[6]["id"]}"]'
                ).check()
                _, _, missing_body_export = perform_download(
                    SELECTED_EXPORT_BUTTON,
                    "missing-body-no-fetch.md",
                    [saved_clips[6]["id"]],
                )
                assert no_fetch_requests == [], no_fetch_requests
                missing_body_markdown = Path(missing_body_export["file"]).read_text(
                    encoding="utf-8"
                )
                assert_markdown(missing_body_markdown, [saved_clips[6]])
                assert "This response must never be fetched" not in Path(
                    missing_body_export["file"]
                ).read_text(encoding="utf-8")
                unchanged_missing_body_clip = request_json(
                    base_url, f"/api/clips/{saved_clips[6]['id']}"
                )
                assert unchanged_missing_body_clip["content"] == "", (
                    unchanged_missing_body_clip
                )
                assert len(export_payloads) == 4, export_payloads

                page.locator("#queryFilter").fill(NO_MATCH_TERM)
                empty_ids = wait_for_results(page, 0, source_host)
                assert empty_ids == [], empty_ids
                assert_empty_selection(page)
                assert page.locator(EXPORT_BUTTON).is_disabled()
                assert EMPTY_FILTER_STATUS == page.locator(
                    "#filteredMarkdownExportStatus"
                ).inner_text().strip()
                page.locator(EXPORT_BUTTON).evaluate("button => button.click()")
                page.locator(SELECTED_EXPORT_BUTTON).evaluate(
                    "button => button.click()"
                )
                page.wait_for_timeout(100)
                assert len(export_payloads) == 4, export_payloads
                page.screenshot(path=str(download_directory / "05-empty.png"), full_page=True)

                page.locator("#clearFilters").click()
                final_ids = wait_for_results(page, 8)
                assert set(final_ids) == set(clips_by_id), final_ids
                final_snapshot_clip = request_json(
                    base_url, f"/api/clips/{snapshot_clip['id']}"
                )
                assert final_snapshot_clip["content"] == "", final_snapshot_clip
                clips_after_export = snapshot_database(database_path)
                after_snapshot_path = download_directory.parent / "sqlite-after.json"
                after_snapshot_path.write_text(
                    json.dumps(
                        clips_after_export,
                        ensure_ascii=False,
                        indent=2,
                        default=_json_default,
                    ),
                    encoding="utf-8",
                )
                assert clips_after_export == clips_before_export, (
                    "Markdown 导出或筛选修改了数据库表。"
                )
                assert not browser_errors, "检测到浏览器错误：\n" + "\n".join(browser_errors)
                assert not nonlocal_requests, "检测到非本地浏览器请求：\n" + "\n".join(nonlocal_requests)
                return {
                    "saved_clip_ids": [clip["id"] for clip in saved_clips],
                    "snapshot_clip_id": snapshot_clip["id"],
                    "search_match_ids": search_ids,
                    "source_match_ids": source_ids,
                    "selected_ids_in_click_order": selected_ids,
                    "selection_pruning_verified": True,
                    "selection_after_pruning": checked_after_pruning,
                    "filter_change_cleared_selection": True,
                    "other_domain_match_ids": other_ids,
                    "snapshot_match_ids": snapshot_ids,
                    "missing_body_match_ids": missing_body_ids,
                    "missing_body_fetch_requests": no_fetch_requests,
                    "missing_body_record_unchanged": unchanged_missing_body_clip[
                        "content"
                    ]
                    == "",
                    "export_payloads": export_payloads,
                    "exports": {
                        "selected": selected_export,
                        "filtered": filtered_export,
                        "snapshot": snapshot_export,
                        "missing_body": missing_body_export,
                    },
                    "database_unchanged": True,
                    "browser_errors": browser_errors,
                    "nonlocal_requests": nonlocal_requests,
                }
            except BaseException:
                if page is not None:
                    try:
                        page.screenshot(
                            path=str(download_directory / "failure.png"),
                            full_page=True,
                        )
                    except Exception:
                        pass
                raise
            finally:
                if context is not None:
                    context.close()
                browser.close()
                if no_fetch_server is not None:
                    no_fetch_server.shutdown()
                    no_fetch_server.server_close()
                if no_fetch_thread is not None:
                    no_fetch_thread.join(timeout=5)


def _json_default(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"bytes_hex": value.hex()}
    return str(value)


def create_workspace(artifacts_directory: str | None) -> tuple[Path, tempfile.TemporaryDirectory[str] | None]:
    temp_root = Path(tempfile.gettempdir()).resolve()
    if artifacts_directory is None:
        temporary_workspace = tempfile.TemporaryDirectory(
            prefix="smoke-clip-markdown-", dir=temp_root
        )
        return Path(temporary_workspace.name).resolve(), temporary_workspace
    requested_parent = Path(artifacts_directory).expanduser().resolve()
    try:
        requested_parent.relative_to(temp_root)
    except ValueError as error:
        raise ValueError(
            f"--artifacts-dir 必须位于临时根目录 {temp_root} 内"
        ) from error
    requested_parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(
        tempfile.mkdtemp(prefix="run-", dir=requested_parent)
    ).resolve()
    return workspace, None


def _stop_logged_server(server: Any, log_path: Path, label: str) -> int:
    details = stop_server(server)
    returncode = server.poll()
    assert returncode is not None, f"{label} 服务仍在运行"
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(
            f"--- {label} 服务 ---\n进程编号：{server.pid}\n实际退出码：{returncode}\n"
        )
        log_file.write(details or "标准错误输出为空。\n")
        if details and not details.endswith("\n"):
            log_file.write("\n")
    if details.strip():
        print(f"{label} 服务输出：\n{details}", file=sys.stderr)
    return returncode


def remove_database(database_path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        database_path.with_name(database_path.name + suffix).unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示帮助信息并退出")
    parser.add_argument(
        "--artifacts-dir",
        metavar="目录",
        help="在 TMPDIR 内指定父目录，以独立的 run-* 子目录保留验证证据",
    )
    arguments = parser.parse_args()
    workspace, temporary_workspace = create_workspace(arguments.artifacts_dir)
    workspace.mkdir(parents=True, exist_ok=True)
    verification: dict[str, Any] = {
        "workspace": str(workspace),
        "success": False,
        "server_returncodes": {},
    }
    log_path = workspace / "server.log"
    log_path.write_text("", encoding="utf-8")
    try:
        api_workspace = workspace / "api"
        api_workspace.mkdir()
        api_database_path = api_workspace / "clipnest.sqlite3"
        server, api_base_url = start_server(api_database_path)
        try:
            verification["api"] = verify_api_export(
                api_base_url, api_database_path, api_workspace
            )
        finally:
            verification["server_returncodes"]["api"] = _stop_logged_server(
                server, log_path, "API"
            )
            remove_database(api_database_path)
            assert_unreachable(api_base_url)

        ui_workspace = workspace / "ui"
        ui_workspace.mkdir()
        database_path = ui_workspace / "clipnest.sqlite3"
        download_directory = ui_workspace / "downloads"
        download_directory.mkdir()
        server, base_url = start_server(database_path)
        try:
            verification["browser"] = run_browser_smoke(
                base_url, database_path, download_directory
            )
        finally:
            verification["server_returncodes"]["ui"] = _stop_logged_server(
                server, log_path, "UI"
            )
            remove_database(database_path)
            assert_unreachable(base_url)
        verification["success"] = True
        (workspace / "verification.json").write_text(
            json.dumps(verification, ensure_ascii=False, indent=2, default=_json_default),
            encoding="utf-8",
        )
        print(
            "ClipNest Markdown 烟测通过：已验证 API 筛选、同条件刷新勾选修剪、"
            "已选与筛选结果下载、离线快照导出、空状态及数据库不变。"
        )
        if arguments.artifacts_dir:
            print(f"验证证据：{workspace}")
    except BaseException as error:
        verification["failure"] = f"{type(error).__name__}: {error}"
        (workspace / "verification.json").write_text(
            json.dumps(verification, ensure_ascii=False, indent=2, default=_json_default),
            encoding="utf-8",
        )
        raise
    finally:
        if temporary_workspace is not None:
            temporary_workspace.cleanup()


if __name__ == "__main__":
    main()
