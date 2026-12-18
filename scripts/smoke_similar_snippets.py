#!/usr/bin/env python3
"""Exercise similar-snippet matching through a real ClipNest server and UI."""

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
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
TARGET_TITLE = "Similar snippets smoke target"
TARGET_TAG = "similar-smoke-target"
EXACT_TITLE = "Similar snippets smoke exact copy"
EXACT_TAG = "similar-smoke-exact"
NEAR_TITLE = "Similar snippets smoke near copy"
UNRELATED_TITLE = "Similar snippets smoke unrelated"
NO_MATCH_TITLE = "Similar snippets smoke no match"
BASE_CONTENT = (
    "Deployment checklist:\n"
    "- Verify the database backup completed.\n"
    "- Run migrations in staging first.\n"
    "- Confirm health checks before rollout."
)
NEAR_CONTENT = BASE_CONTENT + "\n- Record the release identifier for the audit log."
UNRELATED_CONTENT = (
    "Incident response runbook:\n"
    "- Page the service owner when an alert fires.\n"
    "- Record the timeline and affected components.\n"
    "- Verify recovery before closing the incident."
)
NO_MATCH_CONTENT = (
    "Quarterly reading list:\n"
    "- Review the accessibility audit findings.\n"
    "- Schedule interviews with the research participants.\n"
    "- Archive the completed consent forms."
)
SERVER_START_TIMEOUT_SECONDS = 30
SIMILAR_BUTTON_SELECTOR = "#findSimilarClipsButton"
SIMILAR_SECTION_SELECTOR = "#similarClipsSection"
SIMILAR_NOTICE_SELECTOR = "#similarClipsNotice"
SIMILAR_LIST_SELECTOR = "#similarClipsList"
SIMILAR_EMPTY_SELECTOR = "#similarClipsEmpty"


def reserve_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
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


def create_snippet(
    base_url: str,
    *,
    title: str,
    content: str,
    tags: list[str] | None = None,
) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "content": content,
            "source_type": "text",
            "tags": tags or [],
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    assert created.get("source_type") == "text", created
    assert created.get("content") == content, created
    assert created.get("tags") == (tags or []), created
    snippet_id = created["id"]
    saved = request_json(base_url, f"/api/clips/{snippet_id}")
    assert isinstance(saved, dict), saved
    assert saved.get("title") == title, saved
    assert saved.get("content") == content, saved
    assert saved.get("source_type") == "text", saved
    assert saved.get("tags") == (tags or []), saved
    return snippet_id


def similarity_matches(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, list):
        matches = response
    elif isinstance(response, dict):
        matches = response.get("matches")
        if matches is None:
            matches = response.get("clips")
    else:
        matches = None
    assert isinstance(matches, list), response
    assert all(isinstance(item, dict) for item in matches), matches
    return matches


def verify_api(base_url: str, target_id: int, no_match_id: int) -> None:
    response = request_json(base_url, f"/api/clips/{target_id}/similar")
    matches = similarity_matches(response)
    match_ids = [int(item["id"]) for item in matches]
    match_titles = [str(item.get("title")) for item in matches]
    assert target_id not in match_ids, matches
    assert EXACT_TITLE in match_titles, matches
    assert NEAR_TITLE in match_titles, matches
    assert UNRELATED_TITLE not in match_titles, matches

    exact = next(item for item in matches if item.get("title") == EXACT_TITLE)
    near = next(item for item in matches if item.get("title") == NEAR_TITLE)
    assert exact.get("match_type") == "exact", exact
    assert float(exact.get("similarity")) == 1.0, exact
    assert near.get("match_type") == "similar", near
    assert 0.72 <= float(near.get("similarity")) < 1.0, near
    assert int(near.get("matched_length", 0)) > 0, near

    no_match_response = request_json(base_url, f"/api/clips/{no_match_id}/similar")
    assert similarity_matches(no_match_response) == [], no_match_response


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


def open_similarity_panel(page: Any, base_url: str, clip_id: int) -> Any:
    page.goto(f"{base_url}/?clip={clip_id}", wait_until="domcontentloaded")
    page.locator("#detailDialog").wait_for(state="visible")
    button = page.locator(SIMILAR_BUTTON_SELECTOR)
    button.wait_for(state="visible")
    assert button.is_enabled()
    button.click()
    section = page.locator(SIMILAR_SECTION_SELECTOR)
    section.wait_for(state="visible")
    return section


def run_browser_smoke(base_url: str, target_id: int, no_match_id: int) -> None:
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

            open_similarity_panel(page, base_url, target_id)
            source_tags = page.locator("#detailTagsInput")
            source_tags.wait_for(state="visible")
            assert TARGET_TAG in source_tags.input_value(), source_tags.input_value()
            results = page.locator(SIMILAR_LIST_SELECTOR)
            results.wait_for(state="visible")
            result_text = results.inner_text()
            assert EXACT_TITLE in result_text, result_text
            assert EXACT_TAG in result_text, result_text
            assert NEAR_TITLE in result_text, result_text
            assert UNRELATED_TITLE not in result_text, result_text
            assert TARGET_TITLE not in result_text, result_text
            notice = page.locator(SIMILAR_NOTICE_SELECTOR).inner_text()
            assert "人工核查" in notice and "不会自动合并或删除" in notice, notice
            assert "正文相同" in result_text, result_text
            assert "高度相似" in result_text, result_text

            exact_result = results.locator(
                'button[data-action="open-similar-clip"]'
            ).filter(has_text=EXACT_TITLE)
            exact_result.click()
            page.wait_for_function(
                "title => document.querySelector('#detailTitle')?.textContent === title",
                arg=EXACT_TITLE,
            )
            detail_tags = page.locator("#detailTagsInput")
            detail_tags.wait_for(state="visible")
            assert EXACT_TAG in detail_tags.input_value(), detail_tags.input_value()

            empty_section = open_similarity_panel(page, base_url, no_match_id)
            empty_state = page.locator(SIMILAR_EMPTY_SELECTOR)
            empty_state.wait_for(state="visible")
            empty_text = empty_state.inner_text()
            assert empty_text.strip(), empty_text
            assert any(
                phrase in empty_text for phrase in ("没有找到相似", "暂无相似", "没有相似")
            ), empty_text
            assert not page.locator(SIMILAR_LIST_SELECTOR).inner_text().strip(), (
                empty_section.inner_text()
            )
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-similar-snippets-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            target_id = create_snippet(
                base_url,
                title=TARGET_TITLE,
                content=BASE_CONTENT,
                tags=[TARGET_TAG],
            )
            create_snippet(
                base_url,
                title=EXACT_TITLE,
                content=BASE_CONTENT,
                tags=[EXACT_TAG],
            )
            create_snippet(base_url, title=NEAR_TITLE, content=NEAR_CONTENT)
            create_snippet(base_url, title=UNRELATED_TITLE, content=UNRELATED_CONTENT)
            no_match_id = create_snippet(
                base_url, title=NO_MATCH_TITLE, content=NO_MATCH_CONTENT
            )
            verify_api(base_url, target_id, no_match_id)
            run_browser_smoke(base_url, target_id, no_match_id)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)
    print(
        "相似片段烟测通过：真实服务、API 精确/近似匹配、排除当前剪藏、网页结果和无匹配状态。"
    )


if __name__ == "__main__":
    main()
