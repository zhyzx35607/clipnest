#!/usr/bin/env python3
"""Exercise code-content snippet search through a real ClipNest API server."""

from __future__ import annotations

import tempfile
from pathlib import Path
from urllib.parse import urlencode

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_snippet_tag_search import chromium_executable


TITLE = "Snippet content search smoke target"
LANGUAGE = "python"
CODE_MARKER = "snippet_content_search_smoke_marker"
CODE_CONTENT = f"def smoke_target():\n    return '{CODE_MARKER}'\n"
UNMATCHED_QUERY = "snippet_content_search_smoke_no_match"


def verify_snippet_search(base_url: str) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": TITLE,
            "content": CODE_CONTENT,
            "language": LANGUAGE,
            "source_type": "code",
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    clip_id = created["id"]
    assert created.get("title") == TITLE, created
    assert created.get("source_type") == "code", created
    assert created.get("language") == LANGUAGE, created

    query = urlencode({"snippet_q": CODE_MARKER})
    results = request_json(base_url, f"/api/clips?{query}")
    assert isinstance(results, list) and len(results) == 1, results
    match = results[0]
    assert match.get("id") == clip_id, match
    assert match.get("title") == TITLE, match
    assert match.get("source_type") == "code", match
    assert match.get("language") == LANGUAGE, match
    assert match.get("match_sources") == ["content"], match
    assert match.get("match_target") == "content", match
    assert match.get("match_phrase") == CODE_MARKER, match
    assert match.get("match_offset") == CODE_CONTENT.index(CODE_MARKER), match
    assert CODE_MARKER in match.get("match_excerpt", ""), match
    assert match.get("match_body_available") is True, match

    no_matches = request_json(
        base_url, f"/api/clips?{urlencode({'snippet_q': UNMATCHED_QUERY})}"
    )
    assert no_matches == [], no_matches
    return clip_id


def verify_browser_search(base_url: str, clip_id: int) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; use the repository requirements and "
            "an already-cached Chromium browser."
        ) from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(chromium_executable(playwright.chromium)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
            page.on(
                "console",
                lambda message: browser_errors.append(message.text)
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
            page.locator("#snippetQueryFilter").fill(CODE_MARKER)
            page.wait_for_function(
                "expectedId => {"
                " const titles = [...document.querySelectorAll('#clipList .clip-title')];"
                " return titles.length === 1 && titles[0].dataset.id === String(expectedId);"
                "}",
                arg=clip_id,
            )
            assert page.locator("#clipList .clip-title").inner_text().strip() == TITLE
            assert (
                page.locator("#clipList .code-language-badge").inner_text().strip()
                == LANGUAGE
            )
            assert CODE_MARKER in page.locator("#clipList .clip-summary").inner_text()

            page.locator("#snippetQueryFilter").fill(UNMATCHED_QUERY)
            empty_state = page.locator("#clipList .empty")
            empty_state.wait_for(state="visible")
            assert "没有找到匹配的代码片段正文" in empty_state.inner_text()
            assert page.locator("#clipList .clip-title").count() == 0
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-content-search-"
    ) as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clip_id = verify_snippet_search(base_url)
            verify_browser_search(base_url, clip_id)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}")
    print(
        "Snippet content search smoke passed: API and web results show the matching code, "
        "title, language, and no-match message."
    )


if __name__ == "__main__":
    main()
