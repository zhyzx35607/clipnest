#!/usr/bin/env python3
"""Exercise snippet-to-template conversion, rendering, and copy in ClipNest."""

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
SOURCE_TITLE = "Snippet template render smoke"
SOURCE_CONTENT = (
    "def greet():\n"
    '    return "Hello, {{name}}! Welcome, {{ name }}."\n'
)
SOURCE_LANGUAGE = "python"
RENDERED_CONTENT = (
    "def greet():\n"
    '    return "Hello, Ada! Welcome, Ada."\n'
)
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


def create_source_clip(base_url: str) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": SOURCE_TITLE,
            "content": SOURCE_CONTENT,
            "source_type": "code",
            "language": SOURCE_LANGUAGE,
        },
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    clip_id = created["id"]
    favorited = request_json(
        base_url,
        f"/api/clips/{clip_id}/favorite",
        method="PATCH",
        payload={"favorited": True},
    )
    assert favorited.get("favorited") is True, favorited
    verify_source_clip(base_url, clip_id)
    return clip_id


def verify_source_clip(base_url: str, clip_id: int) -> None:
    clip = request_json(base_url, f"/api/clips/{clip_id}")
    assert clip.get("id") == clip_id, clip
    assert clip.get("title") == SOURCE_TITLE, clip
    assert clip.get("source_type") == "code", clip
    assert clip.get("language") == SOURCE_LANGUAGE, clip
    assert clip.get("content") == SOURCE_CONTENT, clip
    assert clip.get("favorited") is True, clip


def run_browser_smoke(base_url: str, clip_id: int) -> int:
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
            page.locator("#queryFilter").fill(SOURCE_TITLE)
            page.locator('#filterForm button[type="submit"]').click()

            convert_button = page.locator(
                '#clipList button[data-action="create-template-from-clip"]'
                f'[data-id="{clip_id}"]'
            )
            convert_button.wait_for(state="visible")

            with page.expect_response(
                lambda response: response.url.endswith(
                    f"/api/clips/{clip_id}/template"
                )
                and response.request.method == "POST"
            ) as template_response_info:
                convert_button.click()
            template_response = template_response_info.value
            assert template_response.status == 201, (
                f"UI template conversion returned HTTP {template_response.status}: "
                f"{template_response.text()}"
            )
            template = template_response.json()
            assert isinstance(template.get("id"), int), template
            template_id = template["id"]
            assert template.get("source_clip_id") == clip_id, template
            assert template.get("name") == SOURCE_TITLE, template
            assert template.get("body") == SOURCE_CONTENT, template
            assert template.get("fields") == ["name"], template

            page.locator("#templateDialog[open]").wait_for(state="visible")
            assert page.url.endswith("/?templates=1"), page.url
            assert page.locator("#templateName").input_value() == SOURCE_TITLE
            assert page.locator("#templateBody").input_value() == SOURCE_CONTENT

            name_input = page.locator(
                '#templateFields input[data-template-field="name"]'
            )
            assert name_input.count() == 1
            assert name_input.input_value() == ""
            empty_render = SOURCE_CONTENT.replace("{{name}}", "").replace(
                "{{ name }}", ""
            )
            field_status = page.locator("#templateFieldStatus")
            assert field_status.text_content() == (
                "尚未填写：name。填写后即可复制生成结果。"
            )
            assert page.locator("#templatePreview").text_content() == empty_render
            assert page.locator("#copyTemplateResult").is_disabled()
            assert page.locator("#saveTemplateResult").is_disabled()
            missing_value_response = request_json(
                base_url,
                f"/api/templates/{template_id}/render",
                method="POST",
                payload={"values": {}},
            )
            assert missing_value_response.get("text") == empty_render, missing_value_response
            assert missing_value_response.get("fields") == ["name"], missing_value_response

            name_input.fill("Ada")
            assert field_status.text_content() == "所有字段已填写，可以复制生成结果。"
            assert page.locator("#templatePreview").text_content() == RENDERED_CONTENT
            assert page.locator("#copyTemplateResult").is_enabled()
            assert page.locator("#saveTemplateResult").is_enabled()
            filled_render_response = request_json(
                base_url,
                f"/api/templates/{template_id}/render",
                method="POST",
                payload={"values": {"name": "Ada"}},
            )
            assert filled_render_response.get("text") == RENDERED_CONTENT, filled_render_response
            assert filled_render_response.get("fields") == ["name"], filled_render_response
            page.locator("#copyTemplateResult").click()
            page.wait_for_function(
                "expected => navigator.clipboard.readText().then(text => text === expected)",
                arg=RENDERED_CONTENT,
                timeout=10_000,
            )
            assert page.evaluate("navigator.clipboard.readText()") == RENDERED_CONTENT
            page.wait_for_function(
                "() => document.querySelector('#successNotice')?.textContent.includes('已复制')"
            )

            saved_template = request_json(base_url, f"/api/templates/{template_id}")
            assert saved_template.get("source_clip_id") == clip_id, saved_template
            assert saved_template.get("body") == SOURCE_CONTENT, saved_template
            assert saved_template.get("fields") == ["name"], saved_template
            assert not browser_errors, "Browser errors detected:\n" + "\n".join(
                browser_errors
            )
            context.close()
            return template_id
        finally:
            browser.close()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-template-render-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clip_id = create_source_clip(base_url)
            template_id = run_browser_smoke(base_url, clip_id)
            verify_source_clip(base_url, clip_id)
            print(
                "Snippet template render smoke passed: "
                f"source clip {clip_id}, template {template_id}; "
                "empty and filled renders, preview, clipboard, and source state verified."
            )
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)


if __name__ == "__main__":
    main()
