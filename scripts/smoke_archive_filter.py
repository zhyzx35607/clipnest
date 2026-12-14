#!/usr/bin/env python3
"""通过真实 ClipNest 服务和 SQLite 验证批量归档及筛选。"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlencode

from smoke_bulk_url_capture import request_json, start_server, stop_server


_BROWSER_SCRIPT = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');
const [baseUrl, clipsJson] = process.argv.slice(1);
const clips = JSON.parse(clipsJson);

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

async function assertClipIds(page, expectedIds) {
  await page.waitForFunction(ids => {
    const actualIds = [...document.querySelectorAll('#clipList article.clip-card .clip-title')]
      .map(title => Number(title.dataset.id));
    return actualIds.length === ids.length && ids.every(id => actualIds.includes(id));
  }, expectedIds);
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
    const allIds = Object.values(clips);
    await assertClipIds(page, allIds);
    assert.equal(await page.locator('#archiveFilterStatus').textContent(), '当前显示：全部剪藏');

    for (const key of ['first', 'quoted']) {
      await page.locator(`input[data-clip-id="${clips[key]}"]`).check();
    }
    await page.locator('#archiveSelected').click();
    await page.getByText('批量归档完成：成功 2 条，失败 0 条。', { exact: true }).waitFor();

    const archivedResponse = page.waitForResponse(response => {
      const url = new URL(response.url());
      return response.request().method() === 'GET' && url.pathname === '/api/clips' &&
        url.searchParams.get('archived') === 'archived';
    });
    await page.locator('#archivedFilter').selectOption('archived');
    assert.equal((await archivedResponse).status(), 200);
    await assertClipIds(page, allIds);
    assert.equal(await page.locator('#archiveFilterStatus').textContent(), '当前显示：已归档');

    for (const key of ['first', 'second']) {
      await page.locator(`input[data-clip-id="${clips[key]}"]`).check();
    }
    await page.locator('#unarchiveSelected').click();
    await page.getByText('批量取消归档完成：成功 2 条，失败 0 条。', { exact: true }).waitFor();
    await assertClipIds(page, [clips.quoted]);

    await page.locator(`input[data-clip-id="${clips.quoted}"]`).check();
    await page.locator('#archiveSelected').click();
    await page.getByText(/成功 0 条，失败 1 条。.*已经归档/).waitFor();
    await page.locator('#clearExportSelection').click();
    await page.locator('#archiveSelected').click();
    await page.getByText('请先选择要归档的剪藏。', { exact: true }).waitFor();
    assert.deepEqual(browserErrors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
"""


def create_clip(base_url: str, title: str, slug: str) -> int:
    response = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "url": f"https://archive-smoke.example.test/{slug}",
        },
    )
    clip_id = response.get("id")
    assert isinstance(clip_id, int), f"创建剪藏失败：{response!r}"
    return clip_id


def change_archive_state(
    base_url: str,
    clip_ids: list[int],
    archived: bool,
    *,
    success_count: int,
    failure_count: int,
) -> list[dict]:
    response = request_json(
        base_url,
        "/api/clips/archive",
        method="POST",
        payload={"clip_ids": clip_ids, "archived": archived},
    )
    results = response.get("results")
    assert isinstance(results, list) and len(results) == len(clip_ids), response
    assert response.get("success_count") == success_count, response
    assert response.get("failure_count") == failure_count, response
    assert [result.get("clip_id") for result in results] == clip_ids, response
    statuses = [result.get("status") for result in results]
    assert statuses.count("success") == success_count, response
    assert statuses.count("failed") == failure_count, response
    assert all(status in {"success", "failed"} for status in statuses), response
    return results


def assert_chinese_feedback(result: dict, context: str) -> None:
    error = result.get("error")
    assert isinstance(error, str) and error.strip(), f"{context}缺少错误反馈：{result!r}"
    assert any("\u4e00" <= character <= "\u9fff" for character in error), (
        f"{context}错误反馈应包含中文：{error!r}"
    )


def assert_empty_selection_rejected(base_url: str) -> None:
    request = Request(
        f"{base_url}/api/clips/archive",
        data=json.dumps(
            {"clip_ids": [], "archived": True}, ensure_ascii=False
        ).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            raise AssertionError(
                f"空选择应返回 HTTP 400，实际返回 HTTP {response.status}"
            )
    except HTTPError as error:
        body = json.loads(error.read().decode("utf-8"))
        assert error.code == 400, f"空选择应返回 HTTP 400，实际为 {error.code}: {body!r}"
        detail = body.get("detail")
        assert isinstance(detail, str) and any(
            "\u4e00" <= character <= "\u9fff" for character in detail
        ), f"空选择的 HTTP 400 detail 应包含中文：{body!r}"


def list_clips(base_url: str, **params: str) -> list[dict]:
    query = urlencode(params)
    response = request_json(base_url, f"/api/clips?{query}" if query else "/api/clips")
    assert isinstance(response, list), f"剪藏列表响应不是列表：{response!r}"
    return response


def assert_filter_ids(base_url: str, archived: str, expected_ids: set[int]) -> None:
    clips = list_clips(base_url, archived=archived)
    actual_ids = {clip.get("id") for clip in clips}
    assert actual_ids == expected_ids, (
        f"archived={archived!r} 返回 {actual_ids!r}，预期 {expected_ids!r}"
    )


def assert_sqlite_state(database_path: Path, expected: dict[int, bool]) -> None:
    with sqlite3.connect(database_path) as connection:
        rows = connection.execute(
            "SELECT id, archived FROM clips WHERE id IN (%s)"
            % ",".join("?" for _ in expected),
            tuple(expected),
        ).fetchall()
    actual = {clip_id: bool(archived) for clip_id, archived in rows}
    assert actual == expected, f"SQLite 归档状态为 {actual!r}，预期 {expected!r}"


def verify_browser(base_url: str, clips: dict[str, int]) -> None:
    completed = subprocess.run(
        ["node", "-e", _BROWSER_SCRIPT, base_url, json.dumps(clips)],
        cwd=Path(__file__).resolve().parents[1],
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if completed.returncode:
        details = "\n".join(
            part for part in (completed.stdout, completed.stderr) if part
        )
        raise AssertionError(f"Chromium 归档烟测失败：\n{details}")


def verify(base_url: str, database_path: Path, clips: dict[str, int]) -> None:
    first_id = clips["first"]
    second_id = clips["second"]
    quoted_id = clips["quoted"]

    assert change_archive_state(
        base_url,
        [first_id, second_id],
        True,
        success_count=2,
        failure_count=0,
    )
    change_archive_state(
        base_url,
        [first_id, second_id],
        False,
        success_count=2,
        failure_count=0,
    )
    change_archive_state(
        base_url,
        [second_id],
        True,
        success_count=1,
        failure_count=0,
    )

    assert_empty_selection_rejected(base_url)

    duplicate = change_archive_state(
        base_url,
        [second_id],
        True,
        success_count=0,
        failure_count=1,
    )
    assert_chinese_feedback(duplicate[0], "重复归档")
    missing_id = max(clips.values()) + 1000
    missing = change_archive_state(
        base_url,
        [missing_id],
        True,
        success_count=0,
        failure_count=1,
    )
    assert_chinese_feedback(missing[0], "缺失剪藏")

    all_ids = set(clips.values())
    assert_filter_ids(base_url, "all", all_ids)
    assert_filter_ids(base_url, "archived", {second_id})
    assert_filter_ids(base_url, "unarchived", {first_id, quoted_id})

    search_term = 'O\'Reilly "quoted"'
    search_results = list_clips(
        base_url,
        archived="unarchived",
        q=search_term,
    )
    assert {clip.get("id") for clip in search_results} == {quoted_id}, (
        f"带引号搜索应找到未归档剪藏 {quoted_id}，实际为 {search_results!r}"
    )
    assert_sqlite_state(
        database_path,
        {first_id: False, second_id: True, quoted_id: False},
    )


def main() -> None:
    temp_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temp_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="clipnest-archive-filter-", dir=temp_parent
    ) as temp_dir:
        database_path = Path(temp_dir) / "smoke.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clips = {
                "first": create_clip(base_url, "归档测试甲", "first"),
                "second": create_clip(base_url, "归档测试乙", "second"),
                "quoted": create_clip(
                    base_url,
                    'O\'Reilly "quoted" 搜索目标',
                    "quoted-search",
                ),
            }
            verify(base_url, database_path, clips)
            verify_browser(base_url, clips)
        finally:
            stop_server(server)

        server, base_url = start_server(database_path)
        try:
            assert_filter_ids(base_url, "all", set(clips.values()))
            assert_filter_ids(base_url, "archived", {clips["quoted"]})
            assert_filter_ids(
                base_url,
                "unarchived",
                {clips["first"], clips["second"]},
            )
            assert_sqlite_state(
                database_path,
                {
                    clips["first"]: False,
                    clips["second"]: False,
                    clips["quoted"]: True,
                },
            )
        finally:
            stop_server(server)

    print("批量归档、筛选、搜索及重启持久化冒烟检查通过。")


if __name__ == "__main__":
    main()
