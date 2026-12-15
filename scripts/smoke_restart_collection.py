#!/usr/bin/env python3
"""通过真实服务重启验证收藏集、搜索、重复链接与书签导出。"""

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
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
COLLECTION_NAME = "重启恢复验证集"
DUPLICATE_URL = "https://restart-duplicate.example.test/articles/RestartURLMarker-314159"
TITLE_MARKER = "RestartTitleMarker-271828"
NOTES_MARKER = "重启后可搜索的中文备注标记-收藏整理"
SOURCE_DOMAIN = "restart-duplicate.example.test"
UNIQUE_DOMAIN = "restart-unique.example.test"


class BookmarkDocumentParser(HTMLParser):
    """读取 Netscape HTML 书签文件夹名称和链接标题。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.folder_names: list[str] = []
        self.bookmarks: list[tuple[str, str]] = []
        self._in_heading = False
        self._heading_parts: list[str] = []
        self._in_anchor = False
        self._anchor_href = ""
        self._anchor_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "h3":
            self._in_heading = True
            self._heading_parts = []
        elif tag.lower() == "a":
            self._in_anchor = True
            self._anchor_href = dict(attrs).get("href") or ""
            self._anchor_parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "h3" and self._in_heading:
            self.folder_names.append("".join(self._heading_parts).strip())
            self._in_heading = False
        elif tag.lower() == "a" and self._in_anchor:
            title = "".join(self._anchor_parts).strip()
            self.bookmarks.append((self._anchor_href, title))
            self._in_anchor = False

    def handle_data(self, data: str) -> None:
        if self._in_heading:
            self._heading_parts.append(data)
        if self._in_anchor:
            self._anchor_parts.append(data)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def http_request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=10) as response:
            headers = {name.lower(): value for name, value in response.headers.items()}
            return response.status, headers, response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{method} {path} 返回 HTTP {error.code}: {details}") from error


def expect_json(
    base_url: str,
    path: str,
    expected_status: int,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, str]]:
    status, headers, body = http_request(base_url, path, method=method, payload=payload)
    assert status == expected_status, f"{method} {path} 返回 HTTP {status}"
    return json.loads(body.decode("utf-8")), headers


def stop_server(server: subprocess.Popen[str]) -> tuple[int, str]:
    if server.poll() is None:
        server.send_signal(signal.SIGINT)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    details = server.stderr.read() if server.stderr is not None else ""
    if server.stderr is not None:
        server.stderr.close()
    return int(server.returncode), details


def start_server(database_path: Path, port: int) -> tuple[subprocess.Popen[str], str]:
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "clipnest",
            "--db-path",
            str(database_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )

    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                exit_code, details = stop_server(server)
                raise RuntimeError(f"ClipNest 启动时退出，代码 {exit_code}：\n{details}")
            try:
                with urlopen(f"{base_url}/", timeout=1) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)

        exit_code, details = stop_server(server)
        raise RuntimeError(
            f"ClipNest 在 30 秒内未就绪，退出代码 {exit_code}：\n{details}"
        )
    except BaseException:
        if server.poll() is None:
            stop_server(server)
        raise


def create_fixture(base_url: str) -> tuple[int, dict[str, dict[str, Any]]]:
    collection, _ = expect_json(
        base_url,
        "/api/collections",
        201,
        method="POST",
        payload={"name": COLLECTION_NAME},
    )
    collection_id = int(collection["id"])

    fixture_payloads = {
        "duplicate_title": {
            "title": TITLE_MARKER,
            "url": DUPLICATE_URL,
            "notes": NOTES_MARKER,
            "content": "这条记录用于重启持久化检查。",
        },
        "duplicate_peer": {
            "title": "Restart duplicate peer marker",
            "url": DUPLICATE_URL,
            "notes": "重复链接的第二条记录。",
            "content": "重复链接组中的另一条记录。",
        },
        "unique": {
            "title": "Restart unique record marker",
            "url": f"https://{UNIQUE_DOMAIN}/articles/unique-record",
            "notes": "唯一链接记录。",
            "content": "收藏集导出与来源筛选的持久化样本。",
        },
    }
    clips: dict[str, dict[str, Any]] = {}
    for key, clip_payload in fixture_payloads.items():
        clip, _ = expect_json(
            base_url,
            "/api/clips",
            201,
            method="POST",
            payload={**clip_payload, "source_type": "link", "collection_id": collection_id},
        )
        clips[key] = clip
    return collection_id, clips


def assert_search(
    base_url: str,
    collection_id: int,
    query: str,
    expected_ids: set[int],
    expected_source: str,
) -> tuple[int, ...]:
    path = f"/api/clips?{urlencode({'collection': collection_id, 'q': query})}"
    clips, _ = expect_json(base_url, path, 200)
    actual_ids = {int(clip["id"]) for clip in clips}
    assert actual_ids == expected_ids, (
        f"q={query!r} 返回剪藏 ID {actual_ids!r}，预期 {expected_ids!r}"
    )
    assert all(expected_source in clip.get("match_sources", []) for clip in clips), (
        f"q={query!r} 未报告 {expected_source!r} 搜索来源：{clips!r}"
    )
    return tuple(sorted(actual_ids))


def verify_http_state(
    base_url: str,
    collection_id: int,
    clips: dict[str, dict[str, Any]],
    phase: str,
) -> dict[str, Any]:
    expected_ids = {int(clip["id"]) for clip in clips.values()}
    restored, _ = expect_json(base_url, "/api/clips", 200)
    restored_by_id = {int(clip["id"]): clip for clip in restored}
    assert set(restored_by_id) == expected_ids, (
        f"{phase}剪藏 ID 为 {set(restored_by_id)!r}，预期 {expected_ids!r}"
    )
    for key, expected_clip in clips.items():
        restored_clip = restored_by_id[int(expected_clip["id"])]
        assert restored_clip.get("notes") == expected_clip["notes"], (
            f"{phase}{key}中文备注未保持：{restored_clip.get('notes')!r}"
        )

    collection_clips, _ = expect_json(
        base_url, f"/api/clips?collection={collection_id}", 200
    )
    assert {int(clip["id"]) for clip in collection_clips} == expected_ids, (
        f"{phase}收藏集过滤未返回全部剪藏"
    )

    search_results = {
        "title": assert_search(
            base_url,
            collection_id,
            TITLE_MARKER,
            {int(clips["duplicate_title"]["id"])},
            "title",
        ),
        "url": assert_search(
            base_url,
            collection_id,
            "RestartURLMarker-314159",
            {int(clips["duplicate_title"]["id"]), int(clips["duplicate_peer"]["id"])},
            "url",
        ),
        "notes": assert_search(
            base_url,
            collection_id,
            NOTES_MARKER,
            {int(clips["duplicate_title"]["id"])},
            "notes",
        ),
    }

    domain_clips, _ = expect_json(
        base_url,
        f"/api/clips?{urlencode({'collection': collection_id, 'source': SOURCE_DOMAIN})}",
        200,
    )
    domain_ids = {int(clip["id"]) for clip in domain_clips}
    expected_domain_ids = {
        int(clips["duplicate_title"]["id"]),
        int(clips["duplicate_peer"]["id"]),
    }
    assert domain_ids == expected_domain_ids, f"来源域名筛选结果不正确：{domain_clips!r}"

    duplicate_response, _ = expect_json(base_url, "/api/clips/duplicates", 200)
    groups = duplicate_response.get("groups")
    assert isinstance(groups, list) and len(groups) == 1, (
        f"{phase}应有一组重复链接，实际为 {groups!r}"
    )
    group = groups[0]
    assert group.get("url") == DUPLICATE_URL and group.get("count") == 2, group
    duplicate_ids = {int(clip["id"]) for clip in group.get("clips", [])}
    expected_duplicate_ids = {
        int(clips["duplicate_title"]["id"]),
        int(clips["duplicate_peer"]["id"]),
    }
    assert duplicate_ids == expected_duplicate_ids, f"{phase}重复链接组内容不匹配：{group!r}"
    assert duplicate_response.get("duplicate_count") == 2, duplicate_response

    export_status, export_headers, export_body = http_request(
        base_url, f"/api/collections/{collection_id}/bookmarks.html"
    )
    assert export_status == 200, f"书签 HTML 导出返回 HTTP {export_status}"
    assert export_headers.get("content-type", "").startswith("text/html")
    assert export_headers.get("x-clipnest-invalid-url-count") == "0"
    parser = BookmarkDocumentParser()
    parser.feed(export_body.decode("utf-8"))
    assert COLLECTION_NAME in parser.folder_names, (
        f"导出文件缺少收藏集文件夹 {COLLECTION_NAME!r}"
    )
    expected_bookmarks = Counter(
        (clip["url"], clip["title"]) for clip in clips.values()
    )
    assert Counter(parser.bookmarks) == expected_bookmarks, (
        f"导出的书签内容不匹配：{parser.bookmarks!r}"
    )

    return {
        "clip_ids": tuple(sorted(expected_ids)),
        "search_results": search_results,
        "domain_ids": tuple(sorted(domain_ids)),
        "duplicate_groups": tuple(
            sorted(
                (
                    item["url"],
                    int(item["count"]),
                    tuple(sorted(int(clip["id"]) for clip in item["clips"])),
                )
                for item in groups
            )
        ),
        "export_bookmarks": tuple(sorted(Counter(parser.bookmarks).items())),
    }


def locate_chromium(playwright: Any) -> Path:
    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    executable_path = Path(executable or playwright.chromium.executable_path)
    browser_root = Path(
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright")
    )
    if executable_path.is_file():
        return executable_path

    candidates = sorted(
        [
            *browser_root.glob("chromium-*/chrome-linux/chrome"),
            *browser_root.glob("chromium-*/chrome-linux64/chrome"),
        ],
        key=lambda candidate: int(candidate.parent.parent.name.removeprefix("chromium-")),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    raise RuntimeError(
        f"未找到缓存的 Chromium 可执行文件，检查了 {executable_path} 和 {browser_root}"
    )


def verify_browser(
    base_url: str,
    collection_id: int,
    clips: dict[str, dict[str, Any]],
    expected_ids: set[int],
    screenshot_path: Path,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("浏览器检查需要 Python Playwright") from error

    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    browser_working_dir = screenshot_path.parent / "browser-runtime"
    browser_working_dir.mkdir(exist_ok=True)
    original_working_dir = Path.cwd()
    original_tmpdir = os.environ.get("TMPDIR")
    try:
        # Chromium creates a Unix-domain singleton socket under TMPDIR. Keep its
        # path short while still placing every temporary browser file in TMPDIR.
        os.chdir(browser_working_dir)
        os.environ["TMPDIR"] = "."
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(locate_chromium(playwright)),
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 1100})
                browser_errors: list[str] = []
                page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
                page.on(
                    "console",
                    lambda message: browser_errors.append(f"console.error: {message.text}")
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

                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#homeView").wait_for(state="visible")
                collection_button = page.locator(
                    '#collectionList button[data-action="select-collection"]'
                ).filter(has_text=COLLECTION_NAME)
                collection_button.wait_for(state="visible")
                assert collection_button.get_attribute("data-id") == str(collection_id)

                with page.expect_response(
                    lambda response: response.request.method == "GET"
                    and "/api/clips?collection=" in response.url
                    and str(collection_id) in response.url
                ) as collection_response:
                    page.locator("#collectionFilter").select_option(str(collection_id))
                assert collection_response.value.status == 200
                page.wait_for_function(
                    "expected => document.querySelectorAll('#clipList article.clip-card').length === expected",
                    arg=len(expected_ids),
                )
                page.locator("#clipList .duplicate-group").wait_for(state="visible")
                rendered_ids = {
                    int(value)
                    for value in page.locator(
                        "#clipList article.clip-card .clip-title[data-id]"
                    ).evaluate_all("titles => titles.map(title => title.dataset.id)")
                }
                assert rendered_ids == expected_ids, (
                    f"浏览器收藏集视图显示的剪藏 ID 为 {rendered_ids!r}，预期 {expected_ids!r}"
                )

                duplicate_group = page.locator("#clipList .duplicate-group")
                assert duplicate_group.count() == 1
                assert DUPLICATE_URL in duplicate_group.inner_text()
                rendered_duplicate_titles = set(
                    duplicate_group.locator(".duplicate-clip-title").all_inner_texts()
                )
                assert rendered_duplicate_titles == {
                    clips_title for clips_title in ("Restart duplicate peer marker", TITLE_MARKER)
                }, f"浏览器重复链接组内容不匹配：{rendered_duplicate_titles!r}"
                assert NOTES_MARKER in duplicate_group.inner_text(), (
                    "浏览器重复链接组未显示重启后保留的中文备注"
                )
                duplicate_help = page.locator("#clipList .duplicate-groups-help").inner_text()
                assert "系统不会自动删除或合并，请自行确认" in duplicate_help, duplicate_help
                page.screenshot(path=str(screenshot_path), full_page=True)

                with page.expect_response(
                    lambda response: response.request.method == "GET"
                    and f"/api/collections/{collection_id}/bookmarks.html" in response.url
                ) as export_response:
                    with page.expect_download() as export_download:
                        page.locator("#exportCollectionBookmarks").click()
                assert export_response.value.status == 200
                assert export_response.value.headers.get(
                    "x-clipnest-invalid-url-count"
                ) == "0"
                download = export_download.value
                expected_filename = f"bookmarks-{collection_id}.html"
                assert download.suggested_filename == expected_filename, (
                    f"收藏集 HTML 下载文件名为 {download.suggested_filename!r}，"
                    f"预期 {expected_filename!r}"
                )
                export_path = screenshot_path.parent / expected_filename
                download.save_as(str(export_path))
                parser = BookmarkDocumentParser()
                parser.feed(export_path.read_text(encoding="utf-8"))
                expected_bookmarks = Counter(
                    (url, title)
                    for url, title in (
                        (DUPLICATE_URL, TITLE_MARKER),
                        (DUPLICATE_URL, "Restart duplicate peer marker"),
                        (f"https://{UNIQUE_DOMAIN}/articles/unique-record", "Restart unique record marker"),
                    )
                )
                assert COLLECTION_NAME in parser.folder_names, (
                    f"浏览器下载的书签 HTML 缺少收藏集文件夹：{parser.folder_names!r}"
                )
                assert Counter(parser.bookmarks) == expected_bookmarks, (
                    f"浏览器下载的书签 HTML 内容不匹配：{parser.bookmarks!r}"
                )

                source_filter = page.locator("#sourceFilter")
                with page.expect_response(
                    lambda response: response.request.method == "GET"
                    and "/api/clips?" in response.url
                    and f"source={SOURCE_DOMAIN}" in response.url
                ) as source_response:
                    source_filter.fill(SOURCE_DOMAIN)
                assert source_response.value.status == 200
                page.wait_for_function(
                    "() => document.querySelectorAll('#clipList article.clip-card').length === 2"
                )
                source_ids = {
                    int(value)
                    for value in page.locator(
                        "#clipList article.clip-card .clip-title[data-id]"
                    ).evaluate_all("titles => titles.map(title => title.dataset.id)")
                }
                expected_duplicate_ids = {
                    int(clips["duplicate_title"]["id"]),
                    int(clips["duplicate_peer"]["id"]),
                }
                assert source_ids == expected_duplicate_ids, (
                    f"浏览器来源域名筛选结果为 {source_ids!r}，预期 {expected_duplicate_ids!r}"
                )
                duplicate_group = page.locator("#clipList .duplicate-group")
                assert duplicate_group.count() == 1
                assert "2 条收藏" in duplicate_group.inner_text()
                assert "系统不会自动删除或合并，请自行确认" in page.locator(
                    "#clipList .duplicate-groups-help"
                ).inner_text()

                query = page.locator("#queryFilter")
                with page.expect_response(
                    lambda response: response.request.method == "GET"
                    and "/api/clips?" in response.url
                    and "q=" in response.url
                ) as search_response:
                    query.fill(NOTES_MARKER)
                assert search_response.value.status == 200
                page.wait_for_function(
                    "() => document.querySelectorAll('#clipList article.clip-card').length === 1"
                )
                assert TITLE_MARKER in page.locator(
                    "#clipList article.clip-card .clip-title"
                ).inner_text()
                assert not browser_errors, f"浏览器检测到错误：{browser_errors!r}"
            finally:
                browser.close()
    finally:
        os.chdir(original_working_dir)
        if original_tmpdir is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = original_tmpdir


def assert_database_state(database_path: Path, expected_clip_count: int) -> None:
    with sqlite3.connect(database_path) as connection:
        collection_count = connection.execute(
            "SELECT COUNT(*) FROM collections"
        ).fetchone()[0]
        clip_count = connection.execute("SELECT COUNT(*) FROM clips").fetchone()[0]
        membership_count = connection.execute(
            "SELECT COUNT(*) FROM clip_collections"
        ).fetchone()[0]
    assert collection_count == 1, f"SQLite 收藏集数量为 {collection_count}"
    assert clip_count == expected_clip_count, f"SQLite 剪藏数量为 {clip_count}"
    assert membership_count == expected_clip_count, (
        f"SQLite 收藏集成员数量为 {membership_count}"
    )


def report_http_state(phase: str, state: dict[str, Any]) -> None:
    exported_bookmarks = sum(count for _, count in state["export_bookmarks"])
    print(
        f"{phase} HTTP 核验通过：{len(state['clip_ids'])} 条收藏，"
        f"标题/网址/中文备注搜索 {len(state['search_results'])} 项，"
        f"域名筛选 {len(state['domain_ids'])} 条，"
        f"重复分组 {len(state['duplicate_groups'])} 组，"
        f"HTML 导出 {exported_bookmarks} 条。"
    )


def main() -> None:
    output_dir = Path(tempfile.mkdtemp(prefix="clipnest-restart-collection-output-"))
    screenshot_path = output_dir / "collection-after-restart.png"
    with tempfile.TemporaryDirectory(prefix="clipnest-restart-collection-db-") as temp_dir:
        database_path = Path(temp_dir) / "clipnest.sqlite3"
        port = free_port()
        server: subprocess.Popen[str] | None = None
        try:
            server, base_url = start_server(database_path, port)
            initial_clips, _ = expect_json(base_url, "/api/clips", 200)
            assert initial_clips == [], "临时数据库启动时应为空"
            collection_id, clips = create_fixture(base_url)
            assert len(clips) == 3
            assert_database_state(database_path, expected_clip_count=len(clips))
            before_state = verify_http_state(
                base_url, collection_id, clips, phase="重启前"
            )
            report_http_state("重启前", before_state)

            exit_code, details = stop_server(server)
            server = None
            assert exit_code == 0, f"第一次 ClipNest 退出代码为 {exit_code}：\n{details}"

            server, base_url = start_server(database_path, port)
            after_state = verify_http_state(
                base_url, collection_id, clips, phase="重启后"
            )
            assert after_state == before_state, (
                f"重启前后 HTTP 结果不一致：前={before_state!r}，后={after_state!r}"
            )
            report_http_state("重启后", after_state)
            verify_browser(
                base_url,
                collection_id,
                clips,
                set(after_state["clip_ids"]),
                screenshot_path,
            )

            exit_code, details = stop_server(server)
            server = None
            assert exit_code == 0, f"第二次 ClipNest 退出代码为 {exit_code}：\n{details}"
            assert_database_state(database_path, expected_clip_count=len(clips))
            print(
                "通过：同一临时 SQLite 数据库经服务重启后，收藏数量、中文备注、"
                "标题/网址/备注搜索、来源域名筛选、重复分组与书签 HTML 导出均保持一致。"
            )
            print(f"浏览器截图：{screenshot_path}")
        finally:
            if server is not None:
                stop_server(server)


if __name__ == "__main__":
    main()
