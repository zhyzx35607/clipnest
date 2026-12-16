#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证筛选后的 Markdown 收藏导出。"""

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
SEARCH_TERM = "CLIP-MD-SMOKE"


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


def request_bytes(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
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


def create_clip(
    base_url: str, title: str, url: str, content: str
) -> dict[str, Any]:
    response = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={
            "title": title,
            "url": url,
            "content": content,
            "source_type": "link",
        },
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


def snapshot_clips(database_path: Path) -> tuple[tuple[Any, ...], ...]:
    with sqlite3.connect(database_path) as connection:
        return tuple(
            tuple(row)
            for row in connection.execute("SELECT * FROM clips ORDER BY id")
        )


def markdown_text(value: str) -> str:
    normalized = value.replace("\r", " ").replace("\n", " ")
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>])", r"\\\1", normalized)


def download_markdown(base_url: str, clip_ids: list[int]) -> bytes:
    body = json.dumps(
        {"clip_ids": clip_ids, "format": "markdown"}, ensure_ascii=False
    ).encode("utf-8")
    request = Request(
        f"{base_url}/api/bundle-export/download",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=15) as response:
        assert response.status == 200, response.status
        assert response.headers.get_content_type() == "text/markdown", response.headers
        assert "attachment" in response.headers.get("Content-Disposition", ""), (
            response.headers
        )
        return response.read()


def assert_empty_export_rejected(base_url: str) -> None:
    request = Request(
        f"{base_url}/api/bundle-export/download",
        data=json.dumps(
            {"clip_ids": [], "format": "markdown"}, ensure_ascii=False
        ).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            raise AssertionError(f"空结果导出应失败，实际返回 HTTP {response.status}")
    except HTTPError as error:
        details = json.loads(error.read().decode("utf-8"))
        assert error.code == 422, details
        assert details.get("detail") == "请至少选择一条收藏内容", details


def verify_export(base_url: str, database_path: Path, directory: Path) -> None:
    primary = create_clip(
        base_url,
        "中文计划 [一] *终稿*",
        "https://docs.example.test/clip-md-primary?ref=smoke&v=1",
        f"正文一：{SEARCH_TERM}\n第二行保留 **Markdown**。",
    )
    secondary = create_clip(
        base_url,
        "第二条 Markdown 收藏",
        "https://docs.example.test/clip-md-secondary",
        f"Second saved body contains {SEARCH_TERM}.",
    )
    archived = create_clip(
        base_url,
        "已归档 CLIP-MD-SMOKE",
        "https://docs.example.test/clip-md-archived",
        "Archived body should not be exported.",
    )
    unrelated = create_clip(
        base_url,
        "不匹配的收藏",
        "https://other.example.test/unrelated",
        "Unrelated body.",
    )
    archive_response = request_json(
        base_url,
        "/api/clips/archive",
        method="POST",
        payload={"clip_ids": [archived["id"]], "archived": True},
    )
    assert archive_response.get("success_count") == 1, archive_response

    all_matches = list_clips(base_url, q=SEARCH_TERM, archived="all")
    assert {clip["id"] for clip in all_matches} == {
        primary["id"],
        secondary["id"],
        archived["id"],
    }, all_matches
    active_matches = list_clips(
        base_url, q=SEARCH_TERM, archived="unarchived"
    )
    assert {clip["id"] for clip in active_matches} == {
        primary["id"],
        secondary["id"],
    }, active_matches
    archived_matches = list_clips(base_url, q=SEARCH_TERM, archived="archived")
    assert [clip["id"] for clip in archived_matches] == [archived["id"]], (
        archived_matches
    )

    empty_matches = list_clips(
        base_url, q="NO-SUCH-CLIP-MARKDOWN-SMOKE", archived="all"
    )
    assert empty_matches == [], empty_matches
    cleared_matches = list_clips(base_url, archived="all")
    assert {clip["id"] for clip in cleared_matches} == {
        primary["id"],
        secondary["id"],
        archived["id"],
        unrelated["id"],
    }, cleared_matches
    assert len(cleared_matches) == 4

    before_clips = list_clips(base_url, archived="all")
    before_database = snapshot_clips(database_path)
    assert_empty_export_rejected(base_url)
    downloaded = download_markdown(
        base_url, [clip["id"] for clip in active_matches]
    )
    downloaded_path = directory / "selected-clips.md"
    downloaded_path.write_bytes(downloaded)
    markdown = downloaded_path.read_text(encoding="utf-8")
    assert markdown.encode("utf-8") == downloaded
    assert "共 2 条内容" in markdown

    for position, clip in enumerate(active_matches, start=1):
        assert f"## {position}. {markdown_text(clip['title'])}" in markdown, clip
        assert f"- 创建时间：{markdown_text(clip['created_at'])}" in markdown, clip
        assert (
            f"- 来源：[{markdown_text(clip['url'])}](<{clip['url']}>)" in markdown
        ), clip
        assert f"### 已保存正文\n\n{clip['content']}" in markdown, clip

    for excluded in (
        "已归档 CLIP-MD-SMOKE",
        "Archived body should not be exported.",
        "不匹配的收藏",
        "Unrelated body.",
    ):
        assert excluded not in markdown, excluded

    assert list_clips(base_url, archived="all") == before_clips
    assert snapshot_clips(database_path) == before_database


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-clip-markdown-") as temp_dir:
        directory = Path(temp_dir)
        server, base_url = start_server(directory / "smoke.sqlite3")
        try:
            verify_export(base_url, directory / "smoke.sqlite3", directory)
        finally:
            stop_server(server)
    print(
        "ClipNest Markdown 冒烟检查通过：筛选/清空、下载读回、正文与元数据及数据不变。"
    )


if __name__ == "__main__":
    main()
