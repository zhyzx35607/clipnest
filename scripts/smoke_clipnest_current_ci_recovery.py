#!/usr/bin/env python3
"""通过真实 ClipNest 入口验证代码片段收藏浏览及重启持久化。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_clip_domain_filter import chromium_executable


TARGET_TITLE = "收藏恢复目标片段"
OTHER_TITLE = "收藏恢复其他片段"
TARGET_CONTENT = "def recovery_target():\n    return 'favorite recovery'\n"
OTHER_CONTENT = "def recovery_other():\n    return False\n"


def use_short_temp_directory() -> None:
    """Keep Chromium's profile and socket paths short in deep workspaces."""
    os.environ["TMPDIR"] = "/tmp"
    tempfile.tempdir = "/tmp"


def temp_root() -> Path:
    root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def create_snippets(base_url: str) -> tuple[int, int]:
    target = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": TARGET_TITLE,
            "content": TARGET_CONTENT,
            "source_type": "code",
            "language": "python",
        },
    )
    other = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": OTHER_TITLE,
            "content": OTHER_CONTENT,
            "source_type": "code",
            "language": "python",
        },
    )
    assert isinstance(target, dict) and isinstance(target.get("id"), int), target
    assert isinstance(other, dict) and isinstance(other.get("id"), int), other
    assert target.get("favorited") is False, target
    assert other.get("favorited") is False, other
    return target["id"], other["id"]


def favorite_ids(base_url: str) -> list[int]:
    response = request_json(base_url, "/api/clips?favorited_only=true")
    assert isinstance(response, list), response
    return [clip["id"] for clip in response]


def set_favorite(base_url: str, clip_id: int, favorited: bool) -> None:
    response = request_json(
        base_url,
        f"/api/clips/{clip_id}/favorite",
        method="PATCH",
        payload={"favorited": favorited},
    )
    assert isinstance(response, dict), response
    assert response.get("id") == clip_id, response
    assert response.get("favorited") is favorited, response


def assert_persisted_favorite(base_url: str, target_id: int) -> None:
    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list), clips
    target = next((clip for clip in clips if clip.get("id") == target_id), None)
    assert target is not None, clips
    assert target.get("favorited") is True, target
    assert favorite_ids(base_url) == [target_id]


def wait_for_clip_ids(page: Any, expected_ids: list[int]) -> None:
    page.wait_for_function(
        "ids => {"
        " const actual = [...document.querySelectorAll('#clipList .clip-title')]"
        "   .map(title => Number(title.dataset.id));"
        " return actual.length === ids.length && ids.every(id => actual.includes(id));"
        "}",
        arg=expected_ids,
    )


def run_browser_smoke(base_url: str, target_id: int, other_id: int) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright 是必需依赖，请先安装 requirements.txt 中的依赖。"
        ) from error

    browser_errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="clipnest-browser-", dir=temp_root()) as browser_temp:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(chromium_executable(playwright.chromium)),
                args=["--no-sandbox", "--disable-dev-shm-usage"],
                env={**os.environ, "TMPDIR": browser_temp},
            )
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
                page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
                page.on(
                    "response",
                    lambda response: browser_errors.append(
                        f"HTTP {response.status}: {response.url}"
                    )
                    if response.status >= 500
                    else None,
                )

                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#clipForm").wait_for(state="visible")
                wait_for_clip_ids(page, [target_id, other_id])

                target_button = page.locator(
                    '#clipList button[data-action="toggle-favorite"]'
                    f'[data-id="{target_id}"]'
                )
                other_button = page.locator(
                    '#clipList button[data-action="toggle-favorite"]'
                    f'[data-id="{other_id}"]'
                )
                assert target_button.get_attribute("aria-pressed") == "true"
                assert other_button.get_attribute("aria-pressed") == "false"

                with page.expect_response(
                    lambda response: response.request.method == "GET"
                    and response.url.startswith(f"{base_url}/api/clips?")
                    and "favorited_only=true" in response.url
                ) as filtered_response:
                    page.locator("#favoritedOnlyFilter").check()
                assert filtered_response.value.status == 200
                wait_for_clip_ids(page, [target_id])
                assert page.locator(
                    '#clipList button[data-action="toggle-favorite"]'
                ).count() == 1
                assert page.locator("#resultCount").text_content() == "找到 1 条剪藏"
                assert "仅收藏代码片段" in page.locator(
                    "#archiveFilterStatus"
                ).text_content()

                with page.expect_response(
                    lambda response: response.request.method == "PATCH"
                    and response.url.endswith(f"/api/clips/{target_id}/favorite")
                ) as unfavorite_response:
                    target_button.click()
                response = unfavorite_response.value
                assert response.status == 200
                assert response.json().get("favorited") is False
                empty = page.locator("#clipList .empty")
                empty.wait_for(state="visible")
                assert "没有已收藏的代码片段" in (empty.text_content() or "")
                assert favorite_ids(base_url) == []
                assert not browser_errors, "浏览器错误：\n" + "\n".join(browser_errors)
            finally:
                browser.close()


def main() -> None:
    use_short_temp_directory()
    with tempfile.TemporaryDirectory(
        prefix="clipnest-current-ci-recovery-", dir=temp_root()
    ) as temp_dir:
        database_path = Path(temp_dir) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            target_id, other_id = create_snippets(base_url)
            set_favorite(base_url, target_id, True)
            assert favorite_ids(base_url) == [target_id]
        finally:
            stop_server(server)

        server, base_url = start_server(database_path)
        try:
            assert_persisted_favorite(base_url, target_id)
            run_browser_smoke(base_url, target_id, other_id)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest 服务输出：\n{details}")

    print(
        "收藏浏览恢复烟测通过：真实 python -m clipnest 入口已验证 API 收藏筛选、"
        "重启持久化、浏览器只看收藏及取消收藏后的空列表。"
    )


if __name__ == "__main__":
    main()
