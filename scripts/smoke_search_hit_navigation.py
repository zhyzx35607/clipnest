#!/usr/bin/env python3
"""通过真实服务和浏览器验证搜索命中定位。"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_snippet_tag_search import chromium_executable


PHRASE = "多命中定位标记"
TITLE = "搜索命中定位烟测样例"
UNMATCHED_QUERY = "search-hit-navigation-no-such-result"
HTML_LIKE = '<img src=x onerror="window.__clipnestHitXss=1">'


def use_short_temp_directory() -> None:
    """Keep Chromium's profile/socket paths short in deep CI workspaces."""
    os.environ["TMPDIR"] = "/tmp"
    tempfile.tempdir = "/tmp"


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
    print(f"API 搜索原始响应：{json.dumps(response, ensure_ascii=False)}", flush=True)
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
    print(
        f"PASS API 正文搜索：clip_id={clip_id}，关键词={PHRASE!r}，"
        f"3 处 Unicode 码点偏移={expected_offsets}，全部摘要逐字一致。",
        flush=True,
    )
    return hits


def run_browser_smoke(
    base_url: str,
    code_clip_id: int,
    content: str,
    hits: list[dict[str, Any]],
    evidence_dir: Path,
) -> int:
    try:
        from playwright.sync_api import expect, sync_playwright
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
            print(f"真实浏览器：Chromium {browser.version}，可执行文件={executable}", flush=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1080})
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
            page.locator("#clipForm").wait_for(state="visible")
            page.locator("#clipTitle").fill(TITLE)
            page.locator("#clipContent").fill(content)
            page.locator("#saveAsCode").uncheck()
            with page.expect_response(
                lambda response: response.url.endswith("/api/clips")
                and response.request.method == "POST"
            ) as response_info:
                page.locator('#clipForm button[type="submit"]').click()
            save_response = response_info.value
            assert save_response.status == 201, save_response.text()
            created = save_response.json()
            assert isinstance(created, dict) and isinstance(created.get("id"), int), created
            assert created.get("title") == TITLE, created
            assert created.get("source_type") == "text", created
            assert created.get("content") == content, created
            clip_id = created["id"]
            page.locator(f'#clipList .clip-title[data-id="{clip_id}"]').wait_for(state="visible")
            expect(page.locator("#clipTitle")).to_have_value("")
            page.screenshot(path=str(evidence_dir / "article-saved.png"), full_page=True)
            print(
                f"PASS 浏览器保存文章：POST /api/clips HTTP {save_response.status}，"
                f"clip_id={clip_id}，标题={TITLE!r}，正文 {len(content)} 字逐字一致。",
                flush=True,
            )
            assert assert_search_response(base_url, clip_id, content) == hits
            page.locator("#queryFilter").wait_for(state="visible")
            query = f'"{PHRASE}"'
            page.locator("#queryFilter").fill(query)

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
            print(
                f"PASS 浏览器中文正文搜索：query={query!r}，3 处摘录的目标/偏移/短语正确，"
                "HTML 按纯文本渲染、无注入元素。",
                flush=True,
            )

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
                expect(page.locator("#matchLocationStatus")).to_have_text("已在剪藏内容中定位匹配原文。")
                expect(mark).to_be_in_viewport(ratio=1)
                page.wait_for_timeout(100)
                assert page.evaluate("window.__clipnestHitXss === true") is False
                assert page.locator("#detailBody img, #detailBody script").count() == 0
                page.screenshot(
                    path=str(evidence_dir / f"detail-hit-{index + 1}.png"),
                    full_page=False,
                )
                print(
                    f"PASS 详情命中 {index + 1}/3：offset={hit['offset']}，单一高亮={mark.inner_text()!r}，"
                    f"前缀逐字一致、完整正文未变、真实高亮在视口内={mark.bounding_box()}，"
                    f"截图=detail-hit-{index + 1}.png。",
                    flush=True,
                )

                page.locator("#returnToSearchResults").click()
                page.locator("#detailDialog").wait_for(state="hidden")
                assert page.locator("#queryFilter").input_value() == query
                assert actions.count() == len(hits)
                assert [
                    int(actions.nth(hit_index).get_attribute("data-match-offset") or "-1")
                    for hit_index in range(actions.count())
                ] == [item["offset"] for item in hits]
                print(
                    f"PASS 从命中 {index + 1} 返回搜索：查询保留、3 处命中及其偏移保持不变。",
                    flush=True,
                )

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
            expect(code_mark).to_be_in_viewport(ratio=1)
            page.screenshot(
                path=str(evidence_dir / "code-detail-hit.png"), full_page=False
            )
            page.locator("#returnToSearchResults").click()
            page.locator("#detailDialog").wait_for(state="hidden")
            assert code_actions.count() == len(hits)
            print(
                "PASS 代码正文定位：3 处摘录、首处精确单一高亮、正文未变、真实高亮在视口内、返回搜索。",
                flush=True,
            )

            page.locator("#queryFilter").fill(UNMATCHED_QUERY)
            empty_state = page.locator("#clipList .empty")
            empty_state.wait_for(state="visible")
            assert "没有符合筛选条件的剪藏" in empty_state.inner_text()
            assert page.locator("#clipList .clip-title").count() == 0
            page.screenshot(path=str(evidence_dir / "no-matches.png"), full_page=True)
            print("PASS 无结果搜索：空态提示正确、无残留剪藏卡片。", flush=True)

            page.wait_for_timeout(100)
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(browser_errors)
            print("PASS 浏览器错误检查：console.error=0、pageerror=0、HTTP 5xx=0。", flush=True)
            return clip_id
        finally:
            browser.close()


def main() -> None:
    if not __debug__:
        raise RuntimeError("烟测必须启用全部 assert，不能使用 python -O 或 PYTHONOPTIMIZE。")
    original_temp_directory = os.environ.get("TMPDIR")
    use_short_temp_directory()
    print(
        f"运行环境：原始 TMPDIR={original_temp_directory!r}，"
        f"Chromium TMPDIR={os.environ['TMPDIR']!r}，assertions_enabled={__debug__}。",
        flush=True,
    )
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
            print(f"真实服务已就绪：{base_url}，隔离数据库={database_path}", flush=True)
            try:
                content = fixture_content()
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
                hits = assert_search_response(base_url, code_clip_id, content)
                clip_id = run_browser_smoke(
                    base_url, code_clip_id, content, hits, evidence_dir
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
                print(
                    f"PASS SQLite 原始正文检查：文章 {clip_id}、代码 {code_clip_id} 的 content 均逐字不变。",
                    flush=True,
                )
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
