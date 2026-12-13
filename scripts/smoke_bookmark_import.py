#!/usr/bin/env python3
"""Exercise bookmark import through the running app and its library UI."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
BOOKMARK_FILE = ROOT / "examples" / "bookmarks.html"
EXISTING_URL = "https://already.example.test/guide"


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(
    base_url: str,
    path: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> Any:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urlopen(req, timeout=15) as response:
            content = response.read()
            return json.loads(content) if content else None
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned {error.code}: {details}") from error


def wait_for_server(base_url: str, server: subprocess.Popen[str]) -> None:
    for _ in range(300):
        if server.poll() is not None:
            raise RuntimeError(f"FastAPI server exited during startup:\n{server.stderr.read()}")
        try:
            with urlopen(f"{base_url}/", timeout=2):
                return
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    raise RuntimeError("FastAPI server did not become ready within 30 seconds")


def stop_server(server: subprocess.Popen[str]) -> str:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    stderr = server.stderr.read() if server.stderr is not None else ""
    if server.stderr is not None:
        server.stderr.close()
    return stderr


def assert_preview(
    preview: dict[str, Any], expected_count: int, expected_duplicate_count: int
) -> list[dict[str, Any]]:
    bookmarks = preview.get("bookmarks")
    assert isinstance(bookmarks, list), f"preview should return bookmarks; got {preview}"
    assert preview.get("count") == expected_count, (
        f"preview should contain {expected_count} bookmarks; got {preview}"
    )
    expected_importable_count = expected_count - expected_duplicate_count
    assert preview.get("importable_count") == expected_importable_count, (
        f"preview should mark {expected_importable_count} bookmarks as importable; got {preview}"
    )
    assert preview.get("duplicate_count") == expected_duplicate_count, (
        f"preview should identify {expected_duplicate_count} duplicate bookmarks; got {preview}"
    )
    visible_duplicate_count = sum(bool(bookmark.get("duplicate")) for bookmark in bookmarks)
    assert visible_duplicate_count == expected_duplicate_count, (
        f"preview should mark {expected_duplicate_count} duplicate rows; got {bookmarks}"
    )
    return bookmarks


def assert_library(
    base_url: str,
    bookmarks: list[dict[str, Any]],
    existing_url: str | None,
) -> dict[str, Any] | None:
    clips = request(base_url, "/api/clips")
    urls = [clip["url"] for clip in clips]
    expected_urls = {bookmark["url"] for bookmark in bookmarks}
    assert len(clips) == len(expected_urls), f"unexpected clip count: {clips}"
    assert set(urls) == expected_urls, f"unexpected imported URLs: {urls}"
    assert len(urls) == len(set(urls)), f"duplicate URLs were imported: {urls}"

    collections = request(base_url, "/api/collections")
    collection_by_name = {item["name"]: item for item in collections}
    expected_members: dict[str, set[str]] = {}
    imported_bookmarks = []
    imported_urls: set[str] = set()
    for bookmark in bookmarks:
        if bookmark["url"] == existing_url or bookmark["url"] in imported_urls:
            continue
        imported_urls.add(bookmark["url"])
        imported_bookmarks.append(bookmark)
    for bookmark in imported_bookmarks:
        folder_name = " / ".join(bookmark["folders"])
        if folder_name:
            expected_members.setdefault(folder_name, set()).add(bookmark["url"])
    assert set(collection_by_name) == set(expected_members), (
        f"unexpected imported collections: {collection_by_name}"
    )

    for folder_name, expected_urls_in_folder in expected_members.items():
        collection_id = collection_by_name[folder_name]["id"]
        member_clips = request(
            base_url, f"/api/clips?{urlencode({'collection': collection_id})}"
        )
        member_urls = {clip["url"] for clip in member_clips}
        assert expected_urls_in_folder <= member_urls, (
            f"{expected_urls_in_folder} should be visible in folder {folder_name}: {member_urls}"
        )

    if not imported_bookmarks:
        return None

    target = imported_bookmarks[0]
    search_results = request(
        base_url, f"/api/clips?{urlencode({'q': target['url']})}"
    )
    assert any(clip["url"] == target["url"] for clip in search_results), (
        f"imported bookmark should be searchable: {search_results}"
    )
    return target


def browser_smoke(
    base_url: str,
    input_file: Path,
    target: dict[str, Any],
    duplicate: dict[str, Any],
    expected_count: int,
    expected_duplicate_count: int,
    expected_import_count: int,
) -> None:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("Node.js is required for the browser import smoke check")

    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, inputFile, title, url, duplicateTitle, folderPath,
  expectedCount, expectedDuplicateCount, expectedImportCount] = process.argv.slice(1);

(async () => {
  const errors = [];
  let executable = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || chromium.executablePath();
  if (!fs.existsSync(executable)) {
    const browserRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || '/root/.cache/ms-playwright';
    const candidates = fs.readdirSync(browserRoot)
      .filter(name => name.startsWith('chromium-'))
      .sort((left, right) => Number(right.slice(9)) - Number(left.slice(9)))
      .flatMap(name => [
        path.join(browserRoot, name, 'chrome-linux', 'chrome'),
        path.join(browserRoot, name, 'chrome-linux64', 'chrome')
      ]);
    executable = candidates.find(candidate => fs.existsSync(candidate));
    if (!executable) throw new Error(`No cached Chromium executable found in ${browserRoot}`);
  }
  const browser = await chromium.launch({
    headless: true,
    executablePath: executable,
    args: ['--no-sandbox', '--disable-dev-shm-usage']
  });
  try {
    const page = await browser.newPage();
    page.on('console', message => {
      if (message.type() === 'error') errors.push(`console.error: ${message.text()}`);
    });
    page.on('pageerror', error => errors.push(`pageerror: ${error.message}`));
    page.on('response', response => {
      if (response.status() >= 500) errors.push(`HTTP ${response.status()}: ${response.url()}`);
    });
    await page.goto(`${baseUrl}/?settings=1`);
    await page.locator('#bookmarkImportFile').setInputFiles(inputFile);
    await page.waitForFunction(() => !document.querySelector('#previewBookmarkImport').disabled);
    await page.locator('#previewBookmarkImport').click();
    const summary = page.locator('#bookmarkImportSummary');
    await summary.waitFor({ state: 'visible' });
    assert.equal(await summary.textContent(),
      `${expectedCount} 个书签 · ${expectedCount - expectedDuplicateCount} 个可导入 · ${expectedDuplicateCount} 个重复项（确认时跳过）`);
    assert.equal(await page.locator('.bookmark-import-item-status.is-duplicate').count(),
      Number(expectedDuplicateCount));
    const duplicateItem = page.locator('.bookmark-import-item').filter({ hasText: duplicateTitle });
    assert.equal(await duplicateItem.count(), 1);
    assert.equal(await duplicateItem.locator('.bookmark-import-item-folders').textContent(),
      `文件夹：${folderPath}`);
    assert.equal((await page.locator('#bookmarkImportStatus').textContent()).trim(),
      '预览已完成；确认前不会写入剪藏。');
    const beforeConfirm = await page.evaluate(async () => {
      const response = await fetch('/api/clips');
      if (!response.ok) throw new Error(`GET /api/clips returned ${response.status}`);
      return response.json();
    });
    assert.equal(beforeConfirm.length, 1, 'preview must not import bookmarks before confirmation');
    await page.locator('#confirmBookmarkImport').click();
    const status = page.locator('#bookmarkImportStatus');
    await page.waitForFunction(
      () => document.querySelector('#bookmarkImportStatus').textContent.startsWith('导入完成：')
    );
    assert.equal((await status.textContent()).trim(),
      `导入完成：已导入 ${expectedImportCount} 条，跳过 ${expectedDuplicateCount} 条。`);

    await page.locator('#bookmarkImportReturn').click();
    await page.locator('#homeView').waitFor({ state: 'visible' });
    await page.locator('#queryFilter').fill(url);
    await page.locator('#filterForm').evaluate(form => form.requestSubmit());
    const result = page.locator('#clipList .clip-title').filter({ hasText: title });
    await result.waitFor({ state: 'visible' });
    assert.equal(await page.locator('#clipList .clip-card').count(), 1);
    await result.click();
    await page.locator('#detailDialog[open]').waitFor({ state: 'visible' });
    assert.equal((await page.locator('#detailTitle').textContent()).trim(), title);
    assert.equal(await page.locator('#detailBody a.detail-url').getAttribute('href'), url);
    assert.deepEqual(errors, [], `browser errors detected: ${errors.join('; ')}`);
    console.log(`Browser upload, ${expectedCount}-item preview, ${expectedDuplicateCount} duplicate, confirmation, search, and opening checks passed`);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    available = subprocess.run(
        [node, "-e", "require.resolve(process.env.CLIPNEST_PLAYWRIGHT_MODULE)"],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=10,
    )
    if available.returncode != 0:
        raise RuntimeError(
            "Playwright is required for the browser import smoke check; install it in the environment"
        )
    result = subprocess.run(
        [
            node,
            "-e",
            browser_script,
            base_url,
            str(input_file.resolve()),
            str(target["title"]),
            str(target["url"]),
            str(duplicate["title"]),
            " / ".join(duplicate["folders"]),
            str(expected_count),
            str(expected_duplicate_count),
            str(expected_import_count),
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError("Browser import smoke check failed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=BOOKMARK_FILE,
        help=f"Netscape bookmark HTML to import (default: {BOOKMARK_FILE})",
    )
    arguments = parser.parse_args()
    bookmark_html = arguments.input.read_text(encoding="utf-8-sig")
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-import-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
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
        try:
            wait_for_server(base_url, server)
            payload = {"html": bookmark_html, "folder_mode": "collections"}
            initial_preview = request(
                base_url, "/api/bookmark-import/preview", "POST", payload
            )
            bookmarks = assert_preview(
                initial_preview,
                initial_preview.get("count", -1),
                initial_preview.get("duplicate_count", -1),
            )
            bookmark_urls = {bookmark["url"] for bookmark in bookmarks}
            existing_url = (
                EXISTING_URL
                if EXISTING_URL in bookmark_urls
                else bookmarks[0]["url"]
                if bookmarks
                else None
            )
            if existing_url is not None:
                existing_bookmark = next(
                    bookmark for bookmark in bookmarks if bookmark["url"] == existing_url
                )
                request(
                    base_url,
                    "/api/clips",
                    method="POST",
                    body={
                        "url": existing_url,
                        "title": existing_bookmark["title"],
                        "source_type": "link",
                    },
                )

            expected_duplicate_count = int(initial_preview["duplicate_count"]) + int(
                existing_url is not None
            )
            expected_import_count = initial_preview["importable_count"] - int(
                existing_url is not None
            )
            if expected_import_count == 0:
                raise RuntimeError("The input must include at least two unique bookmarks for the browser smoke check")

            duplicate = next(
                bookmark for bookmark in bookmarks if bookmark["url"] == existing_url
            )
            target = next(
                bookmark for bookmark in bookmarks if bookmark["url"] != existing_url
            )
            browser_smoke(
                base_url,
                arguments.input,
                target,
                duplicate,
                len(bookmarks),
                expected_duplicate_count,
                expected_import_count,
            )

            assert_library(base_url, bookmarks, existing_url)
            second_import = request(
                base_url, "/api/bookmark-import/confirm", "POST", payload
            )
            assert second_import.get("imported_count") == 0, (
                f"re-confirmation should not import additional bookmarks; got {second_import}"
            )
            assert second_import.get("skipped_count") == len(bookmarks), (
                f"re-confirmation should skip all {len(bookmarks)} bookmarks; got {second_import}"
            )
            assert_library(base_url, bookmarks, existing_url)
            print("Bookmark import preview, confirmation, folders, deduplication, search, and UI checks passed")
        finally:
            details = stop_server(server)
            if details.strip():
                print(details, file=sys.stderr)


if __name__ == "__main__":
    main()
