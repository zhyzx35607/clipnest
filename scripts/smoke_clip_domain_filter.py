#!/usr/bin/env python3
"""通过真实 ClipNest 服务和 Chromium 验证来源网站筛选。"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

from smoke_bulk_url_capture import request_json, start_server, stop_server


def snapshot_clips(database_path: Path) -> tuple[tuple[Any, ...], ...]:
    with sqlite3.connect(database_path) as connection:
        return tuple(
            tuple(row)
            for row in connection.execute("SELECT * FROM clips ORDER BY id")
        )


def create_clips(base_url: str) -> dict[str, int]:
    fixtures = {
        "target": ("目标来源剪藏", "https://docs.example.test/guide"),
        "subdomain": ("子域来源剪藏", "https://api.docs.example.test/reference"),
        "sibling": ("相邻域名剪藏", "https://other.example.test/article"),
        "unlinked": ("无来源剪藏", ""),
    }
    clip_ids: dict[str, int] = {}
    for key, (title, url) in fixtures.items():
        response = request_json(
            base_url,
            "/api/clips",
            method="POST",
            payload={
                "title": title,
                "url": url or None,
                "content": "没有来源的文字内容" if not url else None,
                "source_type": "text" if not url else "web",
            },
        )
        clip_id = response.get("id")
        assert isinstance(clip_id, int), f"创建剪藏失败：{response!r}"
        clip_ids[key] = clip_id
    return clip_ids


def assert_api_filter(base_url: str, clip_ids: dict[str, int]) -> None:
    response = request_json(base_url, "/api/clips?source=docs.example.test")
    assert isinstance(response, list), f"来源筛选响应不是列表：{response!r}"
    actual_ids = [clip.get("id") for clip in response]
    expected_ids = [clip_ids["target"]]
    assert actual_ids == expected_ids, (
        f"完整主机名来源筛选返回 {actual_ids!r}，预期 {expected_ids!r}"
    )


def chromium_executable(chromium: Any) -> Path:
    configured = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    executable_path = Path(configured) if configured else Path(chromium.executable_path)
    browser_root = Path(
        os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"
        )
    )
    if executable_path.is_file():
        return executable_path
    candidates = [
        *browser_root.glob("chromium-*/chrome-linux/chrome"),
        *browser_root.glob("chromium-*/chrome-linux64/chrome"),
    ]
    candidates.sort(
        key=lambda candidate: int(
            candidate.parent.parent.name.removeprefix("chromium-")
        ),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    raise RuntimeError(
        "No cached Chromium executable found; checked "
        f"{executable_path} and {browser_root}. Set "
        "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH or PLAYWRIGHT_BROWSERS_PATH."
    )


def assert_rendered(page: Any, expected_ids: list[int]) -> None:
    page.wait_for_function(
        """({ ids, count }) => {
          const titles = [...document.querySelectorAll('#clipList .clip-title')];
          const actualIds = titles.map(title => Number(title.dataset.id));
          const countText = document.querySelector('#resultCount')?.textContent.trim();
          return actualIds.length === ids.length && ids.every(id => actualIds.includes(id)) &&
            countText === `找到 ${count} 条剪藏`;
        }""",
        arg={"ids": expected_ids, "count": len(expected_ids)},
    )


def run_browser(base_url: str, clip_ids: dict[str, int]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    all_ids = list(clip_ids.values())
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(chromium_executable(playwright.chromium)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        browser_errors: list[str] = []
        try:
            page = browser.new_page()
            page.on(
                "console",
                lambda message: browser_errors.append(
                    f"console.error: {message.text}"
                )
                if message.type == "error"
                else None,
            )
            page.on(
                "pageerror", lambda error: browser_errors.append(f"pageerror: {error}")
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
            assert_rendered(page, all_ids)
            assert page.locator("#sourceFilterStatus").text_content() == "来源网站：全部"

            with page.expect_response(
                lambda response: response.request.method == "GET"
                and response.url.startswith(f"{base_url}/api/clips?")
                and "source=docs.example.test" in response.url
            ) as filtered_response:
                page.locator("#sourceFilter").fill("docs.example.test")
                page.locator('#filterForm button[type="submit"]').click()
            assert filtered_response.value.status == 200
            assert_rendered(page, [clip_ids["target"]])
            assert (
                page.locator("#sourceFilterStatus").text_content()
                == "来源网站：docs.example.test"
            )

            with page.expect_response(
                lambda response: response.request.method == "GET"
                and response.url.startswith(f"{base_url}/api/clips")
                and "source=" not in response.url
            ) as cleared_response:
                page.locator("#clearFilters").click()
            assert cleared_response.value.status == 200
            assert_rendered(page, all_ids)
            assert page.locator("#sourceFilter").input_value() == ""
            assert page.locator("#sourceFilterStatus").text_content() == "来源网站：全部"
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()


def main() -> None:
    temp_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temp_parent.mkdir(parents=True, exist_ok=True)
    server = None
    try:
        with tempfile.TemporaryDirectory(
            prefix="clipnest-domain-filter-", dir=temp_parent
        ) as temp_dir:
            database_path = Path(temp_dir) / "clipnest.sqlite3"
            server, base_url = start_server(database_path)
            try:
                clip_ids = create_clips(base_url)
                before = snapshot_clips(database_path)
                assert_api_filter(base_url, clip_ids)
                run_browser(base_url, clip_ids)
                after = snapshot_clips(database_path)
                assert after == before, "来源筛选或清除筛选修改了 SQLite 数据"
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
    print("来源网站筛选烟测通过：活动条件提示、精确域名匹配、清除筛选及数据库只读均已验证。")


if __name__ == "__main__":
    main()
