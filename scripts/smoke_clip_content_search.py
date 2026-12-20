#!/usr/bin/env python3
"""Exercise general clip title and body search through the API and web UI."""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_snippet_tag_search import chromium_executable


TITLE_QUERY = "title marker"
BODY_QUERY = "clip_content_search_body_marker"
UNMATCHED_QUERY = "内容搜索烟测中不存在的中文词条"
TARGET_TITLE = "Clip content search title marker fixture"
BODY_TITLE = "Body content search target fixture"
OTHER_SOURCE_TITLE = "Body content search other source fixture"
IRRELEVANT_TITLE = "Unrelated clip content search fixture"
TARGET_SOURCE = "docs.example.test"
TARGET_CONTENT = (
    "The first paragraph contains "
    f"{BODY_QUERY} and a little context.\n"
    f"A later line contains {BODY_QUERY} for a second match."
)
NO_RESULTS_MESSAGE = "没有符合筛选条件的剪藏。请调整或清除筛选条件。"


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def snapshot_database(
    database_path: Path,
) -> dict[str, tuple[tuple[str, ...], tuple[Any, ...]]]:
    """Capture every non-internal table's schema and rows in stable order."""

    database_uri = f"{database_path.resolve().as_uri()}?mode=ro"
    snapshot: dict[str, tuple[tuple[str, ...], tuple[Any, ...]]] = {}
    with sqlite3.connect(database_uri, uri=True) as connection:
        table_rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for (table_name,) in table_rows:
            quoted_name = quote_identifier(table_name)
            columns = tuple(
                row[1]
                for row in connection.execute(f"PRAGMA table_info({quoted_name})")
            )
            rows = tuple(
                sorted(
                    (tuple(row) for row in connection.execute(
                        f"SELECT * FROM {quoted_name}"
                    )),
                    key=repr,
                )
            )
            snapshot[table_name] = (columns, rows)
    return snapshot


def create_clip(base_url: str, *, title: str, url: str, content: str = "") -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={"title": title, "url": url, "content": content},
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("title") == title, created
    return created["id"]


def create_fixtures(base_url: str) -> dict[str, int]:
    return {
        "title": create_clip(
            base_url,
            title=TARGET_TITLE,
            url="https://titles.example.test/title-fixture",
        ),
        "body": create_clip(
            base_url,
            title=BODY_TITLE,
            url=f"https://{TARGET_SOURCE}/body-fixture",
            content=TARGET_CONTENT,
        ),
        "other_source": create_clip(
            base_url,
            title=OTHER_SOURCE_TITLE,
            url="https://archive.example.test/body-fixture",
            content=f"Another source contains {BODY_QUERY}.",
        ),
        "irrelevant": create_clip(
            base_url,
            title=IRRELEVANT_TITLE,
            url="https://unrelated.example.test/fixture",
            content="No search markers are present here.",
        ),
    }


def clips_for_query(base_url: str, params: dict[str, str]) -> list[dict[str, Any]]:
    response = request_json(base_url, f"/api/clips?{urlencode(params)}")
    assert isinstance(response, list), response
    return response


def verify_api(base_url: str, clip_ids: dict[str, int]) -> None:
    title_results = clips_for_query(base_url, {"q": TITLE_QUERY})
    assert [clip.get("id") for clip in title_results] == [clip_ids["title"]], (
        title_results
    )
    title_match = title_results[0]
    assert title_match.get("match_sources") == ["title"], title_match
    assert title_match.get("match_target") is None, title_match
    assert title_match.get("match_phrase") == TITLE_QUERY, title_match

    body_results = clips_for_query(base_url, {"q": BODY_QUERY})
    assert {clip.get("id") for clip in body_results} == {
        clip_ids["body"],
        clip_ids["other_source"],
    }, body_results

    filtered_results = clips_for_query(
        base_url, {"q": BODY_QUERY, "source": TARGET_SOURCE}
    )
    assert [clip.get("id") for clip in filtered_results] == [clip_ids["body"]], (
        filtered_results
    )
    body_match = filtered_results[0]
    expected_offsets = [
        TARGET_CONTENT.index(BODY_QUERY),
        TARGET_CONTENT.index(BODY_QUERY, TARGET_CONTENT.index(BODY_QUERY) + 1),
    ]
    assert body_match.get("match_sources") == ["content"], body_match
    assert body_match.get("match_target") == "content", body_match
    assert body_match.get("match_phrase") == BODY_QUERY, body_match
    assert body_match.get("match_offset") == expected_offsets[0], body_match
    assert [hit.get("offset") for hit in body_match.get("match_hits", [])] == (
        expected_offsets
    ), body_match
    assert all(
        BODY_QUERY in hit.get("excerpt", "")
        for hit in body_match.get("match_hits", [])
    ), body_match

    assert clips_for_query(base_url, {"q": UNMATCHED_QUERY}) == []


def verify_browser(base_url: str, clip_ids: dict[str, int]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; use the repository requirements and "
            "an available Chromium browser."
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

            page.locator("#queryFilter").fill(TITLE_QUERY)
            page.wait_for_function(
                "expectedId => {"
                " const titles = [...document.querySelectorAll('#clipList .clip-title')];"
                " return titles.length === 1 && titles[0].dataset.id === String(expectedId);"
                "}",
                arg=clip_ids["title"],
            )
            title_button = page.locator(
                f'#clipList .clip-title[data-id="{clip_ids["title"]}"]'
            )
            assert title_button.inner_text().strip() == TARGET_TITLE

            page.locator("#queryFilter").fill(BODY_QUERY)
            page.locator("#sourceFilter").fill(TARGET_SOURCE)
            page.wait_for_function(
                "expectedId => {"
                " const titles = [...document.querySelectorAll('#clipList .clip-title')];"
                " return titles.length === 1 && titles[0].dataset.id === String(expectedId) &&"
                " document.querySelector('#sourceFilterStatus')?.textContent.trim() ==="
                " '来源网站：docs.example.test';"
                "}",
                arg=clip_ids["body"],
            )
            body_title = page.locator(
                f'#clipList .clip-title[data-id="{clip_ids["body"]}"]'
            )
            assert body_title.inner_text().strip() == BODY_TITLE
            card = page.locator(
                f'#clipList article.clip-card:has(.clip-title[data-id="{clip_ids["body"]}"])'
            )
            assert card.count() == 1, page.locator("#clipList").inner_text()
            match_sources = card.locator(".clip-match-sources")
            assert match_sources.count() == 1, card.inner_text()
            assert "剪藏内容" in match_sources.inner_text()
            hit_items = card.locator(".clip-match-hit")
            assert hit_items.count() == 2
            expected_offsets = [
                TARGET_CONTENT.index(BODY_QUERY),
                TARGET_CONTENT.index(BODY_QUERY, TARGET_CONTENT.index(BODY_QUERY) + 1),
            ]
            for index, expected_offset in enumerate(expected_offsets):
                hit = hit_items.nth(index)
                assert BODY_QUERY in hit.locator(".clip-match-excerpt").inner_text()
                action = hit.locator(".clip-match-action")
                assert action.get_attribute("data-match-target") == "content"
                assert action.get_attribute("data-match-phrase") == BODY_QUERY
                assert action.get_attribute("data-match-offset") == str(expected_offset)
                assert "打开并定位" in action.inner_text()

            page.locator("#queryFilter").fill(UNMATCHED_QUERY)
            empty_state = page.locator("#clipList .empty")
            empty_state.wait_for(state="visible")
            assert empty_state.inner_text().strip() == NO_RESULTS_MESSAGE
            assert page.locator("#clipList .clip-title").count() == 0
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-content-search-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clip_ids = create_fixtures(base_url)
            before_search = snapshot_database(database_path)
            verify_api(base_url, clip_ids)
            verify_browser(base_url, clip_ids)
            after_search = snapshot_database(database_path)
            assert after_search == before_search, (
                "Search changed SQLite table schema or rows"
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}")
    print(
        "Clip content search smoke passed: title/body matching, source filtering, "
        "Chinese no-result UI, match excerpts and offsets, and read-only database snapshot."
    )


if __name__ == "__main__":
    main()
