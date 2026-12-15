#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证重复网址收藏分组。"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from smoke_bulk_url_capture import request_json, start_server, stop_server


DUPLICATE_URL = "https://duplicates.example.test/articles/shared"
UNIQUE_URL = "https://duplicates.example.test/articles/unique"
_BROWSER_SCRIPT = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');
const [baseUrl, fixtureJson] = process.argv.slice(1);
const fixture = JSON.parse(fixtureJson);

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
    const group = page.locator('#clipList .duplicate-group');
    await group.waitFor();
    assert.equal(await page.locator('#duplicateGroupsHeading').textContent(), '重复链接（当前结果 1 组）');
    assert.equal(await page.locator('.duplicate-group').count(), 1);
    assert.equal(await group.locator('.duplicate-clip').count(), 2);
    assert.ok((await group.locator('.duplicate-group-url').textContent()).includes(fixture.url));
    const helpText = await page.locator('.duplicate-groups-help').textContent();
    assert.match(helpText, /不会自动删除或合并/);
    assert.match(helpText, /请自行确认/);
    for (const clip of fixture.duplicates) {
      const entry = group.locator(
        `.duplicate-clip:has(button[data-action="open-duplicate-clip"][data-id="${clip.id}"])`
      );
      assert.equal(await entry.locator('.duplicate-clip-title').textContent(), clip.title);
      assert.equal(await entry.locator('.duplicate-clip-note').textContent(), `备注：${clip.notes}`);
    }

    for (const clip of fixture.duplicates) {
      const detailResponsePromise = page.waitForResponse(response =>
        response.request().method() === 'GET' &&
        new URL(response.url()).pathname === `/api/clips/${clip.id}`
      );
      await page.locator(`.duplicate-group button[data-action="open-duplicate-clip"][data-id="${clip.id}"]`).click();
      const detailResponse = await detailResponsePromise;
      assert.equal(detailResponse.status(), 200);
      const detail = await detailResponse.json();
      assert.equal(detail.url, fixture.url);
      assert.equal(detail.title, clip.title);
      assert.equal(detail.notes, clip.notes);
      await page.locator('#detailDialog[open]').waitFor();
      assert.equal(await page.locator('#detailTitle').textContent(), clip.title);
      assert.equal(await page.locator('#detailBody .detail-url').getAttribute('href'), fixture.url);
      await page.locator('#closeDialog').click();
      await page.locator('#detailDialog:not([open])').waitFor({ state: 'hidden' });
    }

    const clip = fixture.duplicates[0];
    await page.locator(`.duplicate-group button[data-action="open-duplicate-clip"][data-id="${clip.id}"]`).click();
    await page.locator('#detailDialog[open]').waitFor();
    await page.locator('#detailCollectionSelect').selectOption(String(fixture.collection.id));
    const addResponsePromise = page.waitForResponse(response =>
      response.request().method() === 'PUT' &&
      new URL(response.url()).pathname === `/api/collections/${fixture.collection.id}/clips/${clip.id}`
    );
    await page.locator('#addDetailClipToCollection').click();
    const addResponse = await addResponsePromise;
    assert.equal(addResponse.status(), 200);
    await page.locator('#detailCollectionMemberships').getByRole('button', {
      name: `移出“${fixture.collection.name}”`
    }).waitFor();
    await page.locator('#clipList .duplicate-group').waitFor();
    assert.equal(await page.locator('#clipList .duplicate-group .duplicate-clip').count(), 2);
    assert.equal(await page.locator('#resultCount').textContent(), '找到 3 条剪藏');
    assert.deepEqual(browserErrors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
"""


def create_clip(base_url: str, title: str, url: str, notes: str) -> dict[str, Any]:
    response = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={"title": title, "url": url, "notes": notes},
    )
    assert isinstance(response, dict) and isinstance(response.get("id"), int), (
        f"剪藏创建响应异常：{response!r}"
    )
    return response


def clip_row_count(database_path: Path) -> int:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute("SELECT COUNT(*) FROM clips").fetchone()
    assert row is not None
    return int(row[0])


def verify_duplicate_groups(
    base_url: str,
    duplicate_clips: list[dict[str, Any]],
    unique_clip: dict[str, Any],
) -> None:
    response = request_json(base_url, "/api/clips/duplicates")
    assert isinstance(response, dict), f"重复网址响应不是对象：{response!r}"

    groups = response.get("groups")
    assert isinstance(groups, list) and len(groups) == 1, (
        f"应返回 1 组重复网址，实际为：{groups!r}"
    )
    group = groups[0]
    assert group.get("url") == DUPLICATE_URL, f"重复组网址异常：{group!r}"
    assert group.get("count") == 2, f"重复组数量应为 2：{group!r}"

    details = group.get("clips")
    assert isinstance(details, list) and len(details) == 2, (
        f"重复组应包含 2 条剪藏详情：{details!r}"
    )
    expected_by_id = {clip["id"]: clip for clip in duplicate_clips}
    actual_by_id = {clip.get("id"): clip for clip in details}
    assert set(actual_by_id) == set(expected_by_id), (
        f"重复组剪藏 ID 异常：{set(actual_by_id)!r}"
    )
    for clip_id, expected in expected_by_id.items():
        actual = actual_by_id[clip_id]
        for field in ("url", "title", "notes"):
            assert actual.get(field) == expected.get(field), (
                f"重复组剪藏 {clip_id} 的 {field} 异常：{actual!r}"
            )
    assert unique_clip["id"] not in actual_by_id, "唯一网址不应出现在重复组中"

    duplicate_count = response.get("duplicate_count")
    assert duplicate_count == 2, (
        f"duplicate_count 应报告 2 条重复网址收藏：{duplicate_count!r}"
    )


def verify_main_clip_list(
    base_url: str,
    duplicate_clips: list[dict[str, Any]],
    unique_clip: dict[str, Any],
) -> None:
    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list), f"主剪藏列表响应不是列表：{clips!r}"
    expected = [*duplicate_clips, unique_clip]
    expected_by_id = {clip["id"]: clip for clip in expected}
    actual_by_id = {clip.get("id"): clip for clip in clips}
    assert set(actual_by_id) == set(expected_by_id), (
        f"主剪藏列表应包含全部 3 条收藏，实际 ID 为：{set(actual_by_id)!r}"
    )
    for clip_id, expected_clip in expected_by_id.items():
        actual = actual_by_id[clip_id]
        for field in ("url", "title", "notes"):
            assert actual.get(field) == expected_clip.get(field), (
                f"主剪藏列表中的剪藏 {clip_id} 缺少正确的 {field}：{actual!r}"
            )


def verify_browser(
    base_url: str,
    duplicate_clips: list[dict[str, Any]],
    collection: dict[str, Any],
) -> None:
    fixture = {
        "url": DUPLICATE_URL,
        "duplicates": duplicate_clips,
        "collection": collection,
    }
    completed = subprocess.run(
        ["node", "-e", _BROWSER_SCRIPT, base_url, json.dumps(fixture, ensure_ascii=False)],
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
        raise AssertionError(f"Chromium 重复收藏烟测失败：\n{details}")


def main() -> None:
    temp_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    temp_parent.mkdir(parents=True, exist_ok=True)
    run_directory = Path(
        tempfile.mkdtemp(prefix="clipnest-duplicate-bookmarks-", dir=temp_parent)
    )
    database_path = run_directory / "clipnest.sqlite3"
    server = None

    try:
        server, base_url = start_server(database_path)
        duplicate_clips = [
            create_clip(
                base_url,
                "重复收藏标题甲",
                DUPLICATE_URL,
                "重复收藏备注甲",
            ),
            create_clip(
                base_url,
                "重复收藏标题乙",
                DUPLICATE_URL,
                "重复收藏备注乙",
            ),
        ]
        unique_clip = create_clip(
            base_url,
            "唯一收藏标题",
            UNIQUE_URL,
            "唯一收藏备注",
        )
        collection = request_json(
            base_url,
            "/api/collections",
            method="POST",
            payload={"name": "重复收藏人工整理验证集"},
        )
        assert isinstance(collection, dict) and isinstance(collection.get("id"), int), (
            f"人工整理验证收藏集创建响应异常：{collection!r}"
        )

        before_reads = clip_row_count(database_path)
        assert before_reads == 3, f"创建后数据库应有 3 条剪藏：{before_reads}"
        verify_duplicate_groups(base_url, duplicate_clips, unique_clip)
        verify_main_clip_list(base_url, duplicate_clips, unique_clip)
        verify_browser(base_url, duplicate_clips, collection)
        organized_clips = request_json(
            base_url, f"/api/clips?collection={collection['id']}"
        )
        assert isinstance(organized_clips, list), (
            f"人工整理收藏集剪藏列表响应异常：{organized_clips!r}"
        )
        assert [clip.get("id") for clip in organized_clips] == [duplicate_clips[0]["id"]], (
            f"人工整理应仅将指定重复收藏加入验证集：{organized_clips!r}"
        )
        verify_duplicate_groups(base_url, duplicate_clips, unique_clip)
        verify_main_clip_list(base_url, duplicate_clips, unique_clip)
        after_reads = clip_row_count(database_path)
        assert after_reads == before_reads, (
            f"只读接口前后数据库剪藏行数变化：{before_reads} -> {after_reads}"
        )
    finally:
        if server is not None:
            active_exception = sys.exc_info()[0] is not None
            stderr = stop_server(server)
            if server.returncode != 0 and not active_exception:
                raise AssertionError(
                    f"ClipNest 服务未正常退出（退出码 {server.returncode}）：\n{stderr}"
                )
            if server.returncode != 0 and stderr:
                print(stderr, file=sys.stderr)

    print(
        "重复网址收藏冒烟检查通过：1 组重复收藏、2 条详情和主列表均正确，"
        f"人工整理未合并收藏且数据库保持 3 条记录。数据库及 fixtures 保留在：{database_path}"
    )


if __name__ == "__main__":
    main()
