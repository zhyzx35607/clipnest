#!/usr/bin/env python3
"""Exercise exact code-snippet tag search through the API and browser UI."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
TARGET_TAG = "snippet-tag-smoke"
NEAR_MATCH_TAG = f"{TARGET_TAG}-extra"
MISSING_TAG = "snippet-tag-smoke-missing"
TARGET_TITLE = "Snippet tag search smoke target"
NEAR_MATCH_TITLE = "Snippet tag search near match"
UNMATCHED_QUERY = "snippet-tag-search-no-such-result"
SERVER_START_TIMEOUT_SECONDS = 30


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[str]) -> str:
    if server.poll() is None:
        server.send_signal(signal.SIGINT)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
    details = (
        server.stderr.read()
        if server.stderr is not None and not server.stderr.closed
        else ""
    )
    if server.stderr is not None and not server.stderr.closed:
        server.stderr.close()
    return details


def start_server(database_path: Path) -> tuple[subprocess.Popen[str], str]:
    port = reserve_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "clipnest.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                details = stop_server(server)
                raise RuntimeError(f"ClipNest server failed to start:\n{details}")
            try:
                with urlopen(f"{base_url}/api/clips", timeout=2) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        details = stop_server(server)
        raise RuntimeError(
            f"ClipNest server did not become ready within "
            f"{SERVER_START_TIMEOUT_SECONDS} seconds:\n{details}"
        )
    except BaseException:
        stop_server(server)
        raise


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=15) as response:
            content = response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} returned HTTP {error.code}: {details}"
        ) from error
    return json.loads(content) if content else None


def create_code_clip(base_url: str, *, title: str, tag: str, content: str) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "content": content,
            "language": "python",
            "source_type": "code",
            "tags": [tag],
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("source_type") == "code", created
    assert created.get("tags") == [tag], created
    return created["id"]


def assert_tag_results(base_url: str, tag: str, expected_ids: list[int]) -> None:
    query = urlencode({"tag": tag})
    clips = request_json(base_url, f"/api/clips?{query}")
    assert isinstance(clips, list), clips
    actual_ids = [clip.get("id") for clip in clips]
    assert actual_ids == expected_ids, (
        f"tag={tag!r} returned clip IDs {actual_ids!r}; expected {expected_ids!r}"
    )


def run_cli_search(database_path: Path, tag: str) -> str:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    result = subprocess.run(
        [sys.executable, "-m", "clipnest", "search-tag", tag],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, (
        f"CLI search for tag={tag!r} exited {result.returncode}: {result.stderr}"
    )
    return result.stdout


def assert_cli_results(database_path: Path, target_clip_id: int) -> None:
    output = run_cli_search(database_path, TARGET_TAG)
    assert TARGET_TITLE in output, output
    assert f"ID：{target_clip_id}" in output, output
    assert f"打开入口：http://127.0.0.1:8000/?clip={target_clip_id}" in output, output
    assert NEAR_MATCH_TITLE not in output, output

    no_results = run_cli_search(database_path, MISSING_TAG)
    assert f"未找到带有标签「{MISSING_TAG}」的剪藏" in no_results, no_results
    assert TARGET_TITLE not in no_results, no_results


def chromium_executable(chromium: Any) -> Path:
    configured = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    executable_path = Path(configured) if configured else Path(chromium.executable_path)
    browser_root = Path(
        os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"
        )
    )
    if executable_path.is_file():
        return executable_path

    candidates = [
        *browser_root.glob("chromium-*/chrome-linux/chrome"),
        *browser_root.glob("chromium-*/chrome-linux64/chrome"),
    ]
    candidates.sort(
        key=lambda candidate: int(
            candidate.parent.parent.name.removeprefix("chromium-")
        ),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    raise RuntimeError(
        "No cached Chromium executable found; checked "
        f"{executable_path} and {browser_root}. Set "
        "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH or PLAYWRIGHT_BROWSERS_PATH."
    )


def use_short_temp_directory() -> None:
    os.environ["TMPDIR"] = "/tmp"
    tempfile.tempdir = "/tmp"


def run_browser_smoke(base_url: str) -> int:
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
                lambda message: (
                    browser_errors.append(f"console.error: {message.text}")
                    if message.type == "error"
                    else None
                ),
            )
            page.on(
                "pageerror",
                lambda error: browser_errors.append(f"pageerror: {error}"),
            )
            page.on(
                "response",
                lambda response: (
                    browser_errors.append(f"HTTP {response.status}: {response.url}")
                    if response.status >= 500
                    else None
                ),
            )
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")

            page.locator("#clipTitle").fill(TARGET_TITLE)
            page.locator("#clipContent").fill(
                "def tag_search_smoke_target():\n    return 'target'\n"
            )
            page.locator("#clipTags").fill(TARGET_TAG)
            page.locator("#clipLanguage").fill("python")
            page.locator("#saveAsCode").check()
            page.locator("#clipForm button[type='submit']").click()
            page.locator("#successNotice").get_by_text("剪藏已保存。", exact=False).wait_for()
            target_button = page.locator("#clipList .clip-title").filter(
                has_text=TARGET_TITLE
            )
            target_button.wait_for(state="visible")
            target_clip_id = int(target_button.get_attribute("data-id") or "0")
            assert target_clip_id > 0

            page.locator("#tagFilter").fill(TARGET_TAG)
            page.wait_for_function(
                "expectedId => {"
                " const buttons = [...document.querySelectorAll('#clipList .clip-title')];"
                " return buttons.length === 1 && buttons[0].dataset.id === String(expectedId);"
                "}",
                arg=target_clip_id,
            )
            title_button = page.locator(
                f'#clipList .clip-title[data-id="{target_clip_id}"]'
            )
            assert title_button.inner_text().strip() == TARGET_TITLE
            title_button.click()

            page.locator("#detailDialog").wait_for(state="visible")
            tags_input = page.locator("#detailTagsInput")
            tags_input.wait_for(state="visible")
            assert tags_input.input_value() == TARGET_TAG, tags_input.input_value()
            tags_input.fill(f"{TARGET_TAG}, snippet-tag-edited")
            page.locator('#detailBody button[data-action="save-tags"]').click()
            page.get_by_text("标签已保存。", exact=True).wait_for()
            saved_tags = {
                tag.strip() for tag in tags_input.input_value().split(",")
            }
            assert saved_tags == {TARGET_TAG, "snippet-tag-edited"}, saved_tags

            page.locator("#closeDialog").click()
            page.locator("#tagFilter").fill("")
            page.locator("#queryFilter").fill(UNMATCHED_QUERY)
            empty_state = page.locator("#clipList .empty")
            empty_state.wait_for(state="visible")
            assert "没有符合筛选条件的剪藏" in empty_state.inner_text()
            assert page.locator("#clipList .clip-title").count() == 0

            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            return target_clip_id
        finally:
            browser.close()


def main() -> None:
    use_short_temp_directory()
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-tag-search-"
    ) as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            near_match_clip_id = create_code_clip(
                base_url,
                title=NEAR_MATCH_TITLE,
                tag=NEAR_MATCH_TAG,
                content="def tag_search_smoke_near_match():\n    return 'near'\n",
            )
            target_clip_id = run_browser_smoke(base_url)
            saved_target = request_json(base_url, f"/api/clips/{target_clip_id}")
            assert isinstance(saved_target, dict), saved_target
            assert saved_target.get("source_type") == "code", saved_target
            assert set(saved_target.get("tags", [])) == {
                TARGET_TAG,
                "snippet-tag-edited",
            }, saved_target
            assert_tag_results(base_url, TARGET_TAG, [target_clip_id])
            assert_tag_results(base_url, "snippet-tag-edited", [target_clip_id])
            assert_tag_results(base_url, NEAR_MATCH_TAG, [near_match_clip_id])
            assert_tag_results(base_url, MISSING_TAG, [])
            assert_cli_results(database_path, target_clip_id)
            print(
                "代码片段标签搜索烟测通过：网页保存与编辑、精确 API/CLI/界面筛选、详情标签和无结果搜索。"
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)


if __name__ == "__main__":
    main()
