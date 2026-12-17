#!/usr/bin/env python3
"""Exercise automatic code-snippet search and per-result copy in the web UI."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_snippet_tag_search import chromium_executable


TITLE_QUERY = "snippet_quick_search_title_marker_2741"
CONTENT_QUERY = "snippet_quick_search_content_marker_2742"
TAG_QUERY = "snippet-quick-search-tag-marker-2743"
UNMATCHED_QUERY = "snippet_quick_search_no_match_9837"
TITLE_TARGET_TITLE = f"Quick search title target {TITLE_QUERY}"
CONTENT_TARGET_TITLE = "Quick search content target"
TAG_TARGET_TITLE = "Quick search tag target"
TITLE_TARGET_CONTENT = "def title_target():\n    return 'title preview'\n"
CONTENT_TARGET_CONTENT = (
    "def content_target():\n"
    f"    return '{CONTENT_QUERY}'\n"
)
TAG_TARGET_CONTENT = "def tag_target():\n    return 'tag preview'\n"
TITLE_TARGET_TAG = "snippet-quick-search-title"
CONTENT_TARGET_TAG = "snippet-quick-search-content"
TAG_TARGET_TAG = TAG_QUERY
LANGUAGE = "python"


def create_code_clip(
    base_url: str,
    *,
    title: str,
    content: str,
    language: str,
    tag: str,
) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "content": content,
            "language": language,
            "source_type": "code",
            "tags": [tag],
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("title") == title, created
    assert created.get("source_type") == "code", created
    assert created.get("language") == language, created
    assert created.get("tags") == [tag], created
    return created["id"]


def seed_clips(base_url: str) -> tuple[int, int, int]:
    title_id = create_code_clip(
        base_url,
        title=TITLE_TARGET_TITLE,
        content=TITLE_TARGET_CONTENT,
        language=LANGUAGE,
        tag=TITLE_TARGET_TAG,
    )
    content_id = create_code_clip(
        base_url,
        title=CONTENT_TARGET_TITLE,
        content=CONTENT_TARGET_CONTENT,
        language=LANGUAGE,
        tag=CONTENT_TARGET_TAG,
    )
    tag_id = create_code_clip(
        base_url,
        title=TAG_TARGET_TITLE,
        content=TAG_TARGET_CONTENT,
        language=LANGUAGE,
        tag=TAG_TARGET_TAG,
    )
    return title_id, content_id, tag_id


def verify_api_search(
    base_url: str, title_id: int, content_id: int, tag_id: int
) -> None:
    expected_matches = (
        (TITLE_QUERY, title_id, "title", TITLE_TARGET_TITLE, TITLE_TARGET_TAG, TITLE_TARGET_CONTENT),
        (CONTENT_QUERY, content_id, "content", CONTENT_TARGET_TITLE, CONTENT_TARGET_TAG, CONTENT_TARGET_CONTENT),
        (TAG_QUERY, tag_id, "tags", TAG_TARGET_TITLE, TAG_TARGET_TAG, TAG_TARGET_CONTENT),
    )
    for query, clip_id, source, title, tag, content in expected_matches:
        matches = request_json(
            base_url,
            f"/api/clips?{urlencode({'q': query})}",
        )
        assert isinstance(matches, list) and len(matches) == 1, matches
        clip = matches[0]
        assert clip.get("id") == clip_id, clip
        assert clip.get("title") == title, clip
        assert clip.get("language") == LANGUAGE, clip
        assert clip.get("tags") == [tag], clip
        assert clip.get("content") == content, clip
        assert clip.get("match_sources") == [source], clip
        assert clip.get("match_target") == ("content" if source == "content" else None), clip
        assert clip.get("match_phrase") == query, clip
        assert query in clip.get("match_excerpt", ""), clip
        assert clip.get("match_body_available") is True, clip
        if source == "content":
            assert clip.get("match_offset") == content.index(query), clip

    no_matches = request_json(
        base_url,
        f"/api/clips?{urlencode({'q': UNMATCHED_QUERY})}",
    )
    assert no_matches == [], no_matches


def verify_saved_clips_unchanged(
    base_url: str, title_id: int, content_id: int, tag_id: int
) -> None:
    expected_clips = (
        (title_id, TITLE_TARGET_TITLE, TITLE_TARGET_CONTENT, TITLE_TARGET_TAG),
        (content_id, CONTENT_TARGET_TITLE, CONTENT_TARGET_CONTENT, CONTENT_TARGET_TAG),
        (tag_id, TAG_TARGET_TITLE, TAG_TARGET_CONTENT, TAG_TARGET_TAG),
    )
    for clip_id, title, content, tag in expected_clips:
        saved_clip = request_json(base_url, f"/api/clips/{clip_id}")
        assert saved_clip.get("title") == title, saved_clip
        assert saved_clip.get("content") == content, saved_clip
        assert saved_clip.get("tags") == [tag], saved_clip


def is_search_response(response: Any, query: str) -> bool:
    parsed_url = urlsplit(response.url)
    query_values = parse_qs(parsed_url.query, keep_blank_values=True)
    return (
        response.request.method == "GET"
        and parsed_url.path == "/api/clips"
        and query_values.get("q") == [query]
    )


def wait_for_result_ids(page: Any, expected_ids: set[int]) -> None:
    page.wait_for_function(
        "expectedIds => {"
        " const buttons = [...document.querySelectorAll('#clipList .clip-title')];"
        " const actualIds = buttons.map(button => Number(button.dataset.id));"
        " return actualIds.length === expectedIds.length && "
        "expectedIds.every(id => actualIds.includes(id));"
        "}",
        arg=sorted(expected_ids),
    )


def verify_browser_search(
    base_url: str, title_id: int, content_id: int, tag_id: int
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(chromium_executable(playwright.chromium)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            context = browser.new_context(
                permissions=["clipboard-read", "clipboard-write"]
            )
            page = context.new_page()
            page.on(
                "console",
                lambda message: browser_errors.append(f"console.error: {message.text}")
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on(
                "response",
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.goto(base_url, wait_until="domcontentloaded")
            search_input = page.locator("#queryFilter")
            search_input.wait_for(state="visible")

            for query, clip_id, title, tag, content, source in (
                (
                    TITLE_QUERY,
                    title_id,
                    TITLE_TARGET_TITLE,
                    TITLE_TARGET_TAG,
                    TITLE_TARGET_CONTENT,
                    "标题",
                ),
                (
                    CONTENT_QUERY,
                    content_id,
                    CONTENT_TARGET_TITLE,
                    CONTENT_TARGET_TAG,
                    CONTENT_TARGET_CONTENT,
                    "剪藏内容",
                ),
                (
                    TAG_QUERY,
                    tag_id,
                    TAG_TARGET_TITLE,
                    TAG_TARGET_TAG,
                    TAG_TARGET_CONTENT,
                    "标签",
                ),
            ):
                with page.expect_response(
                    lambda response: is_search_response(response, query)
                ) as search_response_info:
                    search_input.fill(query)
                search_response = search_response_info.value
                assert search_response.status == 200, search_response.status
                response_clips = search_response.json()
                assert isinstance(response_clips, list), response_clips
                assert [clip.get("id") for clip in response_clips] == [clip_id], response_clips
                wait_for_result_ids(page, {clip_id})

                card = page.locator(
                    f'#clipList .clip-card:has(.clip-title[data-id="{clip_id}"])'
                )
                assert card.locator(".clip-title").inner_text().strip() == title
                assert (
                    card.locator(".code-language-badge").inner_text().strip()
                    == LANGUAGE
                )
                assert card.locator(".clip-meta .tag").inner_text().strip() == tag
                assert content.strip() in card.locator(".clip-summary").inner_text()
                match_excerpt = card.locator(".clip-match-excerpt")
                assert match_excerpt.is_visible()
                assert query in match_excerpt.inner_text()
                assert match_excerpt.locator("mark").inner_text() == query
                assert source in card.locator(".clip-match-sources").first.inner_text()
                if clip_id == content_id:
                    card.locator('button[data-action="copy-code-snippet"]').click()
                    assert (
                        page.evaluate("navigator.clipboard.readText()")
                        == CONTENT_TARGET_CONTENT
                    )
                    assert not page.locator("#detailDialog").is_visible()

            with page.expect_response(
                lambda response: is_search_response(response, UNMATCHED_QUERY)
            ) as no_match_response_info:
                search_input.fill(UNMATCHED_QUERY)
            no_match_response = no_match_response_info.value
            assert no_match_response.status == 200, no_match_response.status
            assert no_match_response.json() == [], no_match_response.json()

            empty_state = page.locator("#clipList .empty")
            empty_state.wait_for(state="visible")
            assert (
                empty_state.inner_text().strip()
                == "没有符合筛选条件的剪藏。请调整或清除筛选条件。"
            )
            assert page.locator("#clipList .clip-title").count() == 0
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-snippet-quick-search-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            title_id, content_id, tag_id = seed_clips(base_url)
            verify_api_search(base_url, title_id, content_id, tag_id)
            verify_browser_search(base_url, title_id, content_id, tag_id)
            verify_saved_clips_unchanged(base_url, title_id, content_id, tag_id)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}")
    print(
        "Snippet quick search smoke passed: automatic API/UI matches, code previews, "
        "match context, exact result copy, and explicit no-match state."
    )


if __name__ == "__main__":
    main()
