#!/usr/bin/env python3
"""Smoke-test selected bookmark HTML export through a live ClipNest server.

The check intentionally uses only Python's standard library for the client side.
It exercises the HTTP API directly, so it does not require a browser or
Playwright installation.
"""

from __future__ import annotations

import json
import os
import signal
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
SERVER_START_TIMEOUT_SECONDS = 30

COLLECTIONS = ("Smoke Reading", "Smoke Reference")
BOOKMARKS = (
    {
        "collection": COLLECTIONS[0],
        "title": "Smoke article one",
        "url": "https://example.test/clipnest/smoke-one?source=html",
    },
    {
        "collection": COLLECTIONS[1],
        "title": "Smoke article two",
        "url": "https://example.test/clipnest/smoke-two",
    },
    {
        "collection": None,
        "title": "Smoke article without a collection",
        "url": "https://example.test/clipnest/smoke-unclassified",
    },
)
UNSELECTED_BOOKMARK = {
    "title": "Smoke article excluded from export",
    "url": "https://example.test/clipnest/smoke-unselected",
}


class BookmarkHTMLParser(HTMLParser):
    """Collect Netscape bookmark links and their containing folder paths."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.folder_headings: list[str] = []
        self.bookmarks: list[tuple[tuple[str, ...], str, str | None]] = []
        self._dl_depth = 0
        self._folders_by_depth: dict[int, str] = {}
        self._pending_folder: str | None = None
        self._heading_parts: list[str] | None = None
        self._active_link: tuple[str | None, list[str], tuple[str, ...]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() == "h3":
            self._heading_parts = []
            return
        if tag.casefold() == "dl":
            self._dl_depth += 1
            if self._pending_folder is not None:
                self._folders_by_depth[self._dl_depth] = self._pending_folder
                self._pending_folder = None
            return
        if tag.casefold() == "a":
            href = dict(attrs).get("href")
            folder_path = tuple(
                self._folders_by_depth[depth]
                for depth in sorted(self._folders_by_depth)
                if depth <= self._dl_depth
            )
            self._active_link = (href, [], folder_path)

    def handle_endtag(self, tag: str) -> None:
        normalized_tag = tag.casefold()
        if normalized_tag == "h3" and self._heading_parts is not None:
            folder_name = "".join(self._heading_parts)
            self.folder_headings.append(folder_name)
            self._pending_folder = folder_name
            self._heading_parts = None
            return
        if normalized_tag == "a" and self._active_link is not None:
            url, title_parts, folder_path = self._active_link
            self.bookmarks.append((folder_path, "".join(title_parts), url))
            self._active_link = None
            return
        if normalized_tag == "dl" and self._dl_depth:
            self._folders_by_depth.pop(self._dl_depth, None)
            self._dl_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._heading_parts is not None:
            self._heading_parts.append(data)
        if self._active_link is not None:
            self._active_link[1].append(data)


def reserve_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[str]) -> str:
    """Stop the child process and return its captured stderr for diagnostics."""

    if server.poll() is None:
        server.send_signal(signal.SIGINT)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
    if server.stderr is None or server.stderr.closed:
        return ""
    details = server.stderr.read()
    server.stderr.close()
    return details


def start_server(database_path: Path) -> tuple[subprocess.Popen[str], str]:
    """Start Uvicorn against an isolated database and wait for the HTTP API."""

    port = reserve_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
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

    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                details = stop_server(server)
                raise RuntimeError(f"ClipNest server failed to start:\n{details}")
            try:
                with urlopen(f"{base_url}/api/clips", timeout=2) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        details = stop_server(server)
        raise RuntimeError(
            "ClipNest server did not become ready within "
            f"{SERVER_START_TIMEOUT_SECONDS} seconds:\n{details}"
        )
    except BaseException:
        stop_server(server)
        raise


def request_bytes(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[bytes, dict[str, str]]:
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
            headers = {name.lower(): value for name, value in response.headers.items()}
            return response.read(), headers
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} returned HTTP {error.code}: {details}"
        ) from error


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    content, _ = request_bytes(base_url, path, method=method, payload=payload)
    return json.loads(content) if content else None


def create_collection(base_url: str, name: str) -> int:
    created = request_json(
        base_url,
        "/api/collections",
        method="POST",
        payload={"name": name},
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("name") == name, created
    return created["id"]


def create_clip(
    base_url: str,
    *,
    title: str,
    url: str,
    collection_id: int | None = None,
) -> int:
    payload: dict[str, Any] = {
        "title": title,
        "url": url,
        "source_type": "link",
        "content": "Smoke-test content with no credentials or private data.",
    }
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
    assert created.get("url") == url, created
    return created["id"]


def selected_export_path(clip_ids: list[int]) -> str:
    query = urlencode([("clip_ids", clip_id) for clip_id in clip_ids])
    return f"/api/bookmarks.html?{query}"


def parse_bookmarks(content: bytes) -> BookmarkHTMLParser:
    parser = BookmarkHTMLParser()
    parser.feed(content.decode("utf-8"))
    parser.close()
    return parser


def assert_export(parser: BookmarkHTMLParser, expected: list[tuple[str, str, str]]) -> None:
    expected_entries = [((folder,), title, url) for folder, title, url in expected]
    expected_folders = list(dict.fromkeys(folder for folder, _, _ in expected))
    assert parser.folder_headings == expected_folders, parser.folder_headings
    assert parser.bookmarks == expected_entries, parser.bookmarks


def run_smoke() -> tuple[int, int]:
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-html-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            collection_ids = {
                name: create_collection(base_url, name) for name in COLLECTIONS
            }
            selected_ids: list[int] = []
            expected_entries: list[tuple[str, str, str]] = []
            for bookmark in BOOKMARKS:
                collection_name = bookmark["collection"]
                collection_id = (
                    collection_ids[collection_name] if collection_name is not None else None
                )
                clip_id = create_clip(
                    base_url,
                    title=bookmark["title"],
                    url=bookmark["url"],
                    collection_id=collection_id,
                )
                selected_ids.append(clip_id)
                expected_entries.append(
                    (collection_name or "未分类", bookmark["title"], bookmark["url"])
                )
            create_clip(
                base_url,
                title=UNSELECTED_BOOKMARK["title"],
                url=UNSELECTED_BOOKMARK["url"],
                collection_id=collection_ids[COLLECTIONS[0]],
            )

            clips_before = request_json(base_url, "/api/clips")
            collections_before = request_json(base_url, "/api/collections")
            assert isinstance(clips_before, list), clips_before
            assert isinstance(collections_before, list), collections_before

            content, headers = request_bytes(
                base_url,
                selected_export_path(selected_ids),
            )
            assert headers.get("content-type") == "text/html; charset=utf-8", headers
            assert headers.get("content-disposition") == (
                "attachment; filename=bookmarks-selected.html"
            ), headers
            assert headers.get("x-clipnest-invalid-url-count") == "0", headers
            assert_export(parse_bookmarks(content), expected_entries)

            clips_after = request_json(base_url, "/api/clips")
            collections_after = request_json(base_url, "/api/collections")
            assert clips_after == clips_before, "bookmark export mutated clip API state"
            assert collections_after == collections_before, (
                "bookmark export mutated collection API state"
            )
            return len(selected_ids), len(expected_entries)
        finally:
            details = stop_server(server)
            if details.strip():
                print(details.rstrip(), file=sys.stderr)


def main() -> None:
    selected_count, exported_count = run_smoke()
    print(
        "PASS: selected bookmark HTML export preserved "
        f"collection folders for {exported_count} bookmarks without mutating "
        f"the API state ({selected_count} selected clips)"
    )


if __name__ == "__main__":
    main()
