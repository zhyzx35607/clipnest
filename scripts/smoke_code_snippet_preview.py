#!/usr/bin/env python3
"""Exercise code-snippet saving, preview, and copy in a real ClipNest app."""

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
CODE_TITLE = "Code preview smoke snippet"
CODE_LANGUAGE = "python"
CODE_CONTENT = "\n  def greet(name):\n    return f'Hello, {name}'\n\n"
TEXT_TITLE = "Plain text smoke note"
TEXT_CONTENT = "Plain text still renders normally in the detail view."
OPTIONAL_LANGUAGE_TITLE = "Code preview smoke without language"
OPTIONAL_LANGUAGE_CONTENT = "print('language is optional')\n"
SERVER_START_TIMEOUT_SECONDS = 30


def use_short_temp_directory() -> None:
    temp_directory = os.environ.get("TMPDIR") or tempfile.gettempdir()
    os.environ["TMPDIR"] = temp_directory
    tempfile.tempdir = temp_directory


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
        part
        for part in (str(ROOT / "src"), environment.get("PYTHONPATH", ""))
        if part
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
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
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


def verify_api_clip(
    base_url: str,
    clip_id: int,
    *,
    source_type: str,
    title: str,
    content: str,
    language: str | None,
) -> None:
    detail = request_json(base_url, f"/api/clips/{clip_id}")
    assert detail.get("id") == clip_id, detail
    assert detail.get("source_type") == source_type, detail
    assert detail.get("title") == title, detail
    assert detail.get("content") == content, detail
    assert detail.get("language") == language, detail

    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list), clips
    listed = next((clip for clip in clips if clip.get("id") == clip_id), None)
    assert listed is not None, f"clip {clip_id} missing from /api/clips: {clips}"
    assert listed.get("source_type") == source_type, listed
    assert listed.get("content") == content, listed
    assert listed.get("language") == language, listed


def create_code_clip_without_language(base_url: str) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": OPTIONAL_LANGUAGE_TITLE,
            "content": OPTIONAL_LANGUAGE_CONTENT,
            "source_type": "code",
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    clip_id = created["id"]
    verify_api_clip(
        base_url,
        clip_id,
        source_type="code",
        title=OPTIONAL_LANGUAGE_TITLE,
        content=OPTIONAL_LANGUAGE_CONTENT,
        language=None,
    )
    return clip_id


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


def run_browser_smoke(
    base_url: str, optional_language_clip_id: int
) -> tuple[int, int]:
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
            context = browser.new_context(
                permissions=["clipboard-read", "clipboard-write"]
            )
            page = context.new_page()
            page.on(
                "console",
                lambda message: browser_errors.append(
                    f"console.error: {message.text}"
                )
                if message.type == "error"
                else None,
            )
            page.on(
                "pageerror",
                lambda error: browser_errors.append(f"pageerror: {error}"),
            )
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

            page.locator("#clipTitle").fill(CODE_TITLE)
            page.locator("#clipContent").fill(CODE_CONTENT)
            page.locator("#clipLanguage").fill(CODE_LANGUAGE)
            page.locator("#saveAsCode").check()
            with page.expect_response(
                lambda response: response.url.endswith("/api/clips")
                and response.request.method == "POST"
            ) as code_response_info:
                page.locator('#clipForm button[type="submit"]').click()
            code_response = code_response_info.value
            assert code_response.status == 201, (
                f"UI code save returned HTTP {code_response.status}: "
                f"{code_response.text()}"
            )
            code_clip = code_response.json()
            assert isinstance(code_clip.get("id"), int), code_clip
            code_clip_id = code_clip["id"]
            verify_api_clip(
                base_url,
                code_clip_id,
                source_type="code",
                title=CODE_TITLE,
                content=CODE_CONTENT,
                language=CODE_LANGUAGE,
            )

            code_open_button = page.locator(
                f'#clipList button[data-action="open-clip"][data-id="{code_clip_id}"]'
            )
            code_open_button.wait_for(state="visible")
            code_open_button.click()
            page.locator("#detailDialog").wait_for(state="visible")
            page.wait_for_function(
                "clipId => document.querySelector('#copyCodeButton').dataset.clipId "
                "=== String(clipId) && !document.querySelector('#codeDetailSection').hidden",
                arg=code_clip_id,
            )
            preview = page.locator("#codePreview code").evaluate(
                "element => element.textContent"
            )
            assert preview == CODE_CONTENT, repr(preview)
            language_badge = page.locator("#codeLanguageBadge").inner_text().strip()
            assert language_badge.casefold() == CODE_LANGUAGE, language_badge

            page.locator('[data-action="copy-code"]').click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=CODE_CONTENT,
                timeout=10_000,
            )
            clipboard_text = page.evaluate("navigator.clipboard.readText()")
            assert clipboard_text == CODE_CONTENT, repr(clipboard_text)

            page.locator("#closeDialog").click()
            optional_language_button = page.locator(
                '#clipList button[data-action="open-clip"]'
                f'[data-id="{optional_language_clip_id}"]'
            )
            optional_language_button.wait_for(state="visible")
            optional_language_button.click()
            page.locator("#detailDialog").wait_for(state="visible")
            page.wait_for_function(
                "clipId => document.querySelector('#copyCodeButton').dataset.clipId "
                "=== String(clipId) && !document.querySelector('#codeDetailSection').hidden",
                arg=optional_language_clip_id,
            )
            optional_preview = page.locator("#codePreview code").evaluate(
                "element => element.textContent"
            )
            assert optional_preview == OPTIONAL_LANGUAGE_CONTENT, repr(optional_preview)
            optional_language_badge = page.locator(
                "#codeLanguageBadge"
            ).inner_text().strip()
            assert optional_language_badge == "未指定语言", optional_language_badge
            page.locator('[data-action="copy-code"]').click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=OPTIONAL_LANGUAGE_CONTENT,
                timeout=10_000,
            )
            assert page.evaluate("navigator.clipboard.readText()") == OPTIONAL_LANGUAGE_CONTENT

            page.locator("#closeDialog").click()
            page.locator("#clipTitle").fill(TEXT_TITLE)
            page.locator("#clipContent").fill(TEXT_CONTENT)
            assert not page.locator("#saveAsCode").is_checked(), (
                "The code-mode checkbox should reset before saving a plain text clip."
            )
            with page.expect_response(
                lambda response: response.url.endswith("/api/clips")
                and response.request.method == "POST"
            ) as text_response_info:
                page.locator('#clipForm button[type="submit"]').click()
            text_response = text_response_info.value
            assert text_response.status == 201, (
                f"UI text save returned HTTP {text_response.status}: "
                f"{text_response.text()}"
            )
            text_clip = text_response.json()
            assert isinstance(text_clip.get("id"), int), text_clip
            text_clip_id = text_clip["id"]
            verify_api_clip(
                base_url,
                text_clip_id,
                source_type="text",
                title=TEXT_TITLE,
                content=TEXT_CONTENT,
                language=None,
            )

            text_open_button = page.locator(
                f'#clipList button[data-action="open-clip"][data-id="{text_clip_id}"]'
            )
            text_open_button.wait_for(state="visible")
            text_open_button.click()
            page.locator("#detailDialog").wait_for(state="visible")
            page.wait_for_function(
                "clipId => document.querySelector('#detailTitle').textContent "
                "=== 'Plain text smoke note'",
                arg=text_clip_id,
            )
            code_section_hidden = page.locator("#codeDetailSection").evaluate(
                "element => element.hidden"
            )
            assert code_section_hidden, "Plain text detail unexpectedly showed code preview."
            rendered_text = page.locator(
                '#detailBody [data-detail-content="true"]'
            ).text_content()
            assert rendered_text == TEXT_CONTENT, repr(rendered_text)
            assert page.locator("#detailContentEditor").input_value() == TEXT_CONTENT

            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            context.close()
            return code_clip_id, text_clip_id
        finally:
            browser.close()


def main() -> None:
    use_short_temp_directory()
    with tempfile.TemporaryDirectory(prefix="clipnest-code-preview-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            optional_language_clip_id = create_code_clip_without_language(base_url)
            code_clip_id, text_clip_id = run_browser_smoke(
                base_url, optional_language_clip_id
            )
            print(
                "Code snippet preview smoke passed: "
                f"UI code clip {code_clip_id}, optional-language API clip "
                f"{optional_language_clip_id}, plain text clip {text_clip_id}."
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)


if __name__ == "__main__":
    main()
