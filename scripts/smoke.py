#!/usr/bin/env python3
"""用真实 FastAPI 服务和临时 SQLite 数据库检查收藏流程。"""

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
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("localhost", 0))
        return listener.getsockname()[1]


def request(base_url: str, path: str, method: str = "GET", body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urlopen(req, timeout=5) as response:
        result = response.read()
        return json.loads(result) if result else None


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-smoke-", dir=ROOT) as temporary_dir:
        port = free_port()
        base_url = f"http://localhost:{port}"
        environment = os.environ.copy()
        source_path = str(ROOT / "src")
        environment["PYTHONPATH"] = os.pathsep.join(
            part for part in (source_path, environment.get("PYTHONPATH", "")) if part
        )
        environment["CLIPNEST_DB_PATH"] = str(Path(temporary_dir) / "smoke.sqlite3")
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
        try:
            for _ in range(100):
                if server.poll() is not None:
                    details = server.stderr.read() if server.stderr else ""
                    raise RuntimeError(f"FastAPI 服务启动失败：\n{details}")
                try:
                    request(base_url, "/api/collections")
                    break
                except HTTPError as error:
                    body = error.read().decode("utf-8", errors="replace")
                    raise RuntimeError(
                        f"FastAPI 健康检查返回 HTTP {error.code}：{body}"
                    ) from error
                except (URLError, TimeoutError, ConnectionError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("FastAPI 服务在 10 秒内未就绪")

            with urlopen(base_url, timeout=5) as response:
                home_html = response.read().decode("utf-8")
            assert "Clipnest" in home_html

            first_clip = request(
                base_url,
                "/api/clips",
                "POST",
                {
                    "url": "https://example.com/guides/sqlite",
                    "title": "SQLite 指南",
                    "tags": ["数据库", "指南"],
                },
            )
            second_clip = request(
                base_url,
                "/api/clips",
                "POST",
                {
                    "url": "https://docs.python.org/3/library/sqlite3.html",
                    "title": "Python sqlite3 文档",
                    "tags": ["数据库", "Python"],
                },
            )
            first_collection = request(
                base_url, "/api/collections", "POST", {"name": "待读"}
            )
            second_collection = request(
                base_url, "/api/collections", "POST", {"name": "开发资料"}
            )
            first_id = first_clip["id"]
            second_id = second_clip["id"]
            first_collection_id = first_collection["id"]
            second_collection_id = second_collection["id"]

            request(
                base_url,
                f"/api/collections/{first_collection_id}/clips/{first_id}",
                "PUT",
            )
            request(
                base_url,
                f"/api/collections/{first_collection_id}/clips/{second_id}",
                "PUT",
            )
            request(
                base_url,
                f"/api/collections/{second_collection_id}/clips/{second_id}",
                "PUT",
            )

            collection_clips = request(
                base_url, f"/api/clips?collection={first_collection_id}"
            )
            assert {clip["id"] for clip in collection_clips} == {first_id, second_id}
            tag_clips = request(base_url, "/api/clips?tag=Python")
            assert [clip["id"] for clip in tag_clips] == [second_id]
            source_clips = request(base_url, "/api/clips?source=example.com")
            assert [clip["id"] for clip in source_clips] == [first_id]
            initial_counts = request(base_url, "/api/collections")
            assert next(
                item for item in initial_counts if item["id"] == first_collection_id
            )["clip_count"] == 2
            assert next(
                item for item in initial_counts if item["id"] == second_collection_id
            )["clip_count"] == 1

            renamed = request(
                base_url,
                f"/api/collections/{first_collection_id}",
                "PATCH",
                {"name": "本周待读"},
            )
            assert renamed["name"] == "本周待读"
            detail = request(base_url, f"/api/clips/{source_clips[0]['id']}")
            assert detail["title"] == "SQLite 指南"
            assert detail["url"] == "https://example.com/guides/sqlite"

            request(
                base_url,
                f"/api/collections/{first_collection_id}/clips/{first_id}",
                "DELETE",
            )
            remaining = request(
                base_url, f"/api/clips?collection={first_collection_id}"
            )
            assert [clip["id"] for clip in remaining] == [second_id]
            counts = request(base_url, "/api/collections")
            assert next(item for item in counts if item["id"] == first_collection_id)[
                "clip_count"
            ] == 1

            request(
                base_url, f"/api/collections/{second_collection_id}", "DELETE"
            )
            remaining_collections = request(base_url, "/api/collections")
            assert all(item["id"] != second_collection_id for item in remaining_collections)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
            if server.stderr:
                server.stderr.close()

    print("端到端冒烟检查通过")


if __name__ == "__main__":
    main()
