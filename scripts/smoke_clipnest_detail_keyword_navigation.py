#!/usr/bin/env python3
"""通过真实 ClipNest 服务和 Chromium 验证详情关键词导航。"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

from smoke_bulk_url_capture import start_server, stop_server
from smoke_clip_domain_filter import chromium_executable
from smoke_clipnest_filtered_reading import TeeStream, evidence_directory, temp_root


ARTICLE_TITLE = "详情关键词导航烟测长文"
CODE_TITLE = "详情关键词导航烟测代码片段"
KEYWORD = "跨段导航标记"
PUNCTUATED_PHRASE = "“标点短语”——甲、乙；丙。"
UNMATCHED_KEYWORD = "detail-keyword-navigation-no-such-result"
FILTER_TAG = "detail-keyword-navigation-smoke"
ARTICLE_URL = "https://example.test/detail-keyword-navigation"
CODE_CONTENT = "def detail_keyword_navigation_smoke():\n    return 'favorite filter'\n"


def use_short_temp_directory() -> None:
    """Keep Chromium's profile/socket paths short in deep CI workspaces."""
    os.environ["TMPDIR"] = "/tmp"
    tempfile.tempdir = "/tmp"


def article_content() -> str:
    return (
        "🧭 详情关键词导航烟测开始。\n"
        + "前置段落甲：阅读与收藏状态保持不变。" * 18
        + "\n第一处关键词："
        + KEYWORD
        + "，继续阅读。\n第一处标点短语："
        + PUNCTUATED_PHRASE
        + "\n"
        + "中间段落乙：用于验证导航跨越较长正文。" * 24
        + "\n第二处关键词："
        + KEYWORD
        + "，正文仍是纯文本。\n第二处标点短语："
        + PUNCTUATED_PHRASE
        + "\n"
        + "尾部段落丙：刷新后再次检查精确内容。" * 28
        + "\n第三处关键词："
        + KEYWORD
        + "。详情关键词导航烟测结束。"
    )


def keyword_offsets(content: str, phrase: str) -> list[int]:
    offsets: list[int] = []
    search_from = 0
    while True:
        offset = content.find(phrase, search_from)
        if offset < 0:
            return offsets
        offsets.append(offset)
        search_from = offset + len(phrase)


def wait_for_clip(page: Any, clip_id: int) -> Any:
    title = page.locator(f'#clipList .clip-title[data-id="{clip_id}"]')
    title.wait_for(state="visible")
    return title


def save_clip(
    page: Any,
    *,
    title: str,
    content: str,
    as_code: bool,
    tags: str = "",
    url: str = "",
) -> dict[str, Any]:
    page.locator("#clipUrl").fill(url)
    page.locator("#clipTitle").fill(title)
    page.locator("#clipContent").fill(content)
    page.locator("#clipTags").fill(tags)
    code_checkbox = page.locator("#saveAsCode")
    if as_code:
        code_checkbox.check()
    else:
        code_checkbox.uncheck()
    with page.expect_response(
        lambda response: response.url.endswith("/api/clips")
        and response.request.method == "POST"
    ) as response_info:
        page.locator('#clipForm button[type="submit"]').click()
    response = response_info.value
    assert response.status == 201, response.text()
    created = response.json()
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("title") == title, created
    assert created.get("content") == content, created
    expected_source_type = "code" if as_code else ("web" if url else "text")
    assert created.get("source_type") == expected_source_type, created
    if url:
        assert created.get("url") == url, created
    wait_for_clip(page, created["id"])
    return created


def assert_detail_link(page: Any, url: str) -> None:
    link = page.locator("#detailBody a.detail-url")
    assert link.inner_text() == url, f"详情原文链接文字错误：{link.inner_text()!r}"
    assert link.get_attribute("href") == url, f"详情原文链接地址错误：{link.get_attribute('href')!r}"


def assert_clip_ids(page: Any, expected_ids: list[int]) -> None:
    page.wait_for_function(
        "expected => {"
        " const actual = [...document.querySelectorAll('#clipList .clip-title')]"
        "   .map(title => Number(title.dataset.id));"
        " return actual.length === expected.length && expected.every((id, index) => id === actual[index]);"
        "}",
        arg=expected_ids,
    )


def assert_keyword_position(
    page: Any,
    *,
    current: int,
    total: int,
    content: str,
    keyword: str = KEYWORD,
    body_selector: str = "#detailBody [data-detail-content]",
) -> None:
    status = page.locator("#detailKeywordPosition")
    status.wait_for(state="visible")
    status_text = status.inner_text()
    assert re.search(rf"(?<!\d){current}\s*/\s*{total}(?!\d)", status_text), (
        f"关键词状态没有报告第 {current}/{total} 处命中：{status_text!r}"
    )
    body = page.locator(body_selector)
    assert body.text_content() == content, "关键词导航修改了详情正文文本"
    hits = body.locator(".detail-keyword-hit")
    assert hits.count() == total, f"期望 {total} 处关键词高亮，实际 {hits.count()} 处"
    assert hits.nth(current - 1).inner_text() == keyword
    assert "is-current" in (hits.nth(current - 1).get_attribute("class") or "")
    current_hit = hits.nth(current - 1)
    hit_box = current_hit.bounding_box()
    viewport_box = page.locator("#detailDialog .dialog-content").bounding_box()
    assert hit_box is not None and viewport_box is not None
    assert (
        hit_box["y"] >= viewport_box["y"]
        and hit_box["y"] + hit_box["height"] <= viewport_box["y"] + viewport_box["height"]
    ), f"当前关键词命中不在详情滚动视口内：hit={hit_box!r}, viewport={viewport_box!r}"


def set_favorite(page: Any, clip_id: int) -> None:
    favorite = page.locator(
        '#clipList button[data-action="toggle-favorite"]'
        f'[data-id="{clip_id}"]'
    )
    favorite.wait_for(state="visible")
    assert favorite.get_attribute("aria-pressed") == "false"
    with page.expect_response(
        lambda response: response.url.endswith(f"/api/clips/{clip_id}/favorite")
        and response.request.method == "PATCH"
    ) as response_info:
        favorite.click()
    response = response_info.value
    assert response.status == 200, response.text()
    assert response.json().get("favorited") is True


def assert_clip_contents(database_path: Path, expected: dict[int, str]) -> None:
    placeholders = ",".join("?" for _ in expected)
    with sqlite3.connect(database_path) as connection:
        rows = connection.execute(
            f"SELECT id, content FROM clips WHERE id IN ({placeholders}) ORDER BY id",
            tuple(expected),
        ).fetchall()
    actual = {int(clip_id): content for clip_id, content in rows}
    assert actual == expected, f"SQLite 剪藏正文被修改：{actual!r} != {expected!r}"


def run_browser_smoke(
    base_url: str,
    content: str,
    evidence_dir: Path,
    browser_temp_dir: str,
) -> tuple[int, int]:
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
            env={**os.environ, "TMPDIR": browser_temp_dir},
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
            article = save_clip(
                page,
                title=ARTICLE_TITLE,
                content=content,
                as_code=False,
                tags=FILTER_TAG,
                url=ARTICLE_URL,
            )
            code = save_clip(
                page,
                title=CODE_TITLE,
                content=CODE_CONTENT,
                as_code=True,
                tags=FILTER_TAG,
            )
            article_id = article["id"]
            code_id = code["id"]
            print(
                f"PASS 浏览器表单保存：长文 {article_id} ({len(content)} 字)、"
                f"代码片段 {code_id}，正文均逐字一致。",
                flush=True,
            )

            article_title = wait_for_clip(page, article_id)
            article_title.click()
            page.locator("#detailDialog").wait_for(state="visible")
            body = page.locator("#detailBody [data-detail-content]")
            body.wait_for(state="visible")
            expect(body).to_have_text(content)

            keyword_input = page.locator("#detailKeywordInput")
            previous = page.locator("#detailKeywordPrevious")
            next_button = page.locator("#detailKeywordNext")
            keyword_input.fill(KEYWORD)
            offsets = keyword_offsets(content, KEYWORD)
            assert len(offsets) == 3, offsets
            assert_keyword_position(page, current=1, total=len(offsets), content=content)
            assert_detail_link(page, ARTICLE_URL)
            page.screenshot(
                path=str(evidence_dir / "detail-keyword-first-hit.png"), full_page=False
            )

            for current in range(2, len(offsets) + 1):
                next_button.click()
                assert_keyword_position(
                    page, current=current, total=len(offsets), content=content
                )
                assert_detail_link(page, ARTICLE_URL)
            for current in range(len(offsets) - 1, 0, -1):
                previous.click()
                assert_keyword_position(
                    page, current=current, total=len(offsets), content=content
                )
                assert_detail_link(page, ARTICLE_URL)

            keyword_input.fill(PUNCTUATED_PHRASE)
            phrase_offsets = keyword_offsets(content, PUNCTUATED_PHRASE)
            assert len(phrase_offsets) == 2, phrase_offsets
            assert_keyword_position(
                page,
                current=1,
                total=len(phrase_offsets),
                content=content,
                keyword=PUNCTUATED_PHRASE,
            )
            assert_detail_link(page, ARTICLE_URL)
            next_button.click()
            assert_keyword_position(
                page,
                current=2,
                total=len(phrase_offsets),
                content=content,
                keyword=PUNCTUATED_PHRASE,
            )
            assert_detail_link(page, ARTICLE_URL)
            previous.click()
            assert_keyword_position(
                page,
                current=1,
                total=len(phrase_offsets),
                content=content,
                keyword=PUNCTUATED_PHRASE,
            )
            assert_detail_link(page, ARTICLE_URL)
            print(
                f"PASS 详情关键词前后导航：{KEYWORD!r} 与含中文标点短语 "
                f"{PUNCTUATED_PHRASE!r} 按正文顺序往返，高亮期间链接和正文保持不变。",
                flush=True,
            )

            keyword_input.fill(UNMATCHED_KEYWORD)
            status = page.locator("#detailKeywordPosition")
            status.wait_for(state="visible")
            no_match_text = status.inner_text()
            assert re.search(r"0|无|没有|未找到", no_match_text), (
                f"无匹配关键词状态不明确：{no_match_text!r}"
            )
            assert body.locator(".detail-keyword-hit").count() == 0
            assert body.text_content() == content
            page.screenshot(path=str(evidence_dir / "detail-keyword-no-match.png"))

            keyword_input.fill("")
            assert body.locator(".detail-keyword-hit").count() == 0
            assert body.text_content() == content
            page.screenshot(path=str(evidence_dir / "detail-keyword-cleared.png"))
            print(
                "PASS 无匹配与清空：无结果时无高亮，清空关键词后恢复纯正文且正文未变。",
                flush=True,
            )
            page.locator("#closeDialog").click()
            page.locator("#detailDialog").wait_for(state="hidden")

            set_favorite(page, code_id)
            page.locator("#tagFilter").fill(FILTER_TAG)
            page.locator('#filterForm button[type="submit"]').click()
            page.wait_for_function(
                "clipId => {"
                " const ids = [...document.querySelectorAll('#clipList .clip-title')]"
                "   .map(title => Number(title.dataset.id));"
                " return ids.length === 2 && ids.includes(clipId);"
                "}",
                arg=article_id,
            )
            page.wait_for_function(
                "clipId => [...document.querySelectorAll('#clipList .clip-title')]"
                "  .some(title => Number(title.dataset.id) === clipId);",
                arg=code_id,
            )
            expect(page.locator("#tagFilter")).to_have_value(FILTER_TAG)
            expect(page.locator("#resultCount")).to_have_text("找到 2 条剪藏")

            article_title = wait_for_clip(page, article_id)
            article_title.click()
            page.locator("#detailDialog").wait_for(state="visible")
            expect(page.locator("#readingPosition")).to_contain_text("共 2 条")
            page.locator("#detailKeywordInput").fill(KEYWORD)
            assert_keyword_position(page, current=1, total=3, content=content)

            filtered_ids = page.locator("#clipList .clip-title").evaluate_all(
                "titles => titles.map(title => Number(title.dataset.id))"
            )
            article_index = filtered_ids.index(article_id)
            code_index = filtered_ids.index(code_id)
            if code_index < article_index:
                page.locator("#readingPrevious").click()
            else:
                page.locator("#readingNext").click()
            expect(page.locator("#detailTitle")).to_have_text(CODE_TITLE)
            code_body = page.locator("#codePreview code")
            expect(code_body).to_have_text(CODE_CONTENT)
            expect(page.locator("#detailKeywordInput")).to_have_value(KEYWORD)
            assert re.search(r"0|无|没有|未找到", page.locator("#detailKeywordPosition").inner_text())
            assert code_body.locator(".detail-keyword-hit").count() == 0
            assert code_body.text_content() == CODE_CONTENT

            page.locator("#detailKeywordInput").fill("favorite")
            assert_keyword_position(
                page,
                current=1,
                total=1,
                content=CODE_CONTENT,
                keyword="favorite",
                body_selector="#codePreview code",
            )
            assert page.locator("#detailBody .detail-keyword-hit").count() == 0
            page.screenshot(path=str(evidence_dir / "detail-keyword-code-body.png"))

            if code_index < article_index:
                page.locator("#readingNext").click()
            else:
                page.locator("#readingPrevious").click()
            expect(page.locator("#detailTitle")).to_have_text(ARTICLE_TITLE)
            expect(page.locator("#detailKeywordInput")).to_have_value("favorite")
            assert re.search(r"0|无|没有|未找到", page.locator("#detailKeywordPosition").inner_text())
            assert body.locator(".detail-keyword-hit").count() == 0
            page.locator("#detailKeywordInput").fill(KEYWORD)
            assert_keyword_position(page, current=1, total=3, content=content)
            page.locator("#closeDialog").click()
            page.locator("#detailDialog").wait_for(state="hidden")

            page.locator("#tagFilter").fill("")
            page.locator("#favoritedOnlyFilter").check()
            page.locator('#filterForm button[type="submit"]').click()
            page.wait_for_function(
                "clipId => {"
                " const ids = [...document.querySelectorAll('#clipList .clip-title')]"
                "   .map(title => Number(title.dataset.id));"
                " return ids.length === 1 && ids[0] === clipId;"
                "}",
                arg=code_id,
            )

            code_title = wait_for_clip(page, code_id)
            code_title.click()
            page.locator("#detailDialog").wait_for(state="visible")
            code_body.wait_for(state="visible")
            expect(code_body).to_have_text(CODE_CONTENT)
            expect(page.locator("#detailKeywordInput")).to_have_value("")
            assert code_body.locator(".detail-keyword-hit").count() == 0
            page.screenshot(path=str(evidence_dir / "favorite-code-detail.png"))
            page.locator("#closeDialog").click()
            page.locator("#detailDialog").wait_for(state="hidden")
            expect(page.locator("#favoritedOnlyFilter")).to_be_checked()
            wait_for_clip(page, code_id)
            assert page.locator(f'#clipList .clip-title[data-id="{article_id}"]').count() == 0
            page.screenshot(path=str(evidence_dir / "favorite-filter-after-detail.png"))
            print(
                "PASS 代码收藏筛选：收藏开关生效，筛选后只显示该代码片段，打开/关闭详情后筛选保留。",
                flush=True,
            )

            page.locator("#favoritedOnlyFilter").uncheck()
            page.locator('#filterForm button[type="submit"]').click()
            wait_for_clip(page, article_id)
            page.reload(wait_until="domcontentloaded")
            wait_for_clip(page, article_id)
            page.locator(f'#clipList .clip-title[data-id="{article_id}"]').click()
            page.locator("#detailDialog").wait_for(state="visible")
            refreshed_body = page.locator("#detailBody [data-detail-content]")
            refreshed_body.wait_for(state="visible")
            expect(refreshed_body).to_have_text(content)
            assert refreshed_body.text_content() == content
            page.screenshot(path=str(evidence_dir / "article-after-refresh.png"))
            print(
                f"PASS 刷新后正文：文章 {article_id} 的 {len(content)} 字逐字恢复，未被导航改写。",
                flush=True,
            )
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(browser_errors)
            print("PASS 浏览器错误检查：console.error=0、pageerror=0、HTTP 5xx=0。", flush=True)
            return article_id, code_id
        finally:
            browser.close()


def run_smoke(evidence_dir: Path) -> None:
    temp_parent = temp_root()
    server = None
    server_log_path = evidence_dir / "server.log"
    content = article_content()
    try:
        with tempfile.TemporaryDirectory(
            prefix="clipnest-detail-keyword-navigation-", dir=temp_parent
        ) as temp_dir:
            database_path = Path(temp_dir) / "clipnest.sqlite3"
            server, base_url = start_server(database_path)
            print(f"真实服务已就绪：{base_url}，隔离数据库={database_path}", flush=True)
            try:
                article_id, code_id = run_browser_smoke(
                    base_url, content, evidence_dir, str(temp_parent)
                )
                assert_clip_contents(
                    database_path,
                    {article_id: content, code_id: CODE_CONTENT},
                )
                print(
                    f"PASS SQLite 正文检查：文章 {article_id} 与代码 {code_id} 的正文逐字不变。",
                    flush=True,
                )
            finally:
                active_exception = sys.exc_info()[0] is not None
                stopped_server = server
                details = stop_server(stopped_server)
                server_log_path.write_text(details, encoding="utf-8")
                server = None
                if stopped_server.returncode != 0 and not active_exception:
                    raise AssertionError(
                        f"ClipNest 服务未正常退出（退出码 {stopped_server.returncode}）：\n{details}"
                    )
                if stopped_server.returncode != 0 and details:
                    print(details, file=sys.stderr)
            server = None
    finally:
        if server is not None:
            details = stop_server(server)
            server_log_path.write_text(details, encoding="utf-8")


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
    parser = argparse.ArgumentParser(description="验证剪藏详情中的关键词前后导航和收藏筛选。")
    parser.add_argument(
        "--artifacts-dir",
        help="证据目录的父目录，必须位于 TMPDIR 内（默认直接使用 TMPDIR）",
    )
    args = parser.parse_args()
    evidence_dir = evidence_directory(args.artifacts_dir, temp_root())
    run_log_path = evidence_dir / "run.log"
    original_stdout = sys.stdout
    original_stderr = sys.stderr
    with run_log_path.open("w", encoding="utf-8") as run_log:
        sys.stdout = TeeStream(original_stdout, run_log)
        sys.stderr = TeeStream(original_stderr, run_log)
        try:
            print(f"烟测证据目录：{evidence_dir}", flush=True)
            run_smoke(evidence_dir)
            print(
                "详情关键词导航烟测通过：多处中文命中前后导航、无结果/清空、收藏筛选回退、"
                "刷新正文和 SQLite 正文不变均已验证。",
                flush=True,
            )
        except BaseException:
            traceback.print_exc()
            raise
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            sys.stdout = original_stdout
            sys.stderr = original_stderr
    print(f"烟测证据已保存：{evidence_dir}")


if __name__ == "__main__":
    main()
