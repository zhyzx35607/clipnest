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
EXISTING_URL = "https://already.example.test/guide"
BOOKMARK_HTML = f'''<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>ClipNest 书签导入回归</TITLE>
<DL><p>
  <DT><H3>工程</H3>
  <DL><p>
    <DT><H3>参考资料</H3>
    <DL><p>
      <DT><A HREF="https://docs.example.test/guide">中文开发指南</A>
      <DT><A HREF="https://docs.example.test/reference">接口参考手册</A>
    </DL><p>
  </DL><p>
  <DT><H3>归档</H3>
  <DL><p>
    <DT><A HREF="https://docs.example.test/guide">重复开发指南</A>
    <DT><A HREF="{EXISTING_URL}">已经收藏的指南</A>
    <DT><A HREF="javascript:alert('unsupported')">不支持的脚本书签</A>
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
    preview: dict[str, Any], expected_statuses: list[str], expected_invalid_count: int
) -> list[dict[str, Any]]:
    bookmarks = preview.get("bookmarks")
    assert isinstance(bookmarks, list), f"preview should return bookmarks; got {preview}"
    expected_count = len(expected_statuses)
    expected_new_count = expected_statuses.count("new")
    expected_existing_count = expected_statuses.count("existing")
    expected_file_duplicate_count = expected_statuses.count("file_duplicate")
    for key, value in {
        "count": expected_count,
        "valid_count": expected_count,
        "total_count": expected_count + expected_invalid_count,
        "new_count": expected_new_count,
        "existing_count": expected_existing_count,
        "file_duplicate_count": expected_file_duplicate_count,
        "duplicate_count": expected_existing_count + expected_file_duplicate_count,
        "importable_count": expected_new_count,
        "invalid_count": expected_invalid_count,
        "folder_mode": "collections",
        "duplicate_mode": "skip",
    }.items():
        assert preview.get(key) == value, f"unexpected {key}: {preview}"
    assert [bookmark.get("status") for bookmark in bookmarks] == expected_statuses, (
        f"preview should classify every valid row: {bookmarks}"
    )
    first_indices: dict[str, int] = {}
    for bookmark, expected_status in zip(bookmarks, expected_statuses, strict=True):
        assert bookmark.get("valid") is True, bookmark
        assert bookmark.get("duplicate") is (expected_status != "new"), bookmark
        assert bookmark.get("duplicate_of_index") == first_indices.get(bookmark["url"]), bookmark
        first_indices.setdefault(bookmark["url"], bookmark["index"])
        assert isinstance(bookmark.get("existing_clips"), list), bookmark
        if expected_status == "existing":
            assert bookmark["existing_clips"], bookmark
        elif expected_status == "new":
            assert bookmark["existing_clips"] == [], bookmark
    invalid_bookmarks = preview.get("invalid_bookmarks")
    assert isinstance(invalid_bookmarks, list), preview
    assert len(invalid_bookmarks) == expected_invalid_count, preview
    assert all(bookmark.get("valid") is False for bookmark in invalid_bookmarks), preview
    assert sorted(bookmark["index"] for bookmark in [*bookmarks, *invalid_bookmarks]) == list(
        range(expected_count + expected_invalid_count)
    ), (
        f"preview should preserve all source row indices: {preview}"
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
    expected_preview: dict[str, Any],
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
  expectedPreviewJson] = process.argv.slice(1);
const expected = JSON.parse(expectedPreviewJson);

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
    await page.locator('#bookmarkImportFolderMode').selectOption('collections');
    await page.locator('#bookmarkImportFile').setInputFiles(inputFile);
    await page.waitForFunction(() => !document.querySelector('#previewBookmarkImport').disabled);
    const [previewResponse] = await Promise.all([
      page.waitForResponse(response => response.url() === `${baseUrl}/api/bookmark-import/preview`
        && response.request().method() === 'POST'),
      page.locator('#previewBookmarkImport').click()
    ]);
    assert.equal(previewResponse.status(), 200);
    assert.deepEqual(await previewResponse.json(), expected);
    const summary = page.locator('#bookmarkImportSummary');
    await summary.waitFor({ state: 'visible' });
    assert.equal(await summary.textContent(),
      `${expected.total_count} 个书签 · ${expected.new_count} 个可导入 · ${expected.duplicate_count} 个重复项（重复项将跳过） · ${expected.invalid_count} 个无效或不支持项`);
    assert.equal(await page.locator('#bookmarkImportNewCount').textContent(),
      `新增 ${expected.new_count} 项`);
    assert.equal(await page.locator('#bookmarkImportExistingCount').textContent(),
      `库内已存在 ${expected.existing_count} 项`);
    assert.equal(await page.locator('#bookmarkImportFileDuplicateCount').textContent(),
      `文件内重复 ${expected.file_duplicate_count} 项`);
    for (const [status, count] of Object.entries({
      new: expected.new_count, existing: expected.existing_count,
      file_duplicate: expected.file_duplicate_count, invalid: expected.invalid_count
    })) {
      assert.equal(await page.locator(`.bookmark-import-item[data-status="${status}"]`).count(),
        count);
    }
    assert.equal(await page.locator('.bookmark-import-item-status.is-duplicate').count(),
      expected.duplicate_count + expected.invalid_count);
    const duplicateItem = page.locator('.bookmark-import-item[data-status="existing"]')
      .filter({ has: page.getByText(duplicateTitle, { exact: true }) });
    assert.equal(await duplicateItem.count(), 1);
    assert.equal(await duplicateItem.locator('.bookmark-import-item-folders').textContent(),
      `文件夹：${folderPath || '未分类'}`);
    assert.equal((await page.locator('#bookmarkImportStatus').textContent()).trim(),
      '预览已完成；确认前不会写入剪藏。');
    const beforeConfirm = await page.evaluate(async () => {
      const response = await fetch('/api/clips');
      if (!response.ok) throw new Error(`GET /api/clips returned ${response.status}`);
      return response.json();
    });
    assert.equal(beforeConfirm.length, 1, 'preview must not import bookmarks before confirmation');
    const [confirmResponse] = await Promise.all([
      page.waitForResponse(response => response.url() === `${baseUrl}/api/bookmark-import/confirm`
        && response.request().method() === 'POST'),
      page.locator('#confirmBookmarkImport').click()
    ]);
    assert.equal(confirmResponse.status(), 200);
    const confirmation = await confirmResponse.json();
    const expectedSkippedCount = expected.duplicate_count + expected.invalid_count;
    assert.equal(confirmation.imported_count, expected.new_count);
    assert.equal(confirmation.updated_count, 0);
    assert.equal(confirmation.skipped_count, expectedSkippedCount);
    assert.equal(confirmation.invalid_count, expected.invalid_count);
    assert.equal(confirmation.clip_ids.length, expected.new_count);
    assert.deepEqual(confirmation.updated_clip_ids, []);
    const status = page.locator('#bookmarkImportStatus');
    await page.waitForFunction(
      () => document.querySelector('#bookmarkImportStatus').textContent.startsWith('导入完成：')
    );
    assert.equal((await status.textContent()).trim(),
      `导入完成：新增 ${expected.new_count} 条，更新 0 条，跳过 ${expectedSkippedCount} 条，其中无效或不支持 ${expected.invalid_count} 条。`);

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
    console.log(`Browser upload, ${expected.total_count}-item classified preview, confirmation, search, and opening checks passed`);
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
            json.dumps(expected_preview, ensure_ascii=False),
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
        default=None,
        help="Netscape bookmark HTML to import (default: built-in five-bookmark fixture)",
    )
    arguments = parser.parse_args()
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-import-") as directory:
        input_file = arguments.input
        if input_file is None:
            input_file = Path(directory) / "bookmarks.html"
            input_file.write_text(BOOKMARK_HTML, encoding="utf-8")
        bookmark_html = input_file.read_text(encoding="utf-8-sig")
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
            payload = {
                "html": bookmark_html,
                "folder_mode": "collections",
                "duplicate_mode": "skip",
            }
            initial_preview = request(
                base_url, "/api/bookmark-import/preview", "POST", payload
            )
            initial_bookmarks = initial_preview.get("bookmarks")
            assert isinstance(initial_bookmarks, list), initial_preview
            seen_urls: set[str] = set()
            initial_statuses = []
            for bookmark in initial_bookmarks:
                initial_statuses.append(
                    "file_duplicate" if bookmark["url"] in seen_urls else "new"
                )
                seen_urls.add(bookmark["url"])
            expected_invalid_count = len(initial_preview["invalid_bookmarks"])
            if arguments.input is None:
                initial_statuses = ["new", "new", "file_duplicate", "new"]
                expected_invalid_count = 1
            bookmarks = assert_preview(
                initial_preview, initial_statuses, expected_invalid_count
            )
            bookmark_urls = {bookmark["url"] for bookmark in bookmarks}
            if len(bookmark_urls) < 2:
                raise RuntimeError(
                    "The input must include at least two unique bookmarks for the browser smoke check"
                )
            existing_url = (
                EXISTING_URL
                if EXISTING_URL in bookmark_urls
                else bookmarks[0]["url"]
            )
            duplicate = next(
                bookmark for bookmark in bookmarks if bookmark["url"] == existing_url
            )
            request(
                base_url,
                "/api/clips",
                method="POST",
                body={
                    "url": existing_url,
                    "title": duplicate["title"],
                    "source_type": "link",
                },
            )
            seeded_statuses = [
                "existing"
                if bookmark["url"] == existing_url and status != "file_duplicate"
                else status
                for bookmark, status in zip(bookmarks, initial_statuses, strict=True)
            ]
            seeded_preview = request(
                base_url, "/api/bookmark-import/preview", "POST", payload
            )
            assert_preview(
                seeded_preview, seeded_statuses, expected_invalid_count
            )
            target = next(
                bookmark for bookmark in bookmarks if bookmark["url"] != existing_url
            )
            browser_smoke(
                base_url,
                input_file,
                target,
                duplicate,
                seeded_preview,
            )

            assert_library(base_url, bookmarks, existing_url)
            repeat_preview = request(
                base_url, "/api/bookmark-import/preview", "POST", payload
            )
            repeat_statuses = [
                "file_duplicate" if status == "file_duplicate" else "existing"
                for status in initial_statuses
            ]
            assert_preview(repeat_preview, repeat_statuses, expected_invalid_count)
            second_import = request(
                base_url, "/api/bookmark-import/confirm", "POST", payload
            )
            for key, value in {
                "imported_count": 0,
                "updated_count": 0,
                "skipped_count": len(bookmarks) + expected_invalid_count,
                "invalid_count": expected_invalid_count,
                "clip_ids": [],
                "updated_clip_ids": [],
                "collections": [],
            }.items():
                assert second_import.get(key) == value, (
                    f"unexpected re-confirmation {key}: {second_import}"
                )
            assert_library(base_url, bookmarks, existing_url)
            print("Bookmark import preview, confirmation, folders, deduplication, search, and UI checks passed")
        finally:
            details = stop_server(server)
            if details.strip():
                print(details, file=sys.stderr)


if __name__ == "__main__":
    main()
