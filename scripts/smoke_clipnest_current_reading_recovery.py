#!/usr/bin/env python3
"""通过真实 ClipNest 服务和 Chromium 验证当前阅读位置恢复。"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from smoke_bulk_url_capture import request_json, start_server, stop_server
from smoke_clip_domain_filter import chromium_executable


FIXTURES = (
    ("目标剪藏甲", "https://docs.example.test/first"),
    ("其他来源剪藏", "https://other.example.test/article"),
    ("目标剪藏乙", "https://docs.example.test/second"),
    ("目标剪藏丙", "https://docs.example.test/third"),
)
SOURCE_FILTER = "docs.example.test"


class TeeStream:
    def __init__(self, *streams: Any) -> None:
        self.streams = streams

    def write(self, value: str) -> int:
        for stream in self.streams:
            stream.write(value)
            stream.flush()
        return len(value)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()

    def isatty(self) -> bool:
        return any(stream.isatty() for stream in self.streams if hasattr(stream, "isatty"))


def create_clips(base_url: str) -> dict[int, str]:
    clips: dict[int, str] = {}
    for title, url in FIXTURES:
        created = request_json(
            base_url,
            "/api/clips",
            method="POST",
            payload={"title": title, "url": url, "source_type": "web"},
        )
        clip_id = created.get("id") if isinstance(created, dict) else None
        assert isinstance(clip_id, int), f"创建剪藏失败：{created!r}"
        clips[clip_id] = title
    return clips


def clip_ids_for_source(base_url: str) -> list[int]:
    response = request_json(
        base_url,
        f"/api/clips?{urlencode({'source': SOURCE_FILTER})}",
    )
    assert isinstance(response, list), f"来源筛选响应不是列表：{response!r}"
    clip_ids = [clip.get("id") for clip in response]
    assert len(clip_ids) == 3 and all(isinstance(clip_id, int) for clip_id in clip_ids), response
    return clip_ids


def expected_filtered_ids(titles: dict[int, str]) -> list[int]:
    fixture_ids = iter(titles)
    matching_ids = [
        clip_id
        for clip_id, (_, url) in zip(fixture_ids, FIXTURES)
        if SOURCE_FILTER in url
    ]
    return list(reversed(matching_ids))


def temp_root() -> Path:
    root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def evidence_directory(artifacts_dir: str | None, root: Path) -> Path:
    if artifacts_dir is None:
        parent = root
    else:
        requested_parent = Path(artifacts_dir).expanduser()
        if not requested_parent.is_absolute():
            requested_parent = Path.cwd() / requested_parent
        parent = requested_parent.resolve()
        if not is_within(parent, root):
            raise ValueError(f"--artifacts-dir 必须位于 TMPDIR 内：{root}")
        parent.mkdir(parents=True, exist_ok=True)
        parent = parent.resolve()
        if not is_within(parent, root):
            raise ValueError(f"--artifacts-dir 必须位于 TMPDIR 内：{root}")

    return Path(
        tempfile.mkdtemp(prefix="clipnest-current-reading-recovery-evidence-", dir=parent)
    )


def snapshot_clips(database_path: Path) -> tuple[tuple[Any, ...], ...]:
    with sqlite3.connect(database_path) as connection:
        return tuple(
            tuple(row)
            for row in connection.execute("SELECT * FROM clips ORDER BY id")
        )


def stop_server_and_log(server: Any, log_path: Path) -> str:
    try:
        details = stop_server(server)
    except BaseException:
        details = traceback.format_exc()
        log_path.write_text(details, encoding="utf-8")
        raise
    log_path.write_text(details, encoding="utf-8")
    return details


def wait_for_clip_ids(page: Any, clip_ids: list[int]) -> None:
    page.wait_for_function(
        "ids => {"
        " const actual = [...document.querySelectorAll('#clipList .clip-title')]"
        "   .map(title => Number(title.dataset.id));"
        " return actual.length === ids.length && ids.every((id, index) => id === actual[index]);"
        "}",
        arg=clip_ids,
    )


def run_browser(
    base_url: str,
    clip_ids: list[int],
    titles: dict[int, str],
    evidence_dir: Path,
) -> None:
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    browser_errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="cn-", dir=temp_root()) as browser_temp_dir:
        with sync_playwright() as playwright:
            executable = chromium_executable(playwright.chromium)
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(executable),
                args=["--no-sandbox", "--disable-dev-shm-usage"],
                env={**os.environ, "TMPDIR": browser_temp_dir},
            )
            try:
                print(
                    f"真实浏览器：Chromium {browser.version}，可执行文件={executable}",
                    flush=True,
                )
                page = browser.new_page()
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
                all_ids = list(reversed(titles))
                wait_for_clip_ids(page, all_ids)

                with page.expect_response(
                    lambda response: response.request.method == "GET"
                    and response.url.startswith(f"{base_url}/api/clips?")
                    and f"source={SOURCE_FILTER}" in response.url
                ) as filtered_response:
                    page.locator("#sourceFilter").fill(SOURCE_FILTER)
                    page.locator('#filterForm button[type="submit"]').click()
                assert filtered_response.value.status == 200
                wait_for_clip_ids(page, clip_ids)
                expect(page.locator("#sourceFilter")).to_have_value(SOURCE_FILTER)
                expect(page.locator("#sourceFilterStatus")).to_have_text(
                    f"来源网站：{SOURCE_FILTER}"
                )
                expect(page.locator("#resultCount")).to_have_text("找到 3 条剪藏")
                page.screenshot(path=str(evidence_dir / "filtered-reading.png"), full_page=True)

                first_id, middle_id, last_id = clip_ids
                last_title = page.locator(f'#clipList .clip-title[data-id="{last_id}"]')
                last_title.evaluate("element => element.scrollIntoView({ block: 'center' })")
                page.locator(f'#clipList .clip-title[data-id="{first_id}"]').evaluate(
                    "element => element.click()"
                )
                navigation = page.locator("#detailReadingNavigation")
                expect(navigation).to_be_visible()
                expect(page.locator("#detailTitle")).to_have_text(titles[first_id])
                expect(page.locator("#readingPosition")).to_have_text("当前位置：第 1 条，共 3 条")
                expect(page.locator("#readingPrevious")).to_be_disabled()
                expect(page.locator("#readingNext")).to_be_enabled()
                expect(page.locator("#readingBoundary")).to_have_text(
                    "已经是本次筛选结果中的第一条收藏。"
                )

                page.locator("#readingNext").click()
                expect(page.locator("#detailTitle")).to_have_text(titles[middle_id])
                expect(page.locator("#readingPosition")).to_have_text("当前位置：第 2 条，共 3 条")
                expect(page.locator("#readingPrevious")).to_be_enabled()
                expect(page.locator("#readingNext")).to_be_enabled()
                expect(page.locator("#readingBoundary")).to_be_hidden()

                page.locator("#readingPrevious").click()
                expect(page.locator("#detailTitle")).to_have_text(titles[first_id])
                expect(page.locator("#readingPosition")).to_have_text("当前位置：第 1 条，共 3 条")
                expect(page.locator("#readingPrevious")).to_be_disabled()
                expect(page.locator("#readingBoundary")).to_have_text(
                    "已经是本次筛选结果中的第一条收藏。"
                )

                page.locator("#readingNext").click()
                expect(page.locator("#detailTitle")).to_have_text(titles[middle_id])
                expect(page.locator("#readingPosition")).to_have_text("当前位置：第 2 条，共 3 条")

                page.locator("#readingNext").click()
                expect(page.locator("#detailTitle")).to_have_text(titles[last_id])
                expect(page.locator("#readingPosition")).to_have_text("当前位置：第 3 条，共 3 条")
                expect(page.locator("#readingPrevious")).to_be_enabled()
                expect(page.locator("#readingNext")).to_be_disabled()
                expect(page.locator("#readingBoundary")).to_have_text(
                    "已经是本次筛选结果中的最后一条收藏。"
                )

                expected_return_scroll = last_title.evaluate(
                    "element => {"
                    " const targetScroll = Math.max(0,"
                    "   element.closest('.clip-card').getBoundingClientRect().top + window.scrollY - 24"
                    " );"
                    " const maximumScroll = Math.max("
                    "   0, document.documentElement.scrollHeight - window.innerHeight"
                    " );"
                    " return Math.min(targetScroll, maximumScroll);"
                    "}"
                )
                page.screenshot(path=str(evidence_dir / "filtered-reading-detail.png"), full_page=True)
                page.locator("#closeDialog").click()
                page.locator("#detailDialog").wait_for(state="hidden")
                expect(last_title).to_be_focused()
                actual_return_scroll = page.evaluate("window.scrollY")
                assert abs(float(actual_return_scroll) - float(expected_return_scroll)) < 1.0, (
                    f"关闭详情未恢复记录的滚动定位：实际 {actual_return_scroll!r}，"
                    f"预期 {expected_return_scroll!r}"
                )

                expect(page.locator("#sourceFilter")).to_have_value(SOURCE_FILTER)
                expect(page.locator("#sourceFilterStatus")).to_have_text(
                    f"来源网站：{SOURCE_FILTER}"
                )
                expect(page.locator("#resultCount")).to_have_text("找到 3 条剪藏")
                wait_for_clip_ids(page, clip_ids)
                page.screenshot(
                    path=str(evidence_dir / "filtered-reading-after-close.png"), full_page=True
                )
                print(
                    "PASS 筛选结果连续阅读：首条到末条导航、首尾状态、关闭后焦点/滚动恢复及筛选保留均正确。",
                    flush=True,
                )
                assert not browser_errors, "Browser errors detected:\n" + "\n".join(browser_errors)
            finally:
                browser.close()


def run_smoke(evidence_dir: Path) -> None:
    temp_parent = temp_root()
    temp_parent.mkdir(parents=True, exist_ok=True)
    server = None
    server_log_path = evidence_dir / "server.log"
    server_log_path.write_text("", encoding="utf-8")
    try:
        with tempfile.TemporaryDirectory(
            prefix="clipnest-current-reading-recovery-", dir=temp_parent
        ) as temp_dir:
            database_path = Path(temp_dir) / "clipnest.sqlite3"
            try:
                server, base_url = start_server(database_path)
            except BaseException:
                server_log_path.write_text(traceback.format_exc(), encoding="utf-8")
                raise
            print(f"真实服务已就绪：{base_url}，隔离数据库={database_path}", flush=True)
            try:
                titles = create_clips(base_url)
                clip_ids = clip_ids_for_source(base_url)
                expected_ids = expected_filtered_ids(titles)
                assert clip_ids == expected_ids, (
                    f"来源筛选命中记录或顺序错误：实际 {clip_ids!r}，预期 {expected_ids!r}"
                )
                print(
                    "来源筛选命中 3 条，按 API/列表顺序为："
                    + "、".join(f"{clip_id}:{titles[clip_id]}" for clip_id in clip_ids),
                    flush=True,
                )
                print(
                    "排序检查通过：筛选结果沿用默认新建时间降序，列表顺序与 API 顺序一致。",
                    flush=True,
                )
                before = snapshot_clips(database_path)
                run_browser(base_url, clip_ids, titles, evidence_dir)
                after = snapshot_clips(database_path)
                assert after == before, "详情连续阅读或筛选操作修改了 SQLite 数据"
            finally:
                active_exception = sys.exc_info()[0] is not None
                stopped_server = server
                server = None
                stderr = stop_server_and_log(stopped_server, server_log_path)
                if stopped_server.returncode != 0 and not active_exception:
                    raise AssertionError(
                        f"ClipNest 服务未正常退出（退出码 {stopped_server.returncode}）：\n{stderr}"
                    )
                if stopped_server.returncode != 0 and stderr:
                    print(stderr, file=sys.stderr)
    finally:
        if server is not None:
            stop_server_and_log(server, server_log_path)


def main() -> None:
    if not __debug__:
        raise RuntimeError("烟测必须启用全部 assert，不能使用 python -O 或 PYTHONOPTIMIZE。")
    parser = argparse.ArgumentParser(
        description="验证筛选结果详情连续阅读、首尾状态及关闭详情后的当前阅读位置恢复。"
    )
    parser.add_argument(
        "--artifacts-dir",
        help="证据目录的父目录，必须位于 TMPDIR 内（默认直接使用 TMPDIR）",
    )
    args = parser.parse_args()
    temp_parent = temp_root()
    evidence_dir = evidence_directory(args.artifacts_dir, temp_parent)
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
                "当前阅读位置恢复烟测通过：筛选、详情连续阅读、返回焦点/滚动恢复及数据库只读均已验证。",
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
