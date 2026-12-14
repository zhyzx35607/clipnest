#!/usr/bin/env python3
"""通过真实 FastAPI 服务验证筛选收藏的 Markdown 下载。"""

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
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SEARCH_TERM = "Markdown导出验证"
TITLE = "星河计划 Markdown导出验证 [草稿] * #1"
URL = "https://docs.example.test/markdown-export?source=smoke&version=1"
NOTES = "中文备注：优先处理 `上线` 与 [审阅] * 第二轮"
ARCHIVED_TITLE = "Markdown导出验证 _归档_ [审阅]"
UNRELATED_TITLE = "无关收藏：不应导出"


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
                raise RuntimeError(f"FastAPI 服务启动失败：\n{details}")
            try:
                with urlopen(f"{base_url}/api/clips", timeout=2) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        details = stop_server(server)
        raise RuntimeError(f"FastAPI 服务在 30 秒内未就绪：\n{details}")
    except BaseException:
        stop_server(server)
        raise


def request_bytes(
    base_url: str, path: str, *, method: str = "GET", payload: dict[str, Any] | None = None
) -> bytes:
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
            return response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} 返回 HTTP {error.code}: {details}"
        ) from error


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    return json.loads(
        request_bytes(base_url, path, method=method, payload=payload).decode("utf-8")
    )


def create_clip(base_url: str, title: str, url: str, notes: str = "") -> dict[str, Any]:
    response = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={"title": title, "url": url, "source_type": "link", "notes": notes},
    )
    assert isinstance(response, dict) and isinstance(response.get("id"), int), response
    return response


def list_clips(base_url: str, **params: str) -> list[dict[str, Any]]:
    query = urlencode(params)
    response = request_json(
        base_url, f"/api/clips?{query}" if query else "/api/clips"
    )
    assert isinstance(response, list), response
    return response


def snapshot_clip_data(database_path: Path) -> dict[str, tuple[Any, ...]]:
    snapshot: dict[str, tuple[Any, ...]] = {}
    with sqlite3.connect(database_path) as connection:
        for table_name in ("clips", "clip_tags", "clip_collections"):
            columns = tuple(
                row[1]
                for row in connection.execute(f'PRAGMA table_info("{table_name}")')
            )
            rows = tuple(
                sorted(
                    (
                        tuple(row)
                        for row in connection.execute(f'SELECT * FROM "{table_name}"')
                    ),
                    key=repr,
                )
            )
            snapshot[table_name] = (columns, rows)
    return snapshot


def markdown_text(value: str) -> str:
    normalized = value.replace("\r", " ").replace("\n", " ")
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>])", r"\\\1", normalized)


def assert_empty_export_rejected(base_url: str) -> None:
    body = json.dumps(
        {"clip_ids": [], "format": "markdown"}, ensure_ascii=False
    ).encode("utf-8")
    request = Request(
        f"{base_url}/api/bundle-export/download",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            raise AssertionError(f"空 ID 导出应失败，实际返回 HTTP {response.status}")
    except HTTPError as error:
        details = json.loads(error.read().decode("utf-8"))
        assert error.code == 422, f"空 ID 导出应返回 HTTP 422：{details!r}"
        assert details.get("detail") == "请至少选择一条收藏内容", details


def verify_markdown_export(base_url: str, database_path: Path, directory: Path) -> None:
    primary = create_clip(base_url, TITLE, URL, NOTES)
    archived = create_clip(
        base_url,
        ARCHIVED_TITLE,
        "https://docs.example.test/markdown-export-archived",
        "归档备注：仍应包含在对应筛选结果中。",
    )
    unrelated = create_clip(
        base_url,
        UNRELATED_TITLE,
        "https://other.example.test/unrelated",
        "完全不同的内容",
    )
    archive_response = request_json(
        base_url,
        "/api/clips/archive",
        method="POST",
        payload={"clip_ids": [archived["id"]], "archived": True},
    )
    assert archive_response.get("success_count") == 1, archive_response

    matching = list_clips(base_url, q=SEARCH_TERM, archived="all")
    matching_ids = {clip["id"] for clip in matching}
    assert (
        matching_ids == {primary["id"], archived["id"]} and len(matching) == 2
    ), matching
    archived_matches = list_clips(base_url, q=SEARCH_TERM, archived="archived")
    assert [clip["id"] for clip in archived_matches] == [archived["id"]], archived_matches
    active_matches = list_clips(base_url, q=SEARCH_TERM, archived="unarchived")
    assert [clip["id"] for clip in active_matches] == [primary["id"]], active_matches
    assert list_clips(base_url, q="没有对应收藏的搜索词", archived="all") == []
    assert unrelated["id"] not in matching_ids

    selected_ids = [clip["id"] for clip in matching]
    before_export = snapshot_clip_data(database_path)
    download_body = request_bytes(
        base_url,
        "/api/bundle-export/download",
        method="POST",
        payload={"clip_ids": selected_ids, "format": "markdown"},
    )
    downloaded_file = directory / "selected-clips.md"
    downloaded_file.write_bytes(download_body)
    markdown = downloaded_file.read_text(encoding="utf-8")

    expected_headings = [
        f"## {index}. {markdown_text(clip['title'])}"
        for index, clip in enumerate(matching, 1)
    ]
    actual_headings = re.findall(r"^## \d+\. .+$", markdown, flags=re.MULTILINE)
    assert actual_headings == expected_headings, actual_headings
    assert f"共 {len(selected_ids)} 条内容" in markdown
    for clip in matching:
        assert f"- 创建时间：{markdown_text(clip['created_at'])}" in markdown, clip
        assert f"(<{clip['url']}>)" in markdown, clip
        if clip["id"] == primary["id"]:
            assert NOTES in markdown
            assert "星河计划" in markdown and "草稿" in markdown
    assert UNRELATED_TITLE not in markdown
    assert "无关收藏" not in markdown

    assert_empty_export_rejected(base_url)
    after_export = snapshot_clip_data(database_path)
    assert after_export == before_export, "Markdown 导出前后收藏数据发生变化"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-markdown-export-") as temp_dir:
        directory = Path(temp_dir)
        database_path = directory / "smoke.sqlite3"
        server, base_url = start_server(database_path)
        try:
            verify_markdown_export(base_url, database_path, directory)
        finally:
            stop_server(server)
    print("Markdown 导出冒烟检查通过：搜索/归档筛选、选中项下载、空导出错误及数据不变。")


if __name__ == "__main__":
    main()
