#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证批量网址剪藏接口。"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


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
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} 返回 HTTP {error.code}: {details}"
        ) from error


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
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "clipnest",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--db-path",
            str(database_path),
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
                request_json(base_url, "/api/clips")
                return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        details = stop_server(server)
        raise RuntimeError(f"ClipNest 服务在 30 秒内未就绪：\n{details}")
    except BaseException:
        stop_server(server)
        raise


def verify_bulk_capture(base_url: str) -> None:
    first_url = "https://example.test/bulk-first"
    second_url = "https://example.test/bulk-second"
    response = request_json(
        base_url,
        "/api/clips/bulk",
        method="POST",
        payload={
            "items": [
                {"url": first_url, "title": "批量标题甲"},
                {"url": second_url, "title": "批量标题乙"},
                {"url": first_url, "title": "重复项不应覆盖标题"},
                {"url": "not-a-url", "title": "无效网址"},
            ]
        },
    )

    results = response.get("results")
    assert isinstance(results, list) and len(results) == 4, (
        f"批量响应应包含 4 个 results，实际为 {results!r}"
    )
    statuses = [result.get("status") for result in results]
    assert statuses == ["created", "created", "duplicate", "invalid"], (
        f"结果状态不符合预期：{statuses!r}"
    )
    assert response.get("created_count") == 2, response
    assert response.get("duplicate_count") == 1, response
    assert response.get("invalid_count") == 1, response
    assert isinstance(results[0].get("clip"), dict), results[0]
    assert isinstance(results[1].get("clip"), dict), results[1]
    assert isinstance(results[2].get("clip"), dict), results[2]
    assert results[2]["clip"].get("url") == first_url, results[2]
    assert results[2]["clip"].get("id") == results[0]["clip"].get("id"), results
    assert results[3].get("error"), results[3]

    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list), f"GET /api/clips 响应不是列表：{clips!r}"
    counts = Counter(clip.get("url") for clip in clips)
    assert counts == Counter({first_url: 1, second_url: 1}), (
        f"列表中应只有两条不同网址记录，实际为 {counts!r}"
    )
    clips_by_url = {clip["url"]: clip for clip in clips}
    assert clips_by_url[first_url].get("title") == "批量标题甲", clips_by_url[first_url]
    assert clips_by_url[second_url].get("title") == "批量标题乙", clips_by_url[second_url]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-bulk-url-") as temp_dir:
        server, base_url = start_server(Path(temp_dir) / "smoke.sqlite3")
        try:
            verify_bulk_capture(base_url)
        finally:
            stop_server(server)
    print("批量网址冒烟检查通过：新增 2 条，重复 1 条，无效 1 条，数据库共 2 条。")


if __name__ == "__main__":
    main()
