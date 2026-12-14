#!/usr/bin/env python3
"""Smoke-test bookmark HTML export through a live ClipNest server."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
COLLECTION_NAMES = ("Bookmark Export Smoke One", "Bookmark Export Smoke Two")
EXPECTED_BOOKMARKS = [
    (COLLECTION_NAMES[0], "First smoke article", "https://example.test/export-smoke-first"),
    (COLLECTION_NAMES[1], "Second smoke article", "https://example.test/export-smoke-second"),
    ("未分类", "Unclassified smoke article", "https://example.test/export-smoke-unclassified"),
]
TEXT_ONLY_TITLE = "Text-only smoke item"
UNSELECTED_TITLE = "Unselected smoke article"


class BookmarkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.folder_headings: list[str] = []
        self.bookmarks: list[tuple[tuple[str, ...], str, str | None]] = []
        self._dl_depth = 0
        self._folder_by_depth: dict[int, str] = {}
        self._pending_folder: str | None = None
        self._heading_parts: list[str] | None = None
        self._active_link: tuple[str | None, list[str], tuple[str, ...]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "h3":
            self._heading_parts = []
        elif tag == "dl":
            self._dl_depth += 1
            if self._pending_folder is not None:
                self._folder_by_depth[self._dl_depth] = self._pending_folder
                self._pending_folder = None
        elif tag == "a":
            folder_path = tuple(
                self._folder_by_depth[depth]
                for depth in sorted(self._folder_by_depth)
                if depth <= self._dl_depth
            )
            self._active_link = (dict(attrs).get("href"), [], folder_path)

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self._heading_parts is not None:
            folder_name = "".join(self._heading_parts)
            self.folder_headings.append(folder_name)
            self._pending_folder = folder_name
            self._heading_parts = None
        elif tag == "a" and self._active_link is not None:
            url, title_parts, folder_path = self._active_link
            self.bookmarks.append((folder_path, "".join(title_parts), url))
            self._active_link = None
        elif tag == "dl" and self._dl_depth:
            self._folder_by_depth.pop(self._dl_depth, None)
            self._dl_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._heading_parts is not None:
            self._heading_parts.append(data)
        if self._active_link is not None:
            self._active_link[1].append(data)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request_bytes(
    base_url: str,
    path: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> tuple[bytes, dict[str, str]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urlopen(request, timeout=15) as response:
            headers = {name.lower(): value for name, value in response.headers.items()}
            return response.read(), headers
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned {error.code}: {details}") from error


def request_json(
    base_url: str,
    path: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> Any:
    content, _ = request_bytes(base_url, path, method, body)
    return json.loads(content) if content else None


def create_clip(
    base_url: str,
    title: str,
    url: str | None = None,
    collection_id: int | None = None,
) -> int:
    body: dict[str, Any] = {
        "title": title,
        "source_type": "link" if url else "text",
    }
    if url:
        body["url"] = url
    else:
        body["content"] = "This note has no exportable web URL."
    if collection_id is not None:
        body["collection_id"] = collection_id
    response = request_json(base_url, "/api/clips", "POST", body)
    assert isinstance(response, dict) and isinstance(response.get("id"), int), (
        f"bookmark creation returned an unexpected response: {response}"
    )
    return response["id"]


def selected_export_path(clip_ids: list[int]) -> str:
    query = urlencode([("clip_ids", clip_id) for clip_id in clip_ids])
    return f"/api/bookmarks.html?{query}"


def parse_bookmarks(content: bytes | str) -> BookmarkParser:
    parser = BookmarkParser()
    parser.feed(content.decode("utf-8") if isinstance(content, bytes) else content)
    return parser


def assert_exported_bookmarks(parser: BookmarkParser) -> None:
    expected_folders = [*COLLECTION_NAMES, "未分类"]
    expected_entries = [
        ((folder_name,), title, url)
        for folder_name, title, url in EXPECTED_BOOKMARKS
    ]
    assert parser.folder_headings == expected_folders, (
        f"unexpected exported folder headings: {parser.folder_headings}"
    )
    assert parser.bookmarks == expected_entries, (
        f"unexpected exported bookmark folder structure: {parser.bookmarks}"
    )
    assert all(title != TEXT_ONLY_TITLE for _, title, _ in parser.bookmarks), (
        "text-only bookmarks must be omitted from the HTML export"
    )
    assert all(title != UNSELECTED_TITLE for _, title, _ in parser.bookmarks), (
        "unselected bookmarks must be omitted from the HTML export"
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


def locate_chromium(playwright: Any) -> Path:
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
    return executable_path


def assert_browser_download(
    base_url: str, clip_titles: list[str], download_path: Path
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required for the browser export smoke check"
        ) from error

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(locate_chromium(playwright)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
            errors: list[str] = []
            export_requests: list[str] = []
            page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
            page.on(
                "console",
                lambda message: errors.append(f"console error: {message.text}")
                if message.type == "error"
                else None,
            )
            page.on(
                "response",
                lambda response: errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.on(
                "request",
                lambda request: export_requests.append(request.url)
                if "/api/bookmarks.html?" in request.url
                else None,
            )

            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#homeView").wait_for(state="visible")
            page.wait_for_function(
                "expectedCount => "
                "document.querySelectorAll('#clipList .clip-card').length === expectedCount",
                arg=len(clip_titles) + 1,
            )
            for title in clip_titles:
                page.get_by_label(f"选择“{title}”用于导出", exact=True).check()

            export_button = page.locator("#exportSelectedBookmarks")
            export_button.wait_for(state="visible")
            assert export_button.is_enabled(), "selected bookmark export should be enabled"
            with page.expect_download(timeout=15000) as download_info:
                export_button.click()
            download = download_info.value
            assert download.suggested_filename == "bookmarks-selected.html", (
                f"unexpected download filename: {download.suggested_filename}"
            )
            download.save_as(str(download_path))
            page.wait_for_function(
                "() => document.querySelector('#successNotice').textContent.includes('1 个无效链接')"
            )
            assert export_requests, "the list-selection export route was not requested"
            assert not errors, f"browser errors detected: {'; '.join(errors)}"
        finally:
            browser.close()


def assert_import_roundtrip(base_url: str, html_content: str) -> None:
    result = request_json(
        base_url,
        "/api/bookmark-import/confirm",
        "POST",
        {
            "html": html_content,
            "folder_mode": "collections",
            "duplicate_mode": "skip",
        },
    )
    assert isinstance(result, dict), f"bookmark import returned an unexpected response: {result}"
    assert result.get("imported_count") == len(EXPECTED_BOOKMARKS), (
        f"unexpected imported bookmark count: {result}"
    )
    assert result.get("updated_count") == 0 and result.get("skipped_count") == 0, (
        f"unexpected import roundtrip update/skip counts: {result}"
    )

    collections = request_json(base_url, "/api/collections")
    assert isinstance(collections, list), f"collection listing failed: {collections}"
    collection_names_by_id = {
        int(collection["id"]): str(collection["name"]) for collection in collections
    }
    assert set(collection_names_by_id.values()) == {
        *COLLECTION_NAMES,
        "未分类",
    }, f"roundtrip created unexpected collections: {collection_names_by_id}"

    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list), f"bookmark listing failed: {clips}"
    clips_by_url = {clip.get("url"): clip for clip in clips}
    expected_by_url = {url: (folder, title) for folder, title, url in EXPECTED_BOOKMARKS}
    assert set(clips_by_url) == set(expected_by_url), (
        f"roundtrip bookmarks differ from export: {clips_by_url}"
    )
    for url, (folder_name, title) in expected_by_url.items():
        clip = clips_by_url[url]
        assert clip.get("title") == title, f"roundtrip title differs for {url}: {clip}"
        clip_collection_names = {
            collection_names_by_id[int(collection_id)]
            for collection_id in clip.get("collection_ids", [])
        }
        assert clip_collection_names == {folder_name}, (
            f"roundtrip folder differs for {url}: {clip_collection_names}"
        )


def run_smoke() -> None:
    temporary_directory = os.environ.get("TMPDIR") or None
    with tempfile.TemporaryDirectory(
        prefix="clipnest-bookmark-export-", dir=temporary_directory
    ) as directory:
        temporary_path = Path(directory)
        database_path = temporary_path / "clipnest.sqlite3"
        download_path = temporary_path / "bookmarks-selected.html"
        server, base_url = start_server(database_path)
        try:
            collections = []
            for name in COLLECTION_NAMES:
                collection = request_json(
                    base_url,
                    "/api/collections",
                    "POST",
                    {"name": name},
                )
                assert isinstance(collection, dict) and isinstance(
                    collection.get("id"), int
                ), f"collection creation returned an unexpected response: {collection}"
                collections.append(collection)

            selected_clip_ids: list[int] = []
            selected_titles: list[str] = []
            for folder_name, title, url in EXPECTED_BOOKMARKS:
                collection_id = next(
                    (
                        int(collection["id"])
                        for collection in collections
                        if collection["name"] == folder_name
                    ),
                    None,
                )
                clip_id = create_clip(base_url, title, url, collection_id)
                selected_clip_ids.append(clip_id)
                selected_titles.append(title)

            text_only_clip_id = create_clip(
                base_url,
                TEXT_ONLY_TITLE,
                collection_id=int(collections[0]["id"]),
            )
            selected_clip_ids.append(text_only_clip_id)
            selected_titles.append(TEXT_ONLY_TITLE)
            create_clip(
                base_url,
                UNSELECTED_TITLE,
                "https://example.test/export-smoke-unselected",
                int(collections[0]["id"]),
            )

            path = selected_export_path([*selected_clip_ids, selected_clip_ids[0]])
            content, headers = request_bytes(base_url, path)
            assert headers.get("content-type") == "text/html; charset=utf-8", (
                f"export returned unexpected content type: {headers.get('content-type')}"
            )
            assert headers.get("x-clipnest-invalid-url-count") == "1", (
                "export should report one omitted text-only bookmark; got "
                f"{headers.get('x-clipnest-invalid-url-count')}"
            )
            assert_exported_bookmarks(parse_bookmarks(content))

            assert_browser_download(base_url, selected_titles, download_path)
            downloaded_html = download_path.read_text(encoding="utf-8")
            assert_exported_bookmarks(parse_bookmarks(downloaded_html))
        finally:
            stop_server(server)

        roundtrip_database_path = temporary_path / "roundtrip.sqlite3"
        roundtrip_server, roundtrip_base_url = start_server(roundtrip_database_path)
        try:
            assert_import_roundtrip(roundtrip_base_url, downloaded_html)
        finally:
            stop_server(roundtrip_server)


if __name__ == "__main__":
    run_smoke()
    print(
        "PASS: selected bookmark HTML export preserved collection folders, "
        "unclassified bookmarks, invalid URL counts, and import roundtrip"
    )
