#!/usr/bin/env python3
"""Exercise code-snippet favorites through the API and browser UI."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from smoke_code_snippet_preview import (
    chromium_executable,
    request_json,
    start_server,
    stop_server,
)


TARGET_TITLE = "Snippet favorites smoke target"
OTHER_TITLE = "Snippet favorites smoke other"
TARGET_TAG = "snippet-favorites-smoke"
TARGET_MARKER = "snippet_favorites_combined_filter_marker"
TARGET_CONTENT = f"def favorite_target():\n    return '{TARGET_MARKER}'\n"
OTHER_CONTENT = "def other_snippet():\n    return False\n"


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
            "tags": [TARGET_TAG],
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
    clips = request_json(base_url, "/api/clips?favorited_only=true")
    assert isinstance(clips, list), clips
    return [clip["id"] for clip in clips]


def assert_combined_favorite_filter(base_url: str, target_clip_id: int) -> None:
    query = urlencode(
        {
            "favorited_only": "true",
            "snippet_q": TARGET_MARKER,
            "language": "python",
            "tags": TARGET_TAG,
        }
    )
    clips = request_json(base_url, f"/api/clips?{query}")
    assert isinstance(clips, list), clips
    actual_ids = [clip["id"] for clip in clips]
    assert actual_ids == [target_clip_id], (
        "Combined favorite, content, language, and tag filters returned "
        f"{actual_ids!r}; expected {[target_clip_id]!r}"
    )


def wait_for_favorite_filter(page: Any, target_clip_id: int) -> None:
    page.wait_for_function(
        "clipId => {"
        "const buttons = [...document.querySelectorAll("
        "'#clipList button[data-action=\"toggle-favorite\"]')];"
        "return buttons.length === 1 && buttons[0].dataset.id === String(clipId);"
        "}",
        arg=target_clip_id,
    )


def run_browser_smoke(
    base_url: str,
    target_clip_id: int,
    other_clip_id: int,
    *,
    favorite_target: bool,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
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
                "pageerror",
                lambda error: browser_errors.append(f"pageerror: {error}"),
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
            page.locator("#clipForm").wait_for(state="visible")
            target_favorite = page.locator(
                '#clipList button[data-action="toggle-favorite"]'
                f'[data-id="{target_clip_id}"]'
            )
            other_favorite = page.locator(
                '#clipList button[data-action="toggle-favorite"]'
                f'[data-id="{other_clip_id}"]'
            )
            target_favorite.wait_for(state="visible")
            other_favorite.wait_for(state="visible")

            if favorite_target:
                assert target_favorite.get_attribute("aria-pressed") == "false"
                with page.expect_response(
                    lambda response: response.url.endswith(
                        f"/api/clips/{target_clip_id}/favorite"
                    )
                    and response.request.method == "PATCH"
                ) as favorite_response_info:
                    target_favorite.click()
                favorite_response = favorite_response_info.value
                assert favorite_response.status == 200, (
                    f"Favorite toggle returned HTTP {favorite_response.status}: "
                    f"{favorite_response.text()}"
                )
                assert favorite_response.json().get("favorited") is True
                assert_combined_favorite_filter(base_url, target_clip_id)
                page.wait_for_function(
                    "clipId => {"
                    "const button = [...document.querySelectorAll("
                    "'#clipList button[data-action=\"toggle-favorite\"]')]."
                    "find(candidate => candidate.dataset.id === String(clipId));"
                    "return button?.getAttribute('aria-pressed') === 'true';"
                    "}",
                    arg=target_clip_id,
                )
                assert favorite_ids(base_url) == [target_clip_id]

                page.locator("#favoritedOnlyFilter").check()
                wait_for_favorite_filter(page, target_clip_id)
                assert target_favorite.get_attribute("aria-pressed") == "true"
                assert other_favorite.count() == 0
            else:
                assert target_favorite.get_attribute("aria-pressed") == "true"
                assert favorite_ids(base_url) == [target_clip_id]
                assert_combined_favorite_filter(base_url, target_clip_id)
                page.locator("#favoritedOnlyFilter").check()
                wait_for_favorite_filter(page, target_clip_id)
                assert target_favorite.get_attribute("aria-pressed") == "true"
                assert other_favorite.count() == 0

                with page.expect_response(
                    lambda response: response.url.endswith(
                        f"/api/clips/{target_clip_id}/favorite"
                    )
                    and response.request.method == "PATCH"
                ) as unfavorite_response_info:
                    target_favorite.click()
                unfavorite_response = unfavorite_response_info.value
                assert unfavorite_response.status == 200, (
                    f"Unfavorite toggle returned HTTP {unfavorite_response.status}: "
                    f"{unfavorite_response.text()}"
                )
                assert unfavorite_response.json().get("favorited") is False
                page.locator("#clipList .empty").wait_for(state="visible")
                assert target_favorite.count() == 0
                assert favorite_ids(base_url) == []

            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-snippet-favorites-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            target_clip_id, other_clip_id = create_snippets(base_url)
            run_browser_smoke(
                base_url,
                target_clip_id,
                other_clip_id,
                favorite_target=True,
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

        server, base_url = start_server(database_path)
        try:
            run_browser_smoke(
                base_url,
                target_clip_id,
                other_clip_id,
                favorite_target=False,
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

    print(
        "Snippet favorites smoke passed: favorite persisted across restart, "
        "filtered correctly, and cleared through the UI."
    )


if __name__ == "__main__":
    main()
