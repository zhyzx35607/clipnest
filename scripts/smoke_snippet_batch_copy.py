#!/usr/bin/env python3
"""Exercise selected-snippet merge preview and clipboard copy in ClipNest."""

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
SERVER_START_TIMEOUT_SECONDS = 30
FIRST_TITLE = "Batch copy smoke first snippet"
FIRST_CONTENT = "def batch_copy_first():\n    return 'BATCH_COPY_FIRST'\n"
FIRST_LANGUAGE = "python"
SECOND_TITLE = "Batch copy smoke second snippet"
SECOND_CONTENT = "SELECT 'BATCH_COPY_SECOND' AS marker;\n"
SECOND_LANGUAGE = "sql"
UNSELECTED_TITLE = "Batch copy smoke unselected snippet"
UNSELECTED_CONTENT = "UNSELECTED_BATCH_COPY_MUST_NOT_APPEAR\n"
UNSELECTED_LANGUAGE = "javascript"
MERGE_SEPARATOR = "\n\n"


def use_short_temp_directory() -> None:
    """Keep Chromium's profile/socket paths short in deep CI workspaces."""
    temp_directory = os.environ.get("TMPDIR") or tempfile.gettempdir()
    os.environ["TMPDIR"] = temp_directory
    tempfile.tempdir = temp_directory


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    expected_status: int = 200,
) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    http_request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(http_request, timeout=15) as response:
            status = response.status
            content = response.read()
    except HTTPError as error:
        status = error.code
        content = error.read()
    if status != expected_status:
        raise AssertionError(
            f"{method} {path} returned HTTP {status}, expected {expected_status}: "
            f"{content.decode('utf-8', errors='replace')}"
        )
    return json.loads(content) if content else None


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
    if server.stderr is None or server.stderr.closed:
        return ""
    details = server.stderr.read()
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
                clips = request_json(base_url, "/api/clips")
                if isinstance(clips, list):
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


def create_clip(
    base_url: str,
    *,
    title: str,
    content: str,
    language: str,
) -> dict[str, Any]:
    clip = request_json(
        base_url,
        "/api/clips",
        method="POST",
        expected_status=201,
        payload={
            "title": title,
            "source_type": "code",
            "content": content,
            "language": language,
            "tags": ["batch-copy-smoke"],
        },
    )
    assert isinstance(clip, dict) and isinstance(clip.get("id"), int), clip
    assert clip.get("title") == title, clip
    assert clip.get("content") == content, clip
    assert clip.get("language") == language, clip
    assert clip.get("favorited") is False, clip
    return clip


def set_favorite(base_url: str, clip_id: int, favorited: bool) -> None:
    result = request_json(
        base_url,
        f"/api/clips/{clip_id}/favorite",
        method="PATCH",
        payload={"favorited": favorited},
    )
    assert result.get("favorited") is favorited, result


def assert_original_clips_unchanged(
    base_url: str, expected_clips: list[dict[str, Any]]
) -> None:
    listed = request_json(base_url, "/api/clips")
    assert isinstance(listed, list), listed
    assert len(listed) == len(expected_clips), listed
    for expected in expected_clips:
        clip_id = expected["id"]
        detail = request_json(base_url, f"/api/clips/{clip_id}")
        for field in (
            "id",
            "title",
            "source_type",
            "content",
            "language",
            "tags",
            "favorited",
        ):
            assert detail.get(field) == expected.get(field), (field, detail, expected)
        listed_clip = next((clip for clip in listed if clip.get("id") == clip_id), None)
        assert listed_clip is not None, f"clip {clip_id} missing from list"
        for field in ("title", "content", "language", "favorited"):
            assert listed_clip.get(field) == expected.get(field), (
                field,
                listed_clip,
                expected,
            )


def verify_empty_selection_feedback(page: Any) -> None:
    empty_prompt = page.locator("#codeSnippetMergeEmpty")
    empty_prompt.wait_for(state="visible")
    assert "勾选代码片段" in (empty_prompt.inner_text() or ""), empty_prompt.inner_text()
    assert page.locator("#codeSnippetMergePreview").input_value() == ""
    assert page.locator("#copyCodeSnippetMerge").is_disabled()


def run_browser_smoke(
    base_url: str,
    *,
    first_id: int,
    second_id: int,
    expected_merged_content: str,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install the repository requirements "
            "and provide an already-cached Chromium browser."
        ) from error

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(chromium_executable(playwright.chromium)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        browser_errors: list[str] = []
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
            page.locator("#clipList").wait_for(state="visible")
            verify_empty_selection_feedback(page)

            second_checkbox = page.locator(
                f'#clipList input[data-clip-id="{second_id}"]'
            )
            first_checkbox = page.locator(
                f'#clipList input[data-clip-id="{first_id}"]'
            )
            second_checkbox.check()
            first_checkbox.check()
            page.locator("#selectedClipReview").wait_for(state="visible")
            preview = page.locator("#codeSnippetMergePreview")
            page.wait_for_function(
                "expected => document.querySelector('#codeSnippetMergePreview')?.value === expected",
                arg=expected_merged_content,
            )
            assert preview.input_value() == expected_merged_content, repr(preview.input_value())
            merge_items = page.locator("#codeSnippetMergeOrder > li")
            assert merge_items.count() == 2, merge_items.all_inner_texts()
            order_text = "\n".join(merge_items.all_inner_texts())
            assert SECOND_TITLE in order_text and FIRST_TITLE in order_text, order_text
            assert SECOND_LANGUAGE in order_text and FIRST_LANGUAGE in order_text, order_text

            page.evaluate(
                """() => {
                  const clipboard = navigator.clipboard;
                  const realWriteText = clipboard.writeText.bind(clipboard);
                  window.__batchCopyWriteCount = 0;
                  Object.defineProperty(clipboard, "writeText", {
                    configurable: true,
                    value: async text => {
                      window.__batchCopyWriteCount += 1;
                      return realWriteText(text);
                    }
                  });
                }"""
            )
            copy_button = page.locator("#copyCodeSnippetMerge")
            assert not copy_button.is_disabled()
            copy_button.click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=expected_merged_content,
                timeout=10_000,
            )
            copied_content = page.evaluate("navigator.clipboard.readText()")
            assert copied_content == expected_merged_content, repr(copied_content)
            assert page.evaluate("window.__batchCopyWriteCount") == 1
            page.wait_for_function(
                "() => /已复制/.test(document.querySelector('#codeSnippetMergeStatus')?.textContent || '')"
            )
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            context.close()
        finally:
            browser.close()


def run_smoke() -> None:
    use_short_temp_directory()
    temporary_root = Path(
        os.environ.get("TMPDIR") or tempfile.gettempdir()
    ).expanduser().resolve()
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-batch-copy-", dir=temporary_root
    ) as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            first = create_clip(
                base_url,
                title=FIRST_TITLE,
                content=FIRST_CONTENT,
                language=FIRST_LANGUAGE,
            )
            second = create_clip(
                base_url,
                title=SECOND_TITLE,
                content=SECOND_CONTENT,
                language=SECOND_LANGUAGE,
            )
            unselected = create_clip(
                base_url,
                title=UNSELECTED_TITLE,
                content=UNSELECTED_CONTENT,
                language=UNSELECTED_LANGUAGE,
            )
            set_favorite(base_url, int(second["id"]), True)
            initial_clips = [
                request_json(base_url, f"/api/clips/{clip['id']}")
                for clip in (first, second, unselected)
            ]
            assert [clip["favorited"] for clip in initial_clips] == [False, True, False]
            assert_original_clips_unchanged(base_url, initial_clips)

            expected_merged_content = MERGE_SEPARATOR.join(
                [SECOND_CONTENT, FIRST_CONTENT]
            )
            run_browser_smoke(
                base_url,
                first_id=int(first["id"]),
                second_id=int(second["id"]),
                expected_merged_content=expected_merged_content,
            )
            assert_original_clips_unchanged(base_url, initial_clips)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)

    print(
        "Snippet batch-copy smoke passed: empty-selection feedback, ordered merge "
        "preview, one clipboard write, and unchanged snippet/favorite state verified."
    )


if __name__ == "__main__":
    run_smoke()
