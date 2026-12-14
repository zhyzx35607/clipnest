#!/usr/bin/env python3
"""通过真实服务和 Chromium 检查剪藏搜索与筛选。"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from smoke_bulk_url_capture import ROOT, request_json, start_server, stop_server


WORK_COLLECTION = "工作剪藏"
READING_COLLECTION = "阅读剪藏"


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def snapshot_database(database_path: Path) -> dict[str, tuple[tuple[str, ...], tuple[Any, ...]]]:
    """Capture every user table's schema and rows in a stable representation."""

    snapshot: dict[str, tuple[tuple[str, ...], tuple[Any, ...]]] = {}
    with sqlite3.connect(database_path) as connection:
        table_rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for (table_name,) in table_rows:
            quoted_name = _quote_identifier(table_name)
            columns = tuple(
                row[1]
                for row in connection.execute(f"PRAGMA table_info({quoted_name})")
            )
            rows = tuple(
                sorted(
                    (tuple(row) for row in connection.execute(f"SELECT * FROM {quoted_name}")),
                    key=repr,
                )
            )
            snapshot[table_name] = (columns, rows)
    return snapshot


def create_fixtures(base_url: str) -> tuple[dict[str, int], dict[str, int]]:
    collections: dict[str, int] = {}
    for key, name in (("work", WORK_COLLECTION), ("reading", READING_COLLECTION)):
        response = request_json(
            base_url, "/api/collections", method="POST", payload={"name": name}
        )
        assert isinstance(response.get("id"), int), response
        collections[key] = response["id"]

    fixture_payloads = {
        "target": {
            "title": "星河 Alpha 发布计划",
            "url": "https://docs.example.test/launch-blueprint",
            "notes": "晨读 SearchNeedle 已确认",
            "tags": ["focus", "研究"],
            "collection_id": collections["work"],
        },
        "sibling": {
            "title": "项目会议纪要",
            "url": "https://docs.example.test/second-report",
            "notes": "每周项目更新",
            "tags": ["focus"],
            "collection_id": collections["work"],
        },
        "reading": {
            "title": "阅读星河 书单",
            "url": "https://books.example.test/library",
            "notes": "searchneedle 书目",
            "tags": ["reading"],
            "collection_id": collections["reading"],
        },
        "unclassified": {
            "title": "旅行地图",
            "url": "https://travel.example.test/trail-orbit",
            "notes": "周末出发指引",
            "tags": ["travel"],
        },
    }
    clips: dict[str, int] = {}
    for key, payload in fixture_payloads.items():
        response = request_json(base_url, "/api/clips", method="POST", payload=payload)
        assert isinstance(response.get("id"), int), response
        clips[key] = response["id"]
    return collections, clips


def assert_api_results(
    base_url: str,
    clips: dict[str, int],
    params: dict[str, object],
    expected_keys: list[str],
) -> None:
    query = urlencode(params)
    response = request_json(base_url, f"/api/clips?{query}" if query else "/api/clips")
    assert isinstance(response, list), response
    actual_ids = [item.get("id") for item in response]
    expected_ids = [clips[key] for key in expected_keys]
    assert set(actual_ids) == set(expected_ids) and len(actual_ids) == len(expected_ids), (
        f"筛选 {params!r} 返回 {actual_ids!r}，预期 {expected_ids!r}"
    )


def verify_api(base_url: str, collections: dict[str, int], clips: dict[str, int]) -> None:
    all_keys = list(clips)
    assert_api_results(base_url, clips, {}, all_keys)
    assert_api_results(base_url, clips, {"q": "星河"}, ["target", "reading"])
    assert_api_results(base_url, clips, {"q": "launch-blueprint"}, ["target"])
    assert_api_results(base_url, clips, {"q": "晨读"}, ["target"])
    assert_api_results(base_url, clips, {"q": "sEaRcHnEeDlE"}, ["target", "reading"])
    assert_api_results(
        base_url, clips, {"collection": collections["work"]}, ["target", "sibling"]
    )
    assert_api_results(
        base_url,
        clips,
        {"collection": collections["work"], "q": "星河"},
        ["target"],
    )
    assert_api_results(
        base_url,
        clips,
        {"collection": collections["reading"], "q": "星河"},
        ["reading"],
    )
    assert_api_results(
        base_url,
        clips,
        {
            "collection": collections["work"],
            "q": "星河",
            "tag": "focus",
            "source": "docs.example.test",
        },
        ["target"],
    )
    assert_api_results(base_url, clips, {"q": "不存在的筛选词"}, [])
    assert_api_results(base_url, clips, {}, all_keys)


_BROWSER_SCRIPT = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE || 'playwright');

const [baseUrl, collectionsJson, clipsJson] = process.argv.slice(1);
const collections = JSON.parse(collectionsJson);
const clips = JSON.parse(clipsJson);
const allIds = Object.values(clips);

function chromiumExecutable() {
  const configured = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH;
  const defaultPath = configured || chromium.executablePath();
  if (defaultPath && fs.existsSync(defaultPath)) return defaultPath;
  const browserRoot = process.env.PLAYWRIGHT_BROWSERS_PATH ||
    path.join(os.homedir(), '.cache', 'ms-playwright');
  if (fs.existsSync(browserRoot)) {
    const candidates = fs.readdirSync(browserRoot)
      .filter(name => name.startsWith('chromium-'))
      .sort((left, right) => Number(right.slice(9)) - Number(left.slice(9)))
      .flatMap(name => [
        path.join(browserRoot, name, 'chrome-linux64', 'chrome'),
        path.join(browserRoot, name, 'chrome-linux', 'chrome')
      ]);
    const cached = candidates.find(candidate => fs.existsSync(candidate));
    if (cached) return cached;
  }
  throw new Error(`No cached Chromium executable found (checked ${defaultPath} and ${browserRoot})`);
}

function queryString(params) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== '') query.set(key, String(value));
  }
  return query.toString();
}

async function assertRendered(page, expectedIds, expectedCount) {
  await page.waitForFunction(({ ids, count }) => {
    const cards = [...document.querySelectorAll('#clipList article.clip-card')];
    const actualIds = cards.map(card => card.querySelector('.clip-title')?.dataset.id);
    const resultCount = document.querySelector('#resultCount')?.textContent.trim();
    return actualIds.length === ids.length && ids.every(id => actualIds.includes(String(id))) &&
      resultCount === `找到 ${count} 条剪藏`;
  }, { ids: expectedIds, count: expectedCount });
}

async function applyFilter(page, params, expectedIds, action) {
  const expectedQuery = queryString(params);
  const responsePromise = page.waitForResponse(response => {
    const url = new URL(response.url());
    return response.request().method() === 'GET' && url.pathname === '/api/clips' &&
      url.search.slice(1) === expectedQuery;
  });
  await action();
  const response = await responsePromise;
  assert.equal(response.status(), 200, `筛选请求 ${expectedQuery} 应返回 200`);
  const body = await response.json();
  assert.deepEqual(new Set(body.map(clip => clip.id)), new Set(expectedIds));
  await assertRendered(page, expectedIds, expectedIds.length);
}

(async () => {
  const browserErrors = [];
  const browser = await chromium.launch({
    headless: true,
    executablePath: chromiumExecutable(),
    args: ['--no-sandbox', '--disable-dev-shm-usage']
  });
  try {
    const page = await browser.newPage();
    const origin = new URL(baseUrl).origin;
    page.on('console', message => {
      if (message.type() === 'error') browserErrors.push(`console.error: ${message.text()}`);
    });
    page.on('pageerror', error => browserErrors.push(`pageerror: ${error.message}`));
    page.on('response', response => {
      if (response.status() >= 500) browserErrors.push(`HTTP ${response.status()}: ${response.url()}`);
    });
    page.on('request', request => {
      const url = new URL(request.url());
      if (url.origin !== origin && !['data:', 'blob:', 'about:'].includes(url.protocol)) {
        browserErrors.push(`external request: ${request.url()}`);
        void request.abort();
      }
    });

    await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
    await assertRendered(page, allIds, allIds.length);
    assert.equal(await page.locator('#resultCount').getAttribute('aria-live'), 'polite');

    const id = key => clips[key];
    await applyFilter(page, { q: '星河' }, [id('target'), id('reading')],
      () => page.locator('#queryFilter').fill('星河'));
    await applyFilter(page, { q: 'launch-blueprint' }, [id('target')],
      () => page.locator('#queryFilter').fill('launch-blueprint'));
    await applyFilter(page, { q: '晨读' }, [id('target')],
      () => page.locator('#queryFilter').fill('晨读'));
    await applyFilter(page, { q: '晨读' }, [id('target')], () =>
      page.locator('#queryFilter').evaluate(input => {
        input.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
        input.value = '晨读';
        input.dispatchEvent(new InputEvent('input', {
          bubbles: true, inputType: 'insertCompositionText', data: '晨读', isComposing: true
        }));
        input.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '晨读' }));
      }));
    await applyFilter(page, { q: 'sEaRcHnEeDlE' }, [id('target'), id('reading')],
      () => page.locator('#queryFilter').fill('sEaRcHnEeDlE'));
    await applyFilter(page, {}, allIds, () => page.locator('#queryFilter').fill(''));

    await applyFilter(page, { collection: collections.work }, [id('target'), id('sibling')],
      () => page.locator('#collectionFilter').selectOption(String(collections.work)));
    await applyFilter(page, { collection: collections.work, q: '星河' }, [id('target')],
      () => page.locator('#queryFilter').fill('星河'));
    await applyFilter(page, { collection: collections.reading, q: '星河' }, [id('reading')],
      () => page.locator('#collectionFilter').selectOption(String(collections.reading)));
    await applyFilter(page, { q: '星河' }, [id('target'), id('reading')],
      () => page.locator('#collectionFilter').selectOption(''));
    await applyFilter(page, { collection: collections.work, q: '星河' }, [id('target')],
      () => page.locator('#collectionFilter').selectOption(String(collections.work)));

    const tagInput = page.locator('#tagFilter');
    const sourceInput = page.locator('#sourceFilter');
    await tagInput.fill('focus');
    await sourceInput.fill('docs.example.test');
    await applyFilter(page, {
      collection: collections.work, tag: 'focus', source: 'docs.example.test', q: '星河'
    }, [id('target')], () => page.locator('#filterForm button[type="submit"]').click());

    await page.locator('#collectionFilter').selectOption('');
    await tagInput.fill('');
    await sourceInput.fill('');
    await applyFilter(page, { q: 'unknown-filter-marker' }, [],
      () => page.locator('#queryFilter').fill('unknown-filter-marker'));
    assert.match(await page.locator('#clipList .empty').textContent(), /没有.*符合.*剪藏/);

    await applyFilter(page, {}, allIds, () => page.locator('#clearFilters').click());
    assert.equal(await page.locator('#collectionFilter').inputValue(), '');
    assert.equal(await page.locator('#queryFilter').inputValue(), '');
    assert.equal(await tagInput.inputValue(), '');
    assert.equal(await sourceInput.inputValue(), '');
    assert.equal(browserErrors.length, 0, browserErrors.join('\n'));
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
"""


def run_browser(base_url: str, collections: dict[str, int], clips: dict[str, int]) -> None:
    environment = os.environ.copy()
    browser_modules = Path(environment.get("TMPDIR", tempfile.gettempdir())) / "browser" / "node_modules"
    if not environment.get("NODE_PATH") and (browser_modules / "playwright").exists():
        environment["NODE_PATH"] = str(browser_modules)
    completed = subprocess.run(
        [
            "node",
            "-e",
            _BROWSER_SCRIPT,
            base_url,
            json.dumps(collections),
            json.dumps(clips),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if completed.returncode:
        details = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
        raise AssertionError(f"Chromium 筛选烟测失败（退出码 {completed.returncode}）：\n{details}")


def main() -> None:
    temp_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temp_parent.mkdir(parents=True, exist_ok=True)
    server = None
    database_path: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="clipnest-search-filters-", dir=temp_parent) as temp_dir:
            database_path = Path(temp_dir) / "clipnest.sqlite3"
            server, base_url = start_server(database_path)
            try:
                collections, clips = create_fixtures(base_url)
                before = snapshot_database(database_path)
                verify_api(base_url, collections, clips)
                run_browser(base_url, collections, clips)
                after = snapshot_database(database_path)
                assert after == before, "HTTP 查询或 UI 筛选修改了 SQLite 数据"
            finally:
                active_exception = sys.exc_info()[0] is not None
                stderr = stop_server(server)
                if server.returncode != 0 and not active_exception:
                    raise AssertionError(
                        f"ClipNest 服务未正常退出（退出码 {server.returncode}）：\n{stderr}"
                    )
                if server.returncode != 0 and stderr:
                    print(stderr, file=sys.stderr)
            server = None
    finally:
        if server is not None:
            stop_server(server)
    print("搜索与筛选冒烟检查通过：API 与 Chromium 均验证了关键词、收藏集、组合筛选、空结果和清除筛选。")


if __name__ == "__main__":
    main()
