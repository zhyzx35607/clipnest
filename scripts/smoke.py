#!/usr/bin/env python3
"""通过真实 FastAPI 进程与 SQLite 验证剪藏、收件箱和收藏集。"""

from __future__ import annotations

import json
import os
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


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("localhost", 0))
        return listener.getsockname()[1]


def request(
    base_url: str,
    path: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> Any:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urlopen(req, timeout=5) as response:
        result = response.read()
        return json.loads(result) if result else None


def page(base_url: str, path: str) -> str:
    with urlopen(f"{base_url}{path}", timeout=5) as response:
        return response.read().decode("utf-8")


def start_server(database_path: Path) -> tuple[subprocess.Popen[str], str]:
    port = free_port()
    base_url = f"http://localhost:{port}"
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
            "localhost",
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
    )

    for _ in range(100):
        if server.poll() is not None:
            details = server.stderr.read() if server.stderr else ""
            raise RuntimeError(f"FastAPI 服务启动失败：\n{details}")
        try:
            page(base_url, "/")
            return server, base_url
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    stop_server(server)
    raise RuntimeError("FastAPI 服务在 10 秒内未就绪")


def stop_server(server: subprocess.Popen[str]) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    if server.stderr:
        server.stderr.close()


def next_clip_id(result: dict[str, Any]) -> int | None:
    next_clip = result["next"]
    if isinstance(next_clip, dict):
        return next_clip["id"]
    return next_clip


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-smoke-", dir=ROOT) as temporary_dir:
        database_path = Path(temporary_dir) / "smoke.sqlite3"
        server, base_url = start_server(database_path)
        try:
            assert "Clipnest" in page(base_url, "/")
            assert "收件箱" in page(base_url, "/inbox")

            first_clip = request(
                base_url,
                "/api/clips",
                "POST",
                {
                    "url": "https://example.com/guides/sqlite",
                    "title": "待整理的网页",
                    "tags": ["待读"],
                    "send_to_inbox": True,
                },
            )
            second_clip = request(
                base_url,
                "/api/clips",
                "POST",
                {
                    "url": "https://docs.python.org/3/library/sqlite3.html",
                    "title": "待整理的文档",
                    "tags": ["Python"],
                    "send_to_inbox": True,
                },
            )
            text_clip = request(
                base_url,
                "/api/clips",
                "POST",
                {
                    "content": "保留一段稍后要归档的文字。",
                    "source_type": "text",
                    "title": "待整理的文字",
                    "send_to_inbox": True,
                },
            )
            outside_inbox = request(
                base_url,
                "/api/clips",
                "POST",
                {
                    "url": "https://example.org/finished",
                    "title": "直接保存",
                    "send_to_inbox": False,
                },
            )

            collection = request(
                base_url, "/api/collections", "POST", {"name": "整理后的资料"}
            )
            collection_id = collection["id"]
            inbox = request(base_url, "/api/inbox")
            assert inbox["count"] == 3
            assert {clip["id"] for clip in inbox["clips"]} == {
                first_clip["id"],
                second_clip["id"],
                text_clip["id"],
            }

            ordered_ids = [clip["id"] for clip in inbox["clips"]]
            for index, clip_id in enumerate(ordered_ids):
                is_first = index == 0
                updated_title = "SQLite 持久化指南" if is_first else f"已整理剪藏 {clip_id}"
                request(
                    base_url,
                    f"/api/clips/{clip_id}",
                    "PATCH",
                    {
                        "title": updated_title,
                        "tags": ["数据库", "整理完成"],
                        "notes": "已核对内容并归入收藏集。",
                        "collection_id": collection_id if is_first else None,
                    },
                )
                completed = request(
                    base_url, f"/api/clips/{clip_id}/complete", "POST", {}
                )
                expected_next = ordered_ids[index + 1] if index + 1 < len(ordered_ids) else None
                assert completed["count"] == len(ordered_ids) - index - 1
                assert next_clip_id(completed) == expected_next

            assert request(base_url, "/api/inbox")["count"] == 0
            assert outside_inbox["id"] not in {
                clip["id"] for clip in request(base_url, "/api/inbox")["clips"]
            }

            search_results = request(
                base_url, f"/api/clips?{urlencode({'q': '持久化指南'})}"
            )
            assert [clip["id"] for clip in search_results] == [first_clip["id"]]
            collection_clips = request(
                base_url, f"/api/clips?collection={collection_id}"
            )
            assert [clip["id"] for clip in collection_clips] == [first_clip["id"]]
            collection_list = request(base_url, "/api/collections")
            assert next(item for item in collection_list if item["id"] == collection_id)[
                "clip_count"
            ] == 1
        finally:
            stop_server(server)

        server, base_url = start_server(database_path)
        try:
            assert "收件箱" in page(base_url, "/inbox")
            assert request(base_url, "/api/inbox")["count"] == 0

            saved_clip = request(base_url, f"/api/clips/{first_clip['id']}")
            assert saved_clip["title"] == "SQLite 持久化指南"
            assert saved_clip["tags"] == ["数据库", "整理完成"]
            assert saved_clip["notes"] == "已核对内容并归入收藏集。"
            saved_collection_clips = request(
                base_url, f"/api/clips?collection={collection_id}"
            )
            assert [clip["id"] for clip in saved_collection_clips] == [first_clip["id"]]
            assert outside_inbox["id"] in {
                clip["id"] for clip in request(base_url, "/api/clips")
            }
        finally:
            stop_server(server)

    print("端到端冒烟检查通过")


if __name__ == "__main__":
    main()
