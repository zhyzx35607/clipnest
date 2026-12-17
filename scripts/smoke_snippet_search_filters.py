#!/usr/bin/env python3
"""Exercise combined code-snippet filters and filtered ZIP export end to end."""

from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlencode

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_snippet_tag_search import chromium_executable


LANGUAGE = "Python"
TAG_ALPHA = "snippet-filter-smoke-alpha"
TAG_BETA = "snippet-filter-smoke-beta"
CODE_MARKER = "snippet_filter_search_marker_4821"
TARGET_TITLE = "Snippet search filter target"
TARGET_CONTENT = (
    "def filtered_search_target():\n"
    f"    return '{CODE_MARKER}'\n"
)
DECOY_CONTENT = "def filtered_search_decoy():\n    return 'no matching phrase'\n"
MISSING_PHRASE_TITLE = "Snippet filter missing phrase"
WRONG_LANGUAGE_TITLE = "Snippet filter wrong language"
MISSING_TAG_TITLE = "Snippet filter missing tag"
NON_CODE_TITLE = "Snippet filter non-code item"


def create_clip(
    base_url: str,
    *,
    title: str,
    content: str,
    tags: list[str],
    source_type: str = "code",
    language: str | None = LANGUAGE,
) -> dict[str, object]:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "content": content,
            "language": language,
            "source_type": source_type,
            "tags": tags,
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("title") == title, created
    assert created.get("source_type") == source_type, created
    assert created.get("tags") == tags, created
    return created


def seed_clips(base_url: str) -> tuple[int, list[int]]:
    both_tags = [TAG_ALPHA, TAG_BETA]
    target = create_clip(
        base_url,
        title=TARGET_TITLE,
        content=TARGET_CONTENT,
        tags=both_tags,
    )
    decoys = [
        create_clip(
            base_url,
            title=MISSING_PHRASE_TITLE,
            content=DECOY_CONTENT,
            tags=both_tags,
        ),
        create_clip(
            base_url,
            title=WRONG_LANGUAGE_TITLE,
            content=TARGET_CONTENT,
            tags=both_tags,
            language="JavaScript",
        ),
        create_clip(
            base_url,
            title=MISSING_TAG_TITLE,
            content=TARGET_CONTENT,
            tags=[TAG_ALPHA],
        ),
        create_clip(
            base_url,
            title=NON_CODE_TITLE,
            content=TARGET_CONTENT,
            tags=both_tags,
            source_type="text",
        ),
    ]
    return int(target["id"]), [int(clip["id"]) for clip in decoys]


def verify_api_filters(base_url: str, target_id: int, decoy_ids: list[int]) -> None:
    missing_phrase_id, wrong_language_id, missing_tag_id, non_code_id = decoy_ids
    openapi = request_json(base_url, "/openapi.json")
    clip_parameters = (
        openapi.get("paths", {})
        .get("/api/clips", {})
        .get("get", {})
        .get("parameters", [])
    )
    assert any(
        parameter.get("name") == "language" and parameter.get("in") == "query"
        for parameter in clip_parameters
    ), clip_parameters

    body_query = urlencode({"snippet_q": CODE_MARKER})
    body_results = request_json(base_url, f"/api/clips?{body_query}")
    assert isinstance(body_results, list), body_results
    assert {clip.get("id") for clip in body_results} == {
        target_id,
        wrong_language_id,
        missing_tag_id,
    }, body_results

    language_query = urlencode({"language": LANGUAGE.lower()})
    language_results = request_json(base_url, f"/api/clips?{language_query}")
    assert isinstance(language_results, list), language_results
    assert {clip.get("id") for clip in language_results} == {
        target_id,
        missing_phrase_id,
        missing_tag_id,
    }, language_results

    tags_query = urlencode([("tags", TAG_ALPHA), ("tags", TAG_BETA)])
    tags_results = request_json(base_url, f"/api/clips?{tags_query}")
    assert isinstance(tags_results, list), tags_results
    assert {clip.get("id") for clip in tags_results} == {
        target_id,
        missing_phrase_id,
        wrong_language_id,
        non_code_id,
    }, tags_results

    combined_query = urlencode(
        [
            ("snippet_q", CODE_MARKER),
            ("language", LANGUAGE.lower()),
            ("tags", TAG_ALPHA),
            ("tags", TAG_BETA),
        ]
    )
    results = request_json(base_url, f"/api/clips?{combined_query}")
    assert isinstance(results, list) and len(results) == 1, results
    match = results[0]
    assert match.get("id") == target_id, match
    assert match.get("title") == TARGET_TITLE, match
    assert match.get("source_type") == "code", match
    assert match.get("language") == LANGUAGE, match
    assert set(match.get("tags", [])) == {TAG_ALPHA, TAG_BETA}, match
    assert match.get("match_sources") == ["content"], match
    assert match.get("match_target") == "content", match
    assert match.get("match_phrase") == CODE_MARKER, match
    assert match.get("match_offset") == TARGET_CONTENT.index(CODE_MARKER), match
    assert CODE_MARKER in match.get("match_excerpt", ""), match
    assert match.get("match_body_available") is True, match


def assert_preview(response: object) -> None:
    assert response.status == 200, response.status
    preview = response.json()
    assert preview.get("count") == 1, preview
    assert [item.get("title") for item in preview.get("items", [])] == [
        TARGET_TITLE
    ], preview


def verify_browser_filters_and_export(
    base_url: str,
    target_id: int,
    download_directory: Path,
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
                accept_downloads=True,
                permissions=["clipboard-read", "clipboard-write"],
            )
            page = context.new_page()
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
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#snippetQueryFilter").wait_for(state="visible")
            page.locator('#languageFilter option[value="Python"]').wait_for(
                state="attached"
            )

            page.locator("#snippetQueryFilter").fill(CODE_MARKER)
            page.locator("#languageFilter").select_option(LANGUAGE)
            page.locator("#tagFilter").fill(f"{TAG_ALPHA}, {TAG_BETA}")
            page.locator("#filterForm button[type='submit']").click()
            page.wait_for_function(
                "expectedId => {"
                " const buttons = [...document.querySelectorAll('#clipList .clip-title')];"
                " return buttons.length === 1 && buttons[0].dataset.id === String(expectedId);"
                "}",
                arg=target_id,
            )
            assert page.locator("#clipList .clip-title").inner_text().strip() == TARGET_TITLE
            assert page.locator("#clipList .clip-title").count() == 1
            assert page.locator("#clipList .clip-title").get_attribute("data-id") == str(
                target_id
            )
            match_excerpt = page.locator("#clipList .clip-match-excerpt")
            assert match_excerpt.is_visible()
            assert CODE_MARKER in match_excerpt.inner_text(), match_excerpt.inner_text()
            assert match_excerpt.locator("mark").inner_text() == CODE_MARKER
            language_badge = page.locator(
                "#clipList .clip-card .code-language-badge"
            )
            assert language_badge.is_visible()
            assert language_badge.inner_text().strip() == LANGUAGE

            page.locator(
                f'#clipList button[data-action="copy-code-snippet"][data-id="{target_id}"]'
            ).click()
            assert page.evaluate("navigator.clipboard.readText()") == TARGET_CONTENT

            page.locator("#selectAllVisible").check()
            assert page.locator("#previewBundleExport").is_enabled()
            assert "已选 1 条" in page.locator("#bulkExportStatus").inner_text()
            with page.expect_response(
                lambda response: response.url.endswith("/api/bundle-export/preview")
            ) as initial_preview_info:
                page.locator("#previewBundleExport").click()
            assert_preview(initial_preview_info.value)
            page.locator("#bundleExportDialog[open]").wait_for(state="visible")
            assert page.locator("#bundleExportItems").inner_text().count(TARGET_TITLE) == 1

            with page.expect_response(
                lambda response: response.url.endswith("/api/bundle-export/preview")
            ) as zip_preview_info:
                page.locator("#bundleExportFormat").select_option("zip")
            assert_preview(zip_preview_info.value)

            with (
                page.expect_response(
                    lambda response: response.url.endswith("/api/bundle-export/download")
                ) as download_response_info,
                page.expect_download() as download_info,
            ):
                page.locator("#downloadBundleExport").click()
            download_response = download_response_info.value
            assert download_response.status == 200, download_response.status
            assert download_response.headers.get("content-type") == "application/zip", (
                download_response.headers
            )
            downloaded_file = download_directory / "filtered-snippets.zip"
            download_info.value.save_as(str(downloaded_file))
            with zipfile.ZipFile(downloaded_file) as archive:
                assert archive.testzip() is None
                manifest = json.loads(archive.read("索引.json").decode("utf-8"))
                records = manifest["收藏内容"]
                assert len(records) == 1, records
                assert [record["id"] for record in records] == [target_id], records
                record = records[0]
                assert record["标题"] == TARGET_TITLE, record
                assert record["标签"] == [TAG_ALPHA, TAG_BETA], record
                code_filename = record["代码文件"]
                assert archive.read(code_filename).decode("utf-8") == TARGET_CONTENT
                exported_text = archive.read("索引.md").decode("utf-8")
                for decoy_title in (
                    MISSING_PHRASE_TITLE,
                    WRONG_LANGUAGE_TITLE,
                    MISSING_TAG_TITLE,
                    NON_CODE_TITLE,
                ):
                    assert decoy_title not in exported_text, exported_text
                    assert decoy_title not in code_filename
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-search-filters-"
    ) as directory:
        temporary_directory = Path(directory)
        server, base_url = start_server(temporary_directory / "clipnest.sqlite3")
        try:
            target_id, decoy_ids = seed_clips(base_url)
            verify_api_filters(base_url, target_id, decoy_ids)
            verify_browser_filters_and_export(
                base_url,
                target_id,
                temporary_directory,
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}")
    print(
        "Snippet search filters smoke passed: combined API/UI filters, clipboard copy, "
        "visible-result selection, preview, and filtered ZIP export."
    )


if __name__ == "__main__":
    main()
