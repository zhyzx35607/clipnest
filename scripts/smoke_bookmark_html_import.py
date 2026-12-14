#!/usr/bin/env python3
"""Smoke-test bookmark HTML import through a live ClipNest server."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
BOOKMARK_HTML = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>ClipNest HTML import smoke</TITLE>
<H1>Bookmarks</H1>
<DL><p>
  <DT><H3>Projects</H3>
  <DL><p>
    <DT><A HREF="https://docs.example.test/import-smoke">Import smoke guide</A>
    <DT><H3>Research</H3>
    <DL><p>
      <DT><A HREF="https://papers.example.test/import-smoke">Research smoke note</A>
    </DL><p>
  </DL><p>
  <DT><H3>Archive</H3>
  <DL><p>
    <DT><A HREF="https://docs.example.test/import-smoke">Duplicate smoke guide</A>
    <DT><A HREF="javascript:alert(1)">Unsafe smoke entry</A>
  </DL><p>
</DL><p>
"""
EXPECTED_CLIPS = {
    "https://docs.example.test/import-smoke": "Import smoke guide",
    "https://papers.example.test/import-smoke": "Research smoke note",
}
EXPECTED_TAGS = {
    "https://docs.example.test/import-smoke": {"Projects"},
    "https://papers.example.test/import-smoke": {"Projects / Research"},
}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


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


def assert_imported_list(base_url: str) -> None:
    clips = request(base_url, "/api/clips")
    by_url = {clip["url"]: clip["title"] for clip in clips}
    assert by_url == EXPECTED_CLIPS, f"unexpected saved clips: {by_url}"

    collections = request(base_url, "/api/collections")
    assert collections == [], f"tag-mode import should not create collections: {collections}"
    tags_by_url = {clip["url"]: set(clip["tags"]) for clip in clips}
    assert tags_by_url == EXPECTED_TAGS, f"unexpected saved tags: {tags_by_url}"


def assert_sqlite_persistence(database_path: Path) -> None:
    with sqlite3.connect(database_path) as connection:
        clips = dict(connection.execute("SELECT url, title FROM clips").fetchall())
        tags: dict[str, set[str]] = {url: set() for url in clips}
        for url, tag in connection.execute(
            "SELECT clips.url, clip_tags.tag "
            "FROM clips JOIN clip_tags ON clip_tags.clip_id = clips.id"
        ):
            tags[url].add(tag)
        collections = connection.execute("SELECT name FROM collections").fetchall()
    assert clips == EXPECTED_CLIPS, f"SQLite clips differ from expected: {clips}"
    assert tags == EXPECTED_TAGS, f"SQLite tags differ from expected: {tags}"
    assert collections == [], f"tag-mode import should not create collections: {collections}"


def assert_browser_import(base_url: str, html_path: Path) -> None:
    run_browser_check(base_url, "import", html_path)


def assert_browser_imported_list(base_url: str) -> None:
    run_browser_check(base_url, "list")


def run_browser_check(base_url: str, mode: str, html_path: Path | None = None) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required for the browser import smoke check"
        ) from error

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
        browser = chromium.launch(
            headless=True,
            executable_path=str(executable_path),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
            page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
            page.on(
                "response",
                lambda response: errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )

            def assert_imported_list() -> None:
                page.wait_for_function(
                    "expectedCount => "
                    "document.querySelectorAll('#clipList .clip-card').length === expectedCount",
                    arg=len(EXPECTED_CLIPS),
                )
                clips = page.locator("#clipList .clip-card").evaluate_all(
                    "cards => cards.map(card => ({"
                    "title: card.querySelector('.clip-title')?.textContent.trim(),"
                    "url: card.querySelector('.clip-source-link')?.getAttribute('href')"
                    "}))"
                )
                clips_by_url = {clip["url"]: clip["title"] for clip in clips}
                assert clips_by_url == EXPECTED_CLIPS, (
                    "the visible clip list should contain imported bookmarks; "
                    f"got {clips_by_url}"
                )

            if mode == "import":
                if html_path is None:
                    raise ValueError("html_path is required for import mode")
                page.goto(f"{base_url}/?settings=1", wait_until="domcontentloaded")
                assert page.locator("#bookmarkImportFolderMode").input_value() == "tags"
                page.locator("#bookmarkImportFile").set_input_files(
                    str(html_path.resolve())
                )
                page.wait_for_function(
                    "() => !document.querySelector('#previewBookmarkImport').disabled"
                )
                page.locator("#previewBookmarkImport").click()
                page.wait_for_function(
                    "() => document.querySelector('#bookmarkImportStatus').textContent"
                    ".startsWith('预览已完成；')"
                )

                summary = page.locator("#bookmarkImportSummary").text_content()
                assert summary == (
                    "4 个书签 · 2 个可导入 · 1 个重复项（重复项将跳过） · 1 个无效项"
                ), f"unexpected preview summary: {summary}"
                duplicate = page.locator(".bookmark-import-item").filter(
                    has_text="Duplicate smoke guide"
                )
                assert duplicate.count() == 1
                assert duplicate.locator(".bookmark-import-item-status").text_content() == (
                    "重复，将跳过"
                )
                assert duplicate.locator(
                    ".bookmark-import-item-folders"
                ).text_content() == "文件夹：Archive"
                research = page.locator(".bookmark-import-item").filter(
                    has_text="Research smoke note"
                )
                assert research.locator(
                    ".bookmark-import-item-folders"
                ).text_content() == "文件夹：Projects / Research"
                unsafe = page.locator(".bookmark-import-item").filter(
                    has_text="Unsafe smoke entry"
                )
                assert unsafe.locator(".bookmark-import-item-status").text_content() == (
                    "无效，无法导入"
                )

                before_confirm = page.evaluate(
                    """async () => {
                      const response = await fetch('/api/clips');
                      if (!response.ok) throw new Error(`GET /api/clips returned ${response.status}`);
                      return response.json();
                    }"""
                )
                assert len(before_confirm) == 0, (
                    "preview must not import bookmarks before confirmation"
                )

                page.locator("#confirmBookmarkImport").click()
                page.wait_for_function(
                    "() => document.querySelector('#bookmarkImportStatus').textContent"
                    ".startsWith('导入完成：')"
                )
                assert page.locator("#bookmarkImportStatus").text_content().strip() == (
                    "导入完成：新增 2 条，更新 0 条，跳过 2 条。"
                )

                page.locator("#bookmarkImportReturn").click()
                page.locator("#homeView").wait_for(state="visible")
                assert_imported_list()
            else:
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#homeView").wait_for(state="visible")
                assert_imported_list()

            assert not errors, f"browser errors detected: {'; '.join(errors)}"
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-html-import-") as directory:
        temporary_path = Path(directory)
        html_path = temporary_path / "bookmarks.html"
        database_path = temporary_path / "clipnest.sqlite3"
        html_path.write_text(BOOKMARK_HTML, encoding="utf-8")

        server, base_url = start_server(database_path)
        try:
            assert_browser_import(base_url, html_path)
            assert_imported_list(base_url)
        finally:
            details = stop_server(server)
            if details.strip():
                print(details, file=sys.stderr)

        assert_sqlite_persistence(database_path)

        restarted_server, restarted_url = start_server(database_path)
        try:
            assert_browser_imported_list(restarted_url)
            assert_imported_list(restarted_url)
        finally:
            details = stop_server(restarted_server)
            if details.strip():
                print(details, file=sys.stderr)

    print("Bookmark HTML import preview, deduplication, tags, list, and restart persistence passed")


if __name__ == "__main__":
    main()
