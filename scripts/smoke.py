#!/usr/bin/env python3
"""通过真实 FastAPI 进程与 SQLite 验证剪藏、收件箱和收藏集。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/article":
            self.send_error(404)
            return
        document = (
            "<!doctype html><html><head>"
            "<title>Clipnest 本地验证文章</title>"
            '<meta name="description" content="用于验证快速剪藏网页预览。">'
            "</head><body>本地网页正文</body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(document)))
        self.end_headers()
        self.wfile.write(document)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def start_fixture_server() -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    fixture = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    host, port = fixture.server_address
    return fixture, thread, f"http://{host}:{port}/article"


def stop_fixture_server(
    fixture: ThreadingHTTPServer, thread: threading.Thread
) -> None:
    fixture.shutdown()
    fixture.server_close()
    thread.join(timeout=5)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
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
    with urlopen(req, timeout=15) as response:
        result = response.read()
        return json.loads(result) if result else None


def page(base_url: str, path: str) -> str:
    with urlopen(f"{base_url}{path}", timeout=15) as response:
        return response.read().decode("utf-8")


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
    )

    for _ in range(300):
        if server.poll() is not None:
            details = stop_server(server)
            raise RuntimeError(f"FastAPI 服务启动失败：\n{details}")
        try:
            page(base_url, "/")
            return server, base_url
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    details = stop_server(server)
    raise RuntimeError(f"FastAPI 服务在 30 秒内未就绪：\n{details}")


def stop_server(server: subprocess.Popen[str]) -> str:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    details = server.stderr.read() if server.stderr else ""
    if server.stderr:
        server.stderr.close()
    return details


def next_clip_id(result: dict[str, Any]) -> int | None:
    next_clip = result["next"]
    if isinstance(next_clip, dict):
        return next_clip["id"]
    return next_clip


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-smoke-", dir=ROOT) as temporary_dir:
        database_path = Path(temporary_dir) / "smoke.sqlite3"
        fixture, fixture_thread, fixture_url = start_fixture_server()
        try:
            server, base_url = start_server(database_path)
            try:
                assert "Clipnest" in page(base_url, "/")
                assert "快速剪藏" in page(base_url, "/quick-capture")
                assert "收件箱" in page(base_url, "/inbox")

                preview = request(
                    base_url, "/api/quick-capture/preview", "POST", {"url": fixture_url}
                )
                assert preview["fetched"] is True
                assert preview["title"] == "Clipnest 本地验证文章"
                assert preview["source_domain"] == "127.0.0.1"
                assert preview["description"] == "用于验证快速剪藏网页预览。"

                web_result = request(
                    base_url,
                    "/api/quick-capture",
                    "POST",
                    {
                        "url": fixture_url,
                        "title": preview["title"],
                        "description": preview["description"],
                        "notes": "稍后阅读并归档。",
                    },
                )
                first_clip = web_result["clip"]
                assert web_result["redirect"]
                assert first_clip["title"] == preview["title"]
                assert first_clip["source_domain"] == preview["source_domain"]
                assert first_clip["notes"] == "稍后阅读并归档。"
                assert first_clip["in_inbox"] is True

                text_result = request(
                    base_url,
                    "/api/quick-capture",
                    "POST",
                    {"text": "保留一段稍后要归档的文字。", "notes": "回头整理引用。"},
                )
                text_clip = text_result["clip"]
                assert text_result["redirect"]
                assert text_clip["content"] == "保留一段稍后要归档的文字。"
                assert text_clip["notes"] == "回头整理引用。"
                assert text_clip["source_type"] == "text"
                assert text_clip["in_inbox"] is True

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
        finally:
            stop_fixture_server(fixture, fixture_thread)

    print("端到端冒烟检查通过")


if __name__ == "__main__":
    main()
