#!/usr/bin/env python3
"""通过真实服务和浏览器验证搜索命中定位。"""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_snippet_tag_search import chromium_executable


PHRASE = "多命中定位标记"
TITLE = "搜索命中定位烟测样例"
UNMATCHED_QUERY = "search-hit-navigation-no-such-result"
HTML_LIKE = '<img src=x onerror="window.__clipnestHitXss=1">'
COLLECTION_NAME = "搜索命中定位烟测收藏集"
ALLOWED_ADDRESS_PARAMETERS = {
    "collection",
    "q",
    "clip",
    "match",
    "match_offset",
    "tags",
    "source",
    "snippet_q",
    "language",
    "archived",
    "favorited_only",
}


def use_short_temp_directory() -> None:
    os.environ["TMPDIR"] = "/tmp"
    tempfile.tempdir = "/tmp"


def assert_safe_address(page: Any, content: str) -> None:
    address = urlparse(page.url)
    assert address.username is None and address.password is None, page.url
    assert not address.fragment, page.url
    assert content not in page.url, "Clip body leaked into the browser address"
    assert set(parse_qs(address.query, keep_blank_values=True)) <= ALLOWED_ADDRESS_PARAMETERS
    assert not any(
        re.search(r"token|password|secret|credential|authorization|api[_-]?key", key, re.I)
        for key in parse_qs(address.query, keep_blank_values=True)
    ), page.url


def assert_restored_match(
    page: Any,
    *,
    query: str,
    collection_id: int,
    clip_id: int,
    content: str,
    offset: int,
) -> None:
    page.locator("#detailDialog").wait_for(state="visible")
    assert page.locator("#detailTitle").inner_text() == TITLE
    assert page.locator("#queryFilter").input_value() == query
    assert page.locator("#collectionFilter").input_value() == str(collection_id)
    assert page.locator("#detailBody [data-detail-content]").text_content() == content
    mark = page.locator("#detailBody [data-detail-content] mark")
    mark.wait_for(state="visible")
    assert mark.count() == 1
    assert mark.inner_text() == PHRASE
    marked_prefix = page.locator("#detailBody [data-detail-content]").evaluate(
        "element => {"
        " const mark = element.querySelector('mark');"
        " const range = document.createRange();"
        " range.selectNodeContents(element);"
        " range.setEndBefore(mark);"
        " return range.toString();"
        "}"
    )
    assert marked_prefix == content[:offset]
    assert page.locator("#matchLocationStatus").is_visible()
    address = urlparse(page.url)
    params = parse_qs(address.query)
    assert params.get("q") == [query], page.url
    assert params.get("collection") == [str(collection_id)], page.url
    assert params.get("clip") == [str(clip_id)], page.url
    assert params.get("match") == ["1"], page.url
    assert params.get("match_offset") == [str(offset)], page.url
    assert_safe_address(page, content)


def fixture_content() -> str:
    return (
        "🧭 搜索命中导航烟测。\n"
        + "前置内容甲" * 18
        + "\n首处匹配："
        + HTML_LIKE
        + "紧邻文字"
        + PHRASE
        + "。\n"
        + "中间内容乙" * 24
        + "\n第二处匹配："
        + PHRASE
        + "。\n"
        + "尾部内容丙" * 28
        + "\n末处匹配："
        + PHRASE
        + "。\n烟测结束。"
    )


def excerpt_for(content: str, offset: int) -> str:
    start = max(0, offset - 72)
    end = min(len(content), offset + len(PHRASE) + 72)
    excerpt = content[start:end]
    if start:
        excerpt = "…" + excerpt
    if end < len(content):
        excerpt += "…"
    return excerpt


def assert_search_response(
    base_url: str, clip_id: int, content: str
) -> list[dict[str, Any]]:
    response = request_json(
        base_url,
        f"/api/clips?{urlencode({'q': f'\"{PHRASE}\"'})}",
    )
    assert isinstance(response, list), response
    matches = [clip for clip in response if clip.get("id") == clip_id]
    assert len(matches) == 1, f"Expected one search result for {clip_id}: {response!r}"
    match = matches[0]
    expected_offsets: list[int] = []
    search_from = 0
    while True:
        offset = content.find(PHRASE, search_from)
        if offset < 0:
            break
        expected_offsets.append(offset)
        search_from = offset + 1

    hits = match.get("match_hits")
    assert match.get("match_target") == "content", match
    assert match.get("match_phrase") == PHRASE, match
    assert match.get("match_offset") == expected_offsets[0], match
    assert isinstance(hits, list) and len(hits) == len(expected_offsets) == 3, match
    assert [hit.get("offset") for hit in hits] == expected_offsets, hits
    assert [hit.get("excerpt") for hit in hits] == [
        excerpt_for(content, offset) for offset in expected_offsets
    ], hits
    assert HTML_LIKE in hits[0]["excerpt"], hits[0]
    return hits


def run_browser_smoke(
    base_url: str,
    clip_id: int,
    code_clip_id: int,
    collection_id: int,
    content: str,
    hits: list[dict[str, Any]],
    evidence_dir: Path,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; use the repository environment and "
            "an already-cached Chromium browser."
        ) from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        executable = chromium_executable(playwright.chromium)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(executable),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            context = browser.new_context()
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
            page.locator("#queryFilter").wait_for(state="visible")
            query = f'"{PHRASE}"'
            page.locator("#queryFilter").fill(query)
            collection_filter = page.locator("#collectionFilter")
            collection_filter.locator(f'option[value="{collection_id}"]').wait_for(
                state="attached"
            )
            collection_filter.select_option(str(collection_id))

            card = page.locator("#clipList .clip-card").filter(
                has=page.locator(f'.clip-title[data-id="{clip_id}"]')
            )
            actions = card.locator('button[data-action="open-match"]')
            page.wait_for_function(
                "({clipId, count}) => {"
                " const card = [...document.querySelectorAll('#clipList .clip-card')].find(item =>"
                " item.querySelector(`.clip-title[data-id=\"${clipId}\"]`));"
                " return Boolean(card) && card.querySelectorAll('button[data-action=\"open-match\"]').length === count;"
                "}",
                arg={"clipId": clip_id, "count": len(hits)},
            )
            assert actions.count() == len(hits), actions.count()
            assert page.evaluate(
                "({query, clipId, collectionId}) => {"
                " const params = new URLSearchParams(window.location.search);"
                " return params.get('q') === query &&"
                " params.get('collection') === String(collectionId) && !params.has('clip') &&"
                " document.querySelector(`#clipList .clip-title[data-id=\"${clipId}\"]`) !== null;"
                "}",
                {"query": query, "clipId": clip_id, "collectionId": collection_id},
            )
            assert page.locator("#collectionFilter").input_value() == str(collection_id)
            assert_safe_address(page, content)
            page.reload(wait_until="domcontentloaded")
            page.locator("#queryFilter").wait_for(state="visible")
            assert page.locator("#queryFilter").input_value() == query
            assert page.locator("#collectionFilter").input_value() == str(collection_id)
            page.wait_for_function(
                "({clipId, count}) => {"
                " const card = [...document.querySelectorAll('#clipList .clip-card')].find(item =>"
                " item.querySelector(`.clip-title[data-id=\"${clipId}\"]`));"
                " return Boolean(card) && card.querySelectorAll('button[data-action=\"open-match\"]').length === count;"
                "}",
                arg={"clipId": clip_id, "count": len(hits)},
            )
            actions.nth(1).click()
            page.locator("#detailDialog").wait_for(state="visible")
            chosen_hit = hits[1]
            assert_restored_match(
                page,
                query=query,
                collection_id=collection_id,
                clip_id=clip_id,
                content=content,
                offset=chosen_hit["offset"],
            )
            detail_url = page.url
            direct_page = page.context.new_page()
            direct_page.on(
                "console",
                lambda message: browser_errors.append(f"console.error: {message.text}")
                if message.type == "error"
                else None,
            )
            direct_page.on(
                "pageerror", lambda error: browser_errors.append(f"pageerror: {error}")
            )
            direct_page.goto(detail_url, wait_until="domcontentloaded")
            assert_restored_match(
                direct_page,
                query=query,
                collection_id=collection_id,
                clip_id=clip_id,
                content=content,
                offset=chosen_hit["offset"],
            )
            direct_page.close()

            assert page.evaluate(
                "({query, clipId}) => {"
                " const params = new URLSearchParams(window.location.search);"
                " return params.get('q') === query && params.get('clip') === String(clipId);"
                "}",
                {"query": query, "clipId": clip_id},
            )
            page.reload(wait_until="domcontentloaded")
            assert_restored_match(
                page,
                query=query,
                collection_id=collection_id,
                clip_id=clip_id,
                content=content,
                offset=chosen_hit["offset"],
            )
            page.go_back(wait_until="domcontentloaded")
            page.locator("#detailDialog").wait_for(state="hidden")
            assert page.locator("#queryFilter").input_value() == query
            assert page.locator("#collectionFilter").input_value() == str(collection_id)
            assert_safe_address(page, content)
            page.go_forward(wait_until="domcontentloaded")
            assert_restored_match(
                page,
                query=query,
                collection_id=collection_id,
                clip_id=clip_id,
                content=content,
                offset=chosen_hit["offset"],
            )
            page.locator("#closeDialog").click()
            page.locator("#detailDialog").wait_for(state="hidden")

            for index, hit in enumerate(hits):
                action = actions.nth(index)
                assert action.get_attribute("data-match-target") == "content"
                assert action.get_attribute("data-match-offset") == str(hit["offset"])
                assert action.get_attribute("data-match-phrase") == PHRASE
            page.screenshot(path=str(evidence_dir / "search-results.png"), full_page=True)

            excerpt_text = "\n".join(card.locator(".clip-match-excerpt").all_text_contents())
            assert HTML_LIKE in excerpt_text, excerpt_text
            assert card.locator(".clip-match-excerpt img, .clip-match-excerpt script").count() == 0
            assert page.evaluate("window.__clipnestHitXss === true") is False

            for index, hit in enumerate(hits):
                actions.nth(index).click()
                page.locator("#detailDialog").wait_for(state="visible")
                content_body = page.locator("#detailBody [data-detail-content]")
                content_body.wait_for(state="visible")
                mark = content_body.locator("mark")
                mark.wait_for(state="visible")
                assert mark.count() == 1, mark.count()
                assert mark.inner_text() == PHRASE, mark.inner_text()
                assert content_body.text_content() == content, "Detail content changed during navigation"
                marked_prefix = content_body.evaluate(
                    "element => {"
                    " const mark = element.querySelector('mark');"
                    " const range = document.createRange();"
                    " range.selectNodeContents(element);"
                    " range.setEndBefore(mark);"
                    " return range.toString();"
                    "}"
                )
                assert marked_prefix == content[: hit["offset"]], (
                    f"Hit {index + 1} was marked at a different offset: "
                    f"expected {hit['offset']}, got prefix {len(marked_prefix)} chars"
                )
                assert page.locator("#matchLocationStatus").is_visible()
                page.wait_for_timeout(100)
                assert page.evaluate("window.__clipnestHitXss === true") is False
                assert page.locator("#detailBody img, #detailBody script").count() == 0
                page.screenshot(
                    path=str(evidence_dir / f"detail-hit-{index + 1}.png"),
                    full_page=True,
                )

                page.locator("#returnToSearchResults").click()
                page.locator("#detailDialog").wait_for(state="hidden")
                assert page.locator("#queryFilter").input_value() == query
                assert actions.count() == len(hits)
                assert [
                    int(actions.nth(hit_index).get_attribute("data-match-offset") or "-1")
                    for hit_index in range(actions.count())
                ] == [item["offset"] for item in hits]

            code_card = page.locator("#clipList .clip-card").filter(
                has=page.locator(f'.clip-title[data-id="{code_clip_id}"]')
            )
            code_actions = code_card.locator('button[data-action="open-match"]')
            page.wait_for_function(
                "({clipId, count}) => {"
                " const card = [...document.querySelectorAll('#clipList .clip-card')].find(item =>"
                " item.querySelector(`.clip-title[data-id=\"${clipId}\"]`));"
                " return Boolean(card) && card.querySelectorAll('button[data-action=\"open-match\"]').length === count;"
                "}",
                arg={"clipId": code_clip_id, "count": len(hits)},
            )
            assert code_actions.count() == len(hits), code_actions.count()
            code_actions.first.click()
            page.locator("#detailDialog").wait_for(state="visible")
            code_body = page.locator("#codePreview code")
            code_body.wait_for(state="visible")
            code_mark = code_body.locator("mark")
            code_mark.wait_for(state="visible")
            first_code_hit = hits[0]
            assert code_mark.count() == 1, code_mark.count()
            assert code_mark.inner_text() == PHRASE, code_mark.inner_text()
            assert code_body.text_content() == content
            marked_prefix = code_body.evaluate(
                "element => {"
                " const mark = element.querySelector('mark');"
                " const range = document.createRange();"
                " range.selectNodeContents(element);"
                " range.setEndBefore(mark);"
                " return range.toString();"
                "}"
            )
            assert marked_prefix == content[: first_code_hit["offset"]]
            assert page.locator("#matchLocationStatus").is_visible()
            page.screenshot(
                path=str(evidence_dir / "code-detail-hit.png"), full_page=True
            )
            page.locator("#returnToSearchResults").click()
            page.locator("#detailDialog").wait_for(state="hidden")
            assert code_actions.count() == len(hits)

            page.locator("#queryFilter").fill(UNMATCHED_QUERY)
            empty_state = page.locator("#clipList .empty")
            empty_state.wait_for(state="visible")
            assert "没有符合筛选条件的剪藏" in empty_state.inner_text()
            assert page.locator("#clipList .clip-title").count() == 0
            page.screenshot(path=str(evidence_dir / "no-matches.png"), full_page=True)

            page.wait_for_timeout(100)
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(browser_errors)
        finally:
            browser.close()


def main() -> None:
    use_short_temp_directory()
    evidence_dir = Path(
        tempfile.mkdtemp(
            prefix="clipnest-search-hit-navigation-evidence-",
            dir=os.environ.get("TMPDIR") or None,
        )
    )
    try:
        with tempfile.TemporaryDirectory(
            prefix="clipnest-search-hit-navigation-db-",
            dir=os.environ.get("TMPDIR") or None,
        ) as database_dir:
            database_path = Path(database_dir) / "clipnest.sqlite3"
            server, base_url = start_server(database_path)
            try:
                content = fixture_content()
                created = request_json(
                    base_url,
                    "/api/clips",
                    method="POST",
                    payload={
                        "title": TITLE,
                        "content": content,
                        "source_type": "text",
                    },
                )
                assert isinstance(created, dict) and isinstance(created.get("id"), int), created
                clip_id = created["id"]
                code_created = request_json(
                    base_url,
                    "/api/clips",
                    method="POST",
                    payload={
                        "title": f"{TITLE}（代码）",
                        "content": content,
                        "source_type": "code",
                    },
                )
                assert isinstance(code_created, dict) and isinstance(
                    code_created.get("id"), int
                ), code_created
                code_clip_id = code_created["id"]
                collection = request_json(
                    base_url,
                    "/api/collections",
                    method="POST",
                    payload={"name": COLLECTION_NAME},
                )
                assert isinstance(collection, dict) and isinstance(
                    collection.get("id"), int
                ), collection
                collection_id = collection["id"]
                for member_clip_id in (clip_id, code_clip_id):
                    membership = request_json(
                        base_url,
                        f"/api/collections/{collection_id}/clips/{member_clip_id}",
                        method="PUT",
                    )
                    assert isinstance(membership, dict), membership
                hits = assert_search_response(base_url, clip_id, content)
                assert_search_response(base_url, code_clip_id, content)
                run_browser_smoke(
                    base_url,
                    clip_id,
                    code_clip_id,
                    collection_id,
                    content,
                    hits,
                    evidence_dir,
                )

                with sqlite3.connect(database_path) as connection:
                    saved_content = connection.execute(
                        "SELECT id, content FROM clips WHERE id IN (?, ?)",
                        (clip_id, code_clip_id),
                    ).fetchall()
                assert dict(saved_content) == {
                    clip_id: content,
                    code_clip_id: content,
                }, "Search hit navigation modified clips.content"
            finally:
                details = stop_server(server)
                if details.strip():
                    print(f"ClipNest server output:\n{details}")
        print(
            "搜索命中导航烟测通过：API 偏移/摘要、文字与代码多处定位、返回搜索、"
            "无结果、HTML 文本安全渲染及 SQLite 正文不变。"
        )
    finally:
        print(f"截图证据目录：{evidence_dir}")


if __name__ == "__main__":
    main()
