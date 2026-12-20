#!/usr/bin/env python3
"""Exercise code-snippet collections through the API and browser UI."""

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


TARGET_COLLECTION = "Snippet collections smoke target"
OTHER_COLLECTION = "Snippet collections smoke other"
FIRST_TITLE = "Snippet collections smoke first"
SECOND_TITLE = "Snippet collections smoke second"
OTHER_TITLE = "Snippet collections smoke unrelated"
FIRST_MARKER = "snippet_collections_smoke_first_marker"
SECOND_MARKER = "snippet_collections_smoke_second_marker"
OTHER_MARKER = "snippet_collections_smoke_other_marker"
FIRST_CONTENT = f"def first_snippet():\n    return '{FIRST_MARKER}'"
SECOND_CONTENT = f"def second_snippet():\n    return '{SECOND_MARKER}'"
OTHER_CONTENT = f"def unrelated_snippet():\n    return '{OTHER_MARKER}'"


def create_snippets(base_url: str) -> tuple[int, int, int]:
    clip_ids: list[int] = []
    for title, content in (
        (FIRST_TITLE, FIRST_CONTENT),
        (SECOND_TITLE, SECOND_CONTENT),
        (OTHER_TITLE, OTHER_CONTENT),
    ):
        created = request_json(
            base_url,
            "/api/clips",
            method="POST",
            payload={
                "title": title,
                "content": content,
                "source_type": "code",
                "language": "python",
            },
        )
        assert isinstance(created, dict) and isinstance(created.get("id"), int), created
        clip_ids.append(created["id"])
    return clip_ids[0], clip_ids[1], clip_ids[2]


def list_clip_ids(base_url: str, path: str) -> list[int]:
    clips = request_json(base_url, path)
    assert isinstance(clips, list), clips
    return [int(clip["id"]) for clip in clips]


def verify_collection_memberships(
    base_url: str,
    target_collection_id: int,
    other_collection_id: int,
    target_clip_ids: list[int],
    other_clip_id: int,
) -> None:
    target_query = urlencode({"collection": target_collection_id})
    other_query = urlencode({"collection": other_collection_id})
    target_ids = list_clip_ids(base_url, f"/api/clips?{target_query}")
    other_ids = list_clip_ids(base_url, f"/api/clips?{other_query}")
    assert set(target_ids) == set(target_clip_ids), (
        f"Target collection contains {target_ids!r}; expected {target_clip_ids!r}"
    )
    assert other_ids == [other_clip_id], (
        f"Other collection contains {other_ids!r}; expected {[other_clip_id]!r}"
    )
    assert not set(target_ids).intersection(other_ids), (
        f"Collection membership leaked across groups: {target_ids!r}, {other_ids!r}"
    )


def wait_for_clip_ids(page: Any, expected_ids: list[int]) -> None:
    page.wait_for_function(
        "expected => {"
        "const actual = [...document.querySelectorAll("
        "'#clipList input[data-clip-id]')].map(input => Number(input.dataset.clipId));"
        "actual.sort((a, b) => a - b);"
        "expected.sort((a, b) => a - b);"
        "return JSON.stringify(actual) === JSON.stringify(expected);"
        "}",
        arg=expected_ids,
    )


def create_collection_in_ui(page: Any, name: str) -> int:
    page.locator("#collectionName").fill(name)
    with page.expect_response(
        lambda response: response.url.endswith("/api/collections")
        and response.request.method == "POST"
    ) as response_info:
        page.locator('#collectionForm button[type="submit"]').click()
    response = response_info.value
    assert response.status == 201, (
        f"Creating collection {name!r} returned HTTP {response.status}: "
        f"{response.text()}"
    )
    collection = response.json()
    assert isinstance(collection.get("id"), int), collection
    return collection["id"]


def add_clip_to_collection_in_ui(
    page: Any, clip_id: int, collection_id: int
) -> None:
    collection_select = page.locator(
        f'#clipList select[data-clip="{clip_id}"]'
    )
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
        f"Adding clip {clip_id} returned HTTP {response.status}: {response.text()}"
    )


def run_browser_smoke(
    base_url: str,
    first_clip_id: int,
    second_clip_id: int,
    other_clip_id: int,
) -> tuple[int, int]:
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
            context = browser.new_context(
                permissions=["clipboard-read", "clipboard-write"]
            )
            page = context.new_page()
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
            target_collection_id = create_collection_in_ui(page, TARGET_COLLECTION)
            other_collection_id = create_collection_in_ui(page, OTHER_COLLECTION)

            page.locator(
                '#collectionList button[data-action="select-all"]'
            ).click()
            wait_for_clip_ids(page, [first_clip_id, second_clip_id, other_clip_id])
            add_clip_to_collection_in_ui(page, first_clip_id, target_collection_id)
            add_clip_to_collection_in_ui(page, second_clip_id, target_collection_id)
            add_clip_to_collection_in_ui(page, other_clip_id, other_collection_id)

            target_collection_button = page.locator(
                '#collectionList button[data-action="select-collection"]'
                f'[data-id="{target_collection_id}"]'
            )
            target_collection_button.click()
            wait_for_clip_ids(page, [first_clip_id, second_clip_id])

            page.locator("#snippetQueryFilter").fill(FIRST_MARKER)
            wait_for_clip_ids(page, [first_clip_id])
            first_checkbox = page.locator(
                f'#clipList input[data-clip-id="{first_clip_id}"]'
            )
            first_checkbox.check()
            page.wait_for_function(
                "expected => document.querySelector('#codeSnippetMergePreview').value === expected",
                arg=FIRST_CONTENT,
            )

            page.locator("#snippetQueryFilter").fill(SECOND_MARKER)
            wait_for_clip_ids(page, [second_clip_id])
            page.wait_for_function(
                "document.querySelector('#codeSnippetMergePreview').value === ''",
            )
            assert (
                page.locator("#codeSnippetMergeCount").inner_text()
                == "已选 0 段代码"
            )
            second_checkbox = page.locator(
                f'#clipList input[data-clip-id="{second_clip_id}"]'
            )
            assert not second_checkbox.is_checked()
            second_checkbox.check()
            page.wait_for_function(
                "expected => document.querySelector('#codeSnippetMergePreview').value === expected",
                arg=SECOND_CONTENT,
            )
            assert (
                page.locator("#codeSnippetMergeCount").inner_text()
                == "已选 1 段代码"
            )

            page.locator("#snippetQueryFilter").fill("")
            wait_for_clip_ids(page, [first_clip_id, second_clip_id])
            page.wait_for_function(
                "document.querySelector('#codeSnippetMergePreview').value === ''",
            )
            assert (
                page.locator("#codeSnippetMergeCount").inner_text()
                == "已选 0 段代码"
            )
            first_checkbox = page.locator(
                f'#clipList input[data-clip-id="{first_clip_id}"]'
            )
            second_checkbox = page.locator(
                f'#clipList input[data-clip-id="{second_clip_id}"]'
            )
            assert not first_checkbox.is_checked()
            assert not second_checkbox.is_checked()
            first_checkbox.check()
            second_checkbox.check()
            combined_content = f"{FIRST_CONTENT}\n\n{SECOND_CONTENT}"
            page.wait_for_function(
                "expected => document.querySelector('#codeSnippetMergePreview').value === expected",
                arg=combined_content,
            )
            assert "2" in page.locator("#codeSnippetMergeCount").inner_text()
            page.locator("#copyCodeSnippetMerge").click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=combined_content,
                timeout=10_000,
            )
            assert page.evaluate("navigator.clipboard.readText()") == combined_content

            page.locator("#snippetQueryFilter").fill("")
            wait_for_clip_ids(page, [first_clip_id, second_clip_id])
            page.locator(
                '#collectionList button[data-action="select-collection"]'
                f'[data-id="{other_collection_id}"]'
            ).click()
            wait_for_clip_ids(page, [other_clip_id])

            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()

    return target_collection_id, other_collection_id


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-snippet-collections-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            first_clip_id, second_clip_id, other_clip_id = create_snippets(base_url)
            target_collection_id, other_collection_id = run_browser_smoke(
                base_url,
                first_clip_id,
                second_clip_id,
                other_clip_id,
            )
            verify_collection_memberships(
                base_url,
                target_collection_id,
                other_collection_id,
                [first_clip_id, second_clip_id],
                other_clip_id,
            )

            search_query = urlencode(
                {
                    "collection": target_collection_id,
                    "snippet_q": FIRST_MARKER,
                }
            )
            assert list_clip_ids(base_url, f"/api/clips?{search_query}") == [
                first_clip_id
            ]
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

    print(
        "Snippet collections smoke passed: snippets were grouped and filtered, "
        "search selection fed the merge preview and clipboard, and the other "
        "collection remained isolated."
    )


if __name__ == "__main__":
    main()
