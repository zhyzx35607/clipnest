#!/usr/bin/env python3
"""Exercise collection bookmark export through the real ClipNest UI."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
COLLECTION_NAME = "E2E Bookmark Export"
BOOKMARKS = [
    {"title": "一号书签 & <示例>", "url": "https://example.test/first?x=1&y=two"},
    {"title": "第二个书签", "url": "https://example.test/second"},
    {"title": "Third bookmark", "url": "https://example.test/third"},
]

_BROWSER_SCRIPT = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE || 'playwright');

const [baseUrl, collectionName, outputPath, expectedJson] = process.argv.slice(1);
const expectedBookmarks = JSON.parse(expectedJson);

function chromiumExecutable() {
  const configured = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH;
  const defaultPath = configured || chromium.executablePath();
  if (fs.existsSync(defaultPath)) return defaultPath;

  const browserRoot = process.env.PLAYWRIGHT_BROWSERS_PATH ||
    path.join(require('node:os').homedir(), '.cache', 'ms-playwright');
  if (fs.existsSync(browserRoot)) {
    const candidates = fs.readdirSync(browserRoot)
      .filter(name => name.startsWith('chromium-'))
      .sort((left, right) => Number(right.slice(9)) - Number(left.slice(9)))
      .flatMap(name => [
        path.join(browserRoot, name, 'chrome-linux', 'chrome'),
        path.join(browserRoot, name, 'chrome-linux64', 'chrome')
      ]);
    const cached = candidates.find(candidate => fs.existsSync(candidate));
    if (cached) return cached;
  }
  throw new Error(`No cached Chromium executable found (checked ${defaultPath} and ${browserRoot})`);
}

(async () => {
  const browserErrors = [];
  const browser = await chromium.launch({
    headless: true,
    executablePath: chromiumExecutable(),
    args: ['--no-sandbox', '--disable-dev-shm-usage']
  });
  try {
    const page = await browser.newPage({ acceptDownloads: true });
    page.on('console', message => {
      if (message.type() === 'error') browserErrors.push(`console.error: ${message.text()}`);
    });
    page.on('pageerror', error => browserErrors.push(`pageerror: ${error.message}`));
    page.on('response', response => {
      if (response.status() >= 500) browserErrors.push(`HTTP ${response.status()}: ${response.url()}`);
    });

    await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
    await page.locator('#collectionName').fill(collectionName);
    const createResponsePromise = page.waitForResponse(response =>
      response.url().endsWith('/api/collections') && response.request().method() === 'POST'
    );
    await page.locator('#collectionForm button[type="submit"]').click();
    const createResponse = await createResponsePromise;
    assert.equal(createResponse.status(), 201, 'collection should be created through the UI');

    const collectionButton = page.locator('#collectionList button[data-action="select-collection"]')
      .filter({ hasText: collectionName });
    await collectionButton.waitFor({ state: 'visible' });
    const collectionId = await collectionButton.getAttribute('data-id');
    assert.ok(collectionId, 'created collection should have an id');
    const initialHighlightsPromise = page.waitForResponse(response =>
      response.url().endsWith(`/api/collections/${collectionId}/highlights`) &&
      response.request().method() === 'GET'
    );
    await collectionButton.click();
    await initialHighlightsPromise;
    await page.locator('#exportCollectionBookmarks').waitFor({ state: 'visible' });
    assert.equal(await collectionButton.getAttribute('aria-current'), 'true');

    for (let index = 0; index < expectedBookmarks.length; index += 1) {
      const bookmark = expectedBookmarks[index];
      await page.locator('#clipUrl').fill(bookmark.url);
      await page.locator('#clipTitle').fill(bookmark.title);
      const saveResponsePromise = page.waitForResponse(response =>
        response.url().endsWith('/api/clips') && response.request().method() === 'POST'
      );
      const membershipResponsePromise = page.waitForResponse(response =>
        response.url().startsWith(`${baseUrl}/api/collections/${collectionId}/clips/`) &&
        response.request().method() === 'PUT'
      );
      const highlightsResponsePromise = page.waitForResponse(response =>
        response.url().endsWith(`/api/collections/${collectionId}/highlights`) &&
        response.request().method() === 'GET'
      );
      await page.locator('#clipForm button[type="submit"]').click();
      const [saveResponse, membershipResponse] = await Promise.all([
        saveResponsePromise,
        membershipResponsePromise
      ]);
      await highlightsResponsePromise;
      assert.equal(saveResponse.status(), 201, `bookmark ${index + 1} should be saved`);
      const savedClip = await saveResponse.json();
      assert.ok(Number.isInteger(savedClip.id), 'saved bookmark should have an id');
      assert.equal(membershipResponse.status(), 200, 'bookmark should be added to the collection');
      assert.ok(
        membershipResponse.url().endsWith(`/clips/${savedClip.id}`),
        'saved bookmark should be the one added to the collection'
      );
      await page.waitForFunction(({ selector, expectedCount }) => {
        const count = document.querySelector(selector)?.textContent.trim();
        return count === String(expectedCount);
      }, {
        selector: `#collectionList button[data-id="${collectionId}"] .count`,
        expectedCount: index + 1
      });
      await page.waitForFunction(({ expectedCount, title }) => {
        const cards = [...document.querySelectorAll('#clipList article.clip-card')];
        return cards.length === expectedCount && cards.some(card =>
          card.querySelector('.clip-title')?.textContent.trim() === title
        );
      }, { expectedCount: index + 1, title: bookmark.title });
    }

    await page.locator('#clipUrl').fill('');
    await page.locator('#clipTitle').fill('没有网址的文字剪藏');
    await page.locator('#clipContent').fill('用于验证无链接收藏会在导出时提示。');
    const textClipResponsePromise = page.waitForResponse(response =>
      response.url().endsWith('/api/clips') && response.request().method() === 'POST'
    );
    const textMembershipResponsePromise = page.waitForResponse(response =>
      response.url().startsWith(`${baseUrl}/api/collections/${collectionId}/clips/`) &&
      response.request().method() === 'PUT'
    );
    const textHighlightsResponsePromise = page.waitForResponse(response =>
      response.url().endsWith(`/api/collections/${collectionId}/highlights`) &&
      response.request().method() === 'GET'
    );
    await page.locator('#clipForm button[type="submit"]').click();
    const [textClipResponse, textMembershipResponse] = await Promise.all([
      textClipResponsePromise,
      textMembershipResponsePromise
    ]);
    await textHighlightsResponsePromise;
    assert.equal(textClipResponse.status(), 201, 'text clip should be saved through the UI');
    assert.equal(textMembershipResponse.status(), 200, 'text clip should be added to the collection');
    await page.waitForFunction(({ selector, expectedCount }) => {
      const count = document.querySelector(selector)?.textContent.trim();
      return count === String(expectedCount);
    }, {
      selector: `#collectionList button[data-id="${collectionId}"] .count`,
      expectedCount: expectedBookmarks.length + 1
    });

    const exportResponsePromise = page.waitForResponse(response =>
      response.url().endsWith(`/api/collections/${collectionId}/bookmarks.html`) &&
      response.request().method() === 'GET'
    );
    const downloadPromise = page.waitForEvent('download');
    await page.locator('#exportCollectionBookmarks').click();
    const [exportResponse, download] = await Promise.all([
      exportResponsePromise,
      downloadPromise
    ]);
    assert.equal(exportResponse.status(), 200, 'bookmark export endpoint should return success');
    assert.equal(exportResponse.headers()['x-clipnest-invalid-url-count'], '1');
    assert.equal(download.suggestedFilename(), `bookmarks-${collectionId}.html`);
    await download.saveAs(outputPath);
    assert.equal(await download.failure(), null, 'bookmark download should complete');
    await page.waitForFunction(() => {
      const notice = document.querySelector('#successNotice');
      return notice && !notice.hidden && notice.textContent.trim() ===
        '已下载书签 HTML；注意：1 个无效链接已在导出中省略。';
    });
    assert.deepEqual(browserErrors, [], `browser errors detected: ${browserErrors.join('; ')}`);
    console.log(`Created ${expectedBookmarks.length} bookmarks and one non-web clip in the UI; downloaded ${download.suggestedFilename()} with the omission warning`);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


class BookmarkFolderParser(HTMLParser):
    """Read titles and URLs from one Netscape bookmark folder."""

    def __init__(self, folder_name: str) -> None:
        super().__init__(convert_charrefs=True)
        self.folder_name = folder_name
        self.folder_found = False
        self.bookmarks: list[dict[str, str]] = []
        self._heading_parts: list[str] = []
        self._in_heading = False
        self._target_folder_pending = False
        self._target_depth = 0
        self._in_anchor = False
        self._anchor_href = ""
        self._anchor_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "h3":
            self._in_heading = True
            self._heading_parts = []
        elif tag == "dl":
            if self._target_folder_pending:
                self._target_folder_pending = False
                self._target_depth = 1
            elif self._target_depth:
                self._target_depth += 1
        elif tag == "a" and self._target_depth:
            self._in_anchor = True
            self._anchor_href = dict(attrs).get("href") or ""
            self._anchor_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "h3" and self._in_heading:
            self._in_heading = False
            if "".join(self._heading_parts).strip() == self.folder_name:
                self.folder_found = True
                self._target_folder_pending = True
        elif tag == "a" and self._in_anchor:
            self.bookmarks.append({
                "title": "".join(self._anchor_parts).strip(),
                "url": self._anchor_href,
            })
            self._in_anchor = False
        elif tag == "dl" and self._target_depth:
            self._target_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_heading:
            self._heading_parts.append(data)
        if self._in_anchor:
            self._anchor_parts.append(data)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(base_url: str, server: subprocess.Popen[str], log_path: Path) -> None:
    for _ in range(300):
        if server.poll() is not None:
            raise RuntimeError(f"ClipNest server exited during startup:\n{log_path.read_text(encoding='utf-8')}")
        try:
            with urlopen(base_url, timeout=2) as response:
                if response.status == 200:
                    return
        except (HTTPError, URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    raise RuntimeError(f"ClipNest server did not become ready within 30 seconds:\n{log_path.read_text(encoding='utf-8')}")


def stop_server(server: subprocess.Popen[str]) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def check_playwright() -> tuple[str, dict[str, str]]:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("Node.js is required for the collection bookmark export browser check")
    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    available = subprocess.run(
        [node, "-e", "require.resolve(process.env.CLIPNEST_PLAYWRIGHT_MODULE)"],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    if available.returncode != 0:
        raise RuntimeError("Playwright is required; install the project Node dependencies first")
    return node, environment


def run_browser(
    node: str,
    environment: dict[str, str],
    base_url: str,
    download_path: Path,
) -> None:
    result = subprocess.run(
        [
            node,
            "-e",
            _BROWSER_SCRIPT,
            base_url,
            COLLECTION_NAME,
            str(download_path),
            json.dumps(BOOKMARKS, ensure_ascii=False),
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="")
        raise RuntimeError(f"Collection bookmark export browser check failed (exit {result.returncode})")


def verify_download(download_path: Path) -> None:
    parser = BookmarkFolderParser(COLLECTION_NAME)
    parser.feed(download_path.read_text(encoding="utf-8-sig"))
    parser.close()
    assert parser.folder_found, f"export should contain collection folder {COLLECTION_NAME!r}"
    assert parser.bookmarks == BOOKMARKS, (
        f"exported bookmark titles, URLs, and order differ:\n"
        f"expected: {BOOKMARKS!r}\nactual:   {parser.bookmarks!r}"
    )


def main() -> None:
    node, environment = check_playwright()
    with tempfile.TemporaryDirectory(prefix="clipnest-collection-bookmark-export-") as temporary:
        directory = Path(temporary)
        database_path = directory / "clipnest.sqlite3"
        download_path = directory / "bookmarks.html"
        log_path = directory / "server.log"
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        environment["PYTHONPATH"] = os.pathsep.join(
            part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
        )
        environment["CLIPNEST_DB_PATH"] = str(database_path)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        with log_path.open("w", encoding="utf-8") as log:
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
                stderr=log,
                text=True,
            )
            try:
                wait_for_server(base_url, server, log_path)
                run_browser(node, environment, base_url, download_path)
                verify_download(download_path)
                print("Downloaded Netscape HTML contains the expected collection bookmarks in order")
            finally:
                stop_server(server)


if __name__ == "__main__":
    main()
