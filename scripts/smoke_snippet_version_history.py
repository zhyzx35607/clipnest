#!/usr/bin/env python3
"""Exercise code-snippet version history and related persisted state."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from smoke_code_snippet_preview import (
    chromium_executable,
    request_json,
    start_server,
    stop_server,
)


COLLECTION_NAME = "Snippet version history smoke collection"
CLIP_TITLE = "Snippet version history smoke"
ORIGINAL_MARKER = "snippet_version_history_original_marker"
EDITED_MARKER = "snippet_version_history_edited_marker"
ORIGINAL_CONTENT = f"def history_smoke():\n    return '{ORIGINAL_MARKER}'\n"
EDITED_CONTENT = f"def history_smoke():\n    return '{EDITED_MARKER}'\n"


def create_collection_in_ui(page: Any) -> int:
    page.locator("#collectionName").fill(COLLECTION_NAME)
    with page.expect_response(
        lambda response: response.url.endswith("/api/collections")
        and response.request.method == "POST"
    ) as response_info:
        page.locator('#collectionForm button[type="submit"]').click()
    response = response_info.value
    assert response.status == 201, (
        f"Creating collection returned HTTP {response.status}: {response.text()}"
    )
    collection = response.json()
    assert isinstance(collection, dict) and isinstance(collection.get("id"), int), collection
    return collection["id"]


def add_clip_to_collection_in_ui(page: Any, clip_id: int, collection_id: int) -> None:
    collection_select = page.locator(f'#clipList select[data-clip="{clip_id}"]')
    collection_select.select_option(str(collection_id))
    with page.expect_response(
        lambda response: response.url.endswith(
            f"/api/collections/{collection_id}/clips/{clip_id}"
        )
        and response.request.method == "PUT"
    ) as response_info:
        page.locator(
            f'#clipList button[data-action="add-clip"][data-id="{clip_id}"]'
        ).click()
    response = response_info.value
    assert response.status == 200, (
        f"Adding clip returned HTTP {response.status}: {response.text()}"
    )


def run_browser_smoke(base_url: str) -> tuple[int, int]:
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
            page.locator("#clipTitle").fill(CLIP_TITLE)
            page.locator("#clipContent").fill(ORIGINAL_CONTENT)
            page.locator("#clipLanguage").fill("python")
            page.locator("#saveAsCode").check()
            with page.expect_response(
                lambda response: response.url.endswith("/api/clips")
                and response.request.method == "POST"
            ) as create_response_info:
                page.locator('#clipForm button[type="submit"]').click()
            create_response = create_response_info.value
            assert create_response.status == 201, (
                f"Creating code snippet returned HTTP {create_response.status}: "
                f"{create_response.text()}"
            )
            created = create_response.json()
            assert isinstance(created, dict) and isinstance(created.get("id"), int), created
            clip_id = created["id"]

            page.locator(
                f'#clipList button[data-action="open-clip"][data-id="{clip_id}"]'
            ).wait_for(state="visible")
            page.locator(
                f'#clipList button[data-action="open-clip"][data-id="{clip_id}"]'
            ).click()
            page.locator("#detailDialog").wait_for(state="visible")
            page.wait_for_function(
                "clipId => document.querySelector('#copyCodeButton').dataset.clipId "
                "=== String(clipId) && !document.querySelector('#codeDetailSection').hidden",
                arg=clip_id,
            )

            page.locator("#detailContentEditor").fill(EDITED_CONTENT)
            with page.expect_response(
                lambda response: response.url.endswith(f"/api/clips/{clip_id}")
                and response.request.method == "PATCH"
            ) as edit_response_info:
                page.locator("#saveClipContent").click()
            edit_response = edit_response_info.value
            assert edit_response.status == 200, (
                f"Editing code snippet returned HTTP {edit_response.status}: "
                f"{edit_response.text()}"
            )

            versions = request_json(base_url, f"/api/clips/{clip_id}/versions")
            assert isinstance(versions, list), versions
            original_version = next(
                (version for version in versions if version.get("content") == ORIGINAL_CONTENT),
                None,
            )
            assert original_version is not None, versions
            version_id = original_version["id"]
            version_button = page.locator(
                f'.code-history-item[data-version-id="{version_id}"]'
            )
            version_button.wait_for(state="visible")
            version_button.click()
            page.locator("#codeHistorySelection").wait_for(state="visible")
            assert page.locator("#codeHistorySelectedContent").inner_text() == ORIGINAL_CONTENT

            with page.expect_response(
                lambda response: response.url.endswith(
                    f"/api/clips/{clip_id}/versions/{version_id}/diff"
                )
                and response.request.method == "GET"
            ) as diff_response_info:
                page.locator("#compareCodeVersion").click()
            diff_response = diff_response_info.value
            assert diff_response.status == 200, (
                f"Comparing versions returned HTTP {diff_response.status}: "
                f"{diff_response.text()}"
            )
            diff_result = diff_response.json()
            assert ORIGINAL_MARKER in diff_result.get("diff", ""), diff_result
            assert EDITED_MARKER in diff_result.get("diff", ""), diff_result
            page.locator("#codeHistoryComparison").wait_for(state="visible")
            assert page.locator("#codeHistoryCompareVersion").inner_text() == ORIGINAL_CONTENT
            assert page.locator("#codeHistoryCompareCurrent").inner_text() == EDITED_CONTENT
            assert ORIGINAL_MARKER in page.locator("#codeHistoryDiff").inner_text()
            assert EDITED_MARKER in page.locator("#codeHistoryDiff").inner_text()

            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response(
                lambda response: response.url.endswith(
                    f"/api/clips/{clip_id}/versions/{version_id}/restore"
                )
                and response.request.method == "POST"
            ) as restore_response_info:
                page.locator("#restoreCodeVersion").click()
            restore_response = restore_response_info.value
            assert restore_response.status == 200, (
                f"Restoring version returned HTTP {restore_response.status}: "
                f"{restore_response.text()}"
            )
            restored = restore_response.json()
            assert restored.get("content") == ORIGINAL_CONTENT, restored
            page.wait_for_function(
                "expected => document.querySelector('#detailContentEditor').value === expected",
                arg=ORIGINAL_CONTENT,
            )

            page.locator("#closeDialog").click()
            favorite_button = page.locator(
                f'#clipList button[data-action="toggle-favorite"][data-id="{clip_id}"]'
            )
            with page.expect_response(
                lambda response: response.url.endswith(f"/api/clips/{clip_id}/favorite")
                and response.request.method == "PATCH"
            ) as favorite_response_info:
                favorite_button.click()
            favorite_response = favorite_response_info.value
            assert favorite_response.status == 200, (
                f"Favoriting snippet returned HTTP {favorite_response.status}: "
                f"{favorite_response.text()}"
            )
            page.wait_for_function(
                "clipId => document.querySelector("
                "'#clipList button[data-action=\"toggle-favorite\"][data-id=\"' "
                "+ clipId + '\"]'"
                ")?.getAttribute('aria-pressed') === 'true'",
                arg=clip_id,
            )

            collection_id = create_collection_in_ui(page)
            page.locator(
                '#collectionList button[data-action="select-all"]'
            ).click()
            page.locator(
                f'#clipList select[data-clip="{clip_id}"]'
            ).wait_for(state="visible")
            add_clip_to_collection_in_ui(page, clip_id, collection_id)

            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            return clip_id, collection_id
        finally:
            browser.close()


def verify_persisted_state(base_url: str, clip_id: int, collection_id: int) -> None:
    clip = request_json(base_url, f"/api/clips/{clip_id}")
    assert clip.get("content") == ORIGINAL_CONTENT, clip
    assert clip.get("favorited") is True, clip

    versions = request_json(base_url, f"/api/clips/{clip_id}/versions")
    assert isinstance(versions, list), versions
    assert {version.get("content") for version in versions} == {
        ORIGINAL_CONTENT,
        EDITED_CONTENT,
    }, versions

    clips_in_collection = request_json(
        base_url, f"/api/clips?collection={collection_id}"
    )
    assert isinstance(clips_in_collection, list), clips_in_collection
    assert [int(item["id"]) for item in clips_in_collection] == [clip_id], clips_in_collection

    request = Request(
        f"{base_url}/api/bundle-export/download",
        data=json.dumps(
            {"clip_ids": [clip_id], "format": "markdown"}
        ).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=15) as response:
            assert response.status == 200, response.status
            markdown = response.read().decode("utf-8")
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"Markdown export returned HTTP {error.code}: {details}"
        ) from error
    assert ORIGINAL_MARKER in markdown, markdown
    assert EDITED_MARKER not in markdown, markdown


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-version-history-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clip_id, collection_id = run_browser_smoke(base_url)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

        server, base_url = start_server(database_path)
        try:
            verify_persisted_state(base_url, clip_id, collection_id)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

    print(
        "Snippet version history smoke passed: UI edits were diffed and restored, "
        "and restored content, favorites, collection membership, version history, "
        "and Markdown export survived a server restart."
    )


if __name__ == "__main__":
    main()
