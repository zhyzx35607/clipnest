#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证收藏集 Markdown 导出。"""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
COLLECTION_NAME = "ClipNest 导出验证集"
CLIP_DATA_TABLES = (
    "clips",
    "clip_tags",
    "clip_collections",
    "clip_versions",
    "clip_images",
    "collections",
    "shared_collections",
    "shared_collection_clips",
    "reading_highlights",
)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[str]) -> str:
    if server.poll() is None:
        server.send_signal(signal.SIGINT)
        try:
            server.wait(timeout=10)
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
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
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
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                details = stop_server(server)
                raise RuntimeError(f"ClipNest 服务启动失败：\n{details}")
            try:
                with urlopen(f"{base_url}/api/clips", timeout=2) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        details = stop_server(server)
        raise RuntimeError(f"ClipNest 服务在 30 秒内未就绪：\n{details}")
    except BaseException:
        stop_server(server)
        raise


def request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any, bytes]:
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    http_request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(http_request, timeout=15) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    status, _headers, body = request(
        base_url, path, method=method, payload=payload
    )
    assert 200 <= status < 300, (
        f"{method} {path} 返回 HTTP {status}: "
        f"{body.decode('utf-8', errors='replace')}"
    )
    return json.loads(body.decode("utf-8"))


def create_clip(
    base_url: str,
    *,
    title: str,
    url: str,
    content: str,
    collection_id: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "url": url,
        "content": content,
        "tags": ["导出验证", "中文标签"],
        "source_type": "link",
    }
    if collection_id is not None:
        payload["collection_id"] = collection_id
    response = request_json(
        base_url, "/api/clips", method="POST", payload=payload
    )
    assert isinstance(response, dict) and isinstance(response.get("id"), int), response
    return response


def database_snapshot(
    database_path: Path,
) -> tuple[tuple[str, tuple[tuple[Any, ...], ...]], ...]:
    with sqlite3.connect(database_path) as connection:
        existing_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        }
        tables = []
        for table_name in CLIP_DATA_TABLES:
            if table_name not in existing_tables:
                tables.append((table_name, ()))
                continue
            quoted_name = '"' + table_name.replace('"', '""') + '"'
            rows = tuple(
                sorted(
                    (
                        tuple(row)
                        for row in connection.execute(
                            f"SELECT * FROM {quoted_name}"
                        )
                    ),
                    key=repr,
                )
            )
            tables.append((table_name, rows))
        return tuple(tables)


def markdown_text(value: str) -> str:
    normalized = value.replace("\r", " ").replace("\n", " ")
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>])", r"\\\1", normalized)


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


def verify_browser_export(
    base_url: str,
    database_path: Path,
    primary: dict[str, Any],
    secondary: dict[str, Any],
    excluded: dict[str, Any],
) -> None:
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
        try:
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            browser_errors: list[str] = []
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

            export_button = page.locator("#downloadSelectedMarkdown")
            assert export_button.is_disabled(), "空选时 Markdown 下载按钮应禁用"
            assert "尚未选择剪藏" in page.locator("#bulkExportStatus").inner_text()

            selectors = {
                clip["id"]: f'#clipList input[data-clip-id="{clip["id"]}"]'
                for clip in (primary, secondary, excluded)
            }
            for selector in selectors.values():
                page.locator(selector).wait_for(state="visible")
            assert page.locator("#clipList input[data-clip-id]").count() == 3

            before = database_snapshot(database_path)
            page.locator(selectors[primary["id"]]).check()
            page.locator(selectors[secondary["id"]]).check()
            assert page.locator(selectors[excluded["id"]]).is_checked() is False
            assert export_button.is_enabled(), "选中剪藏后 Markdown 下载按钮应启用"

            with page.expect_response(
                lambda response: response.url.endswith(
                    "/api/bundle-export/download"
                )
                and response.request.method == "POST"
            ) as response_info:
                with page.expect_download(timeout=15000) as download_info:
                    export_button.click()
            response = response_info.value
            download = download_info.value
            assert response.status == 200, (
                f"UI Markdown 下载返回 HTTP {response.status}: {response.text()}"
            )
            assert download.suggested_filename == "收藏导出.md", (
                download.suggested_filename
            )
            download_path = download.path()
            assert download_path is not None
            markdown = Path(download_path).read_text(encoding="utf-8")

            assert "共 2 条内容" in markdown, markdown
            assert f"## 1. {markdown_text(primary['title'])}" in markdown
            assert f"## 2. {markdown_text(secondary['title'])}" in markdown
            assert primary["content"] in markdown
            assert secondary["content"] in markdown
            source_destination = quote(
                primary["url"], safe=":/?#[]@!$&'()*+,;=%"
            )
            assert (
                f"- 来源：[{markdown_text(primary['url'])}]"
                f"(<{source_destination}>)" in markdown
            ), markdown
            assert excluded["title"] not in markdown
            assert excluded["content"] not in markdown
            assert not browser_errors, (
                "Browser errors detected:\n" + "\n".join(browser_errors)
            )

            after = database_snapshot(database_path)
            assert before == after, (
                "UI Markdown export modified clip data; changed tables: "
                + ", ".join(
                    name
                    for (name, before_rows), (_, after_rows) in zip(before, after)
                    if before_rows != after_rows
                )
            )
            context.close()
        finally:
            browser.close()


def verify_collection_export(base_url: str, database_path: Path) -> None:
    collection = request_json(
        base_url,
        "/api/collections",
        method="POST",
        payload={"name": COLLECTION_NAME},
    )
    assert isinstance(collection, dict) and isinstance(collection.get("id"), int), (
        collection
    )
    collection_id = collection["id"]

    primary = create_clip(
        base_url,
        title="中文计划 [一] *终稿*",
        url="https://docs.example.test/collection/(primary)?ref=smoke&v=1",
        content="第一段正文：保留中文和 **Markdown**。\n第二行正文。",
        collection_id=collection_id,
    )
    secondary = create_clip(
        base_url,
        title="第二条导出内容",
        url="https://docs.example.test/collection/second?from=smoke",
        content="第二条剪藏的正文内容。",
        collection_id=collection_id,
    )
    unrelated = create_clip(
        base_url,
        title="不属于该收藏集的内容",
        url="https://other.example.test/unrelated",
        content="此正文不应出现在收藏集导出中。",
    )

    collection_clips = request_json(
        base_url,
        f"/api/clips?{urlencode({'collection': str(collection_id)})}",
    )
    assert [clip["id"] for clip in collection_clips] == [
        primary["id"],
        secondary["id"],
    ], collection_clips

    empty_collection = request_json(
        base_url,
        "/api/collections",
        method="POST",
        payload={"name": "空收藏集导出验证"},
    )
    empty_collection_id = empty_collection["id"]
    before = database_snapshot(database_path)

    status, headers, body = request(
        base_url, f"/api/collections/{collection_id}/markdown"
    )
    assert status == 200, (status, body.decode("utf-8", errors="replace"))
    assert headers.get("Content-Type") == "text/markdown; charset=utf-8", headers
    assert headers.get("Content-Disposition") == (
        "attachment; filename*=UTF-8''" + quote(f"{COLLECTION_NAME}.md", safe="")
    ), headers
    markdown = body.decode("utf-8")
    assert markdown.encode("utf-8") == body
    assert "共 2 条内容" in markdown
    assert f"## 1. {markdown_text(primary['title'])}" in markdown
    assert f"## 2. {markdown_text(secondary['title'])}" in markdown
    source_destination = quote(
        primary["url"], safe=":/?#[]@!$&'()*+,;=%"
    )
    assert (
        f"- 来源：[{markdown_text(primary['url'])}]"
        f"(<{source_destination}>)" in markdown
    ), markdown
    assert "### 已保存正文\n\n第一段正文：保留中文和 **Markdown**。\n第二行正文。" in markdown
    assert "### 已保存正文\n\n第二条剪藏的正文内容。" in markdown
    assert "导出验证" in markdown and "中文标签" in markdown
    assert unrelated["title"] not in markdown
    assert unrelated["content"] not in markdown

    empty_status, _empty_headers, empty_body = request(
        base_url, f"/api/collections/{empty_collection_id}/markdown"
    )
    assert empty_status == 422, (
        empty_status,
        empty_body.decode("utf-8", errors="replace"),
    )
    assert json.loads(empty_body.decode("utf-8")) == {
        "detail": "该收藏集没有可导出的内容"
    }

    empty_bundle_status, _bundle_headers, empty_bundle_body = request(
        base_url,
        "/api/bundle-export/download",
        method="POST",
        payload={"clip_ids": [], "format": "markdown"},
    )
    assert empty_bundle_status == 422, (
        empty_bundle_status,
        empty_bundle_body.decode("utf-8", errors="replace"),
    )
    assert json.loads(empty_bundle_body.decode("utf-8")) == {
        "detail": "请至少选择一条收藏内容"
    }
    after = database_snapshot(database_path)
    before_tables = dict(before)
    after_tables = dict(after)
    changed_tables = [
        name
        for name in sorted(before_tables.keys() | after_tables.keys())
        if before_tables.get(name, ()) != after_tables.get(name, ())
    ]
    assert not changed_tables, (
        "Markdown export or rejected empty exports modified database contents; "
        f"changed tables: {changed_tables}"
    )
    verify_browser_export(base_url, database_path, primary, secondary, unrelated)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-clip-collection-export-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            verify_collection_export(base_url, database_path)
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)
    print(
        "ClipNest Markdown 冒烟检查通过：收藏集与浏览器多选导出、空内容错误及数据不变。"
    )


if __name__ == "__main__":
    main()
