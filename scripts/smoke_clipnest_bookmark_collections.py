#!/usr/bin/env python3
"""Verify a collected bookmark opens its original URL in a real browser."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from smoke_code_snippet_preview import chromium_executable, start_server, stop_server


CLIP_TITLE = "收藏集书签原文打开烟测"
CLIP_CONTENT = "用于验证已加入收藏集的网页书签仍可打开原文。"
COLLECTION_NAME = "收藏集书签原文打开烟测合集"


def run_browser_smoke(base_url: str) -> tuple[int, int, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    source_url = f"{base_url}/?bookmark-collection-smoke=original-link"
    browser_errors: list[str] = []

    def monitor_page(page: Any) -> None:
        page.on(
            "console",
            lambda message: browser_errors.append(f"console.error: {message.text}")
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

    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
            env={**os.environ, "TMPDIR": os.environ.get("TMPDIR", "/tmp")},
        )
        try:
            context = browser.new_context()
            context.on("page", monitor_page)
            page = context.new_page()
            monitor_page(page)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")

            page.locator("#clipUrl").fill(source_url)
            page.locator("#clipTitle").fill(CLIP_TITLE)
            page.locator("#clipContent").fill(CLIP_CONTENT)
            with page.expect_response(
                lambda response: response.url.endswith("/api/clips")
                and response.request.method == "POST"
            ) as clip_response_info:
                page.locator('#clipForm button[type="submit"]').click()
            clip_response = clip_response_info.value
            assert clip_response.status == 201, clip_response.text()
            clip = clip_response.json()
            assert isinstance(clip, dict) and isinstance(clip.get("id"), int), clip
            clip_id = clip["id"]
            assert clip.get("title") == CLIP_TITLE, clip
            assert clip.get("url") == source_url, clip
            assert clip.get("content") == CLIP_CONTENT, clip

            page.locator("#collectionName").fill(COLLECTION_NAME)
            with page.expect_response(
                lambda response: response.url.endswith("/api/collections")
                and response.request.method == "POST"
            ) as collection_response_info:
                page.locator('#collectionForm button[type="submit"]').click()
            collection_response = collection_response_info.value
            assert collection_response.status == 201, collection_response.text()
            collection = collection_response.json()
            assert isinstance(collection, dict) and isinstance(collection.get("id"), int), collection
            collection_id = collection["id"]
            assert collection.get("name") == COLLECTION_NAME, collection

            collection_button = page.locator(
                '#collectionList button[data-action="select-collection"]'
                f'[data-id="{collection_id}"]'
            )
            collection_button.wait_for(state="visible")
            page.locator(
                '#collectionList button[data-action="select-all"]'
            ).click()
            clip_card = page.locator(
                f'#clipList .clip-card:has(button[data-id="{clip_id}"][data-action="open-clip"])'
            )
            clip_card.wait_for(state="visible")
            clip_card.locator(f'select[data-clip="{clip_id}"]').select_option(
                str(collection_id)
            )
            with page.expect_response(
                lambda response: response.url.endswith(
                    f"/api/collections/{collection_id}/clips/{clip_id}"
                )
                and response.request.method == "PUT"
            ) as membership_response_info:
                clip_card.locator('button[data-action="add-clip"]').click()
            membership_response = membership_response_info.value
            assert membership_response.status == 200, membership_response.text()

            collection_button.click()
            page.wait_for_function(
                "expected => {"
                " const cards = [...document.querySelectorAll('#clipList .clip-card')];"
                " return cards.length === 1 && cards[0].querySelector('.clip-title')?.textContent === expected;"
                "}",
                arg=CLIP_TITLE,
            )
            card_open_button = page.locator(
                '#clipList button[data-action="open-clip"]'
                f'[data-id="{clip_id}"]'
            )
            card_open_button.click()
            page.locator("#detailDialog").wait_for(state="visible")
            page.wait_for_function(
                "expected => document.querySelector('#detailTitle')?.textContent === expected",
                arg=CLIP_TITLE,
            )
            source_link = page.locator("#detailBody a.detail-url")
            assert source_link.get_attribute("href") == source_url
            assert source_link.inner_text() == source_url

            with page.expect_popup() as popup_info:
                source_link.click()
            popup = popup_info.value
            popup.wait_for_load_state("domcontentloaded")
            assert popup.url == source_url, popup.url
            popup.locator("#clipForm").wait_for(state="visible")

            clips_response = page.request.get(
                f"{base_url}/api/clips?collection={collection_id}"
            )
            assert clips_response.status == 200
            collection_clips = clips_response.json()
            assert [item["id"] for item in collection_clips] == [clip_id], collection_clips

            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            context.close()
            return clip_id, collection_id, popup.url
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-collections-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clip_id, collection_id, opened_url = run_browser_smoke(base_url)
        finally:
            server_log = stop_server(server)
        if server_log.strip():
            print(f"ClipNest server output:\n{server_log.rstrip()}")

    print(
        "Bookmark collections smoke passed: "
        f"clip {clip_id} belongs to collection {collection_id}; "
        f"its detail link opened {opened_url}."
    )


if __name__ == "__main__":
    main()
