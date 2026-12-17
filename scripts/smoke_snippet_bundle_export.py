#!/usr/bin/env python3
"""Exercise selected code-snippet ZIP export through a local HTTP server."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
TITLE = "Snippet bundle export smoke target"
CONTENT = 'def bundle_export_smoke():\n    return "SNIPPET_BUNDLE_EXPORT_INCLUDED"\n'
TAGS = ["snippetbundleexportsmoke"]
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
    if server.stderr is None or server.stderr.closed:
        return ""
    details = server.stderr.read()
    if not server.stderr.closed:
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
                status, _, _ = request(base_url, "/api/clips")
                if status == 200:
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


def request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    expected_status: int = 200,
) -> tuple[int, dict[str, str], bytes]:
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
            status = response.status
            headers = dict(response.headers.items())
            content = response.read()
    except HTTPError as error:
        status = error.code
        headers = dict(error.headers.items())
        content = error.read()
    if status != expected_status:
        raise AssertionError(
            f"{method} {path} returned HTTP {status}, expected {expected_status}: "
            f"{content.decode('utf-8', errors='replace')}"
        )
    return status, headers, content


def run_smoke() -> None:
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-bundle-export-", dir=temporary_root
    ) as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            _, _, page = request(base_url, "/")
            page_text = page.decode("utf-8")
            assert "下载已选代码 ZIP" in page_text, "ZIP export action is missing"

            _, _, created_body = request(
                base_url,
                "/api/clips",
                method="POST",
                expected_status=201,
                payload={
                    "title": TITLE,
                    "source_type": "code",
                    "content": CONTENT,
                    "language": "python",
                    "tags": TAGS,
                },
            )
            clip = json.loads(created_body)
            assert clip["title"] == TITLE, clip
            assert clip["source_type"] == "code", clip
            assert clip["content"] == CONTENT, clip
            assert clip["language"] == "python", clip
            assert clip["tags"] == TAGS, clip

            _, headers, zip_body = request(
                base_url,
                "/api/bundle-export/download",
                method="POST",
                payload={"clip_ids": [clip["id"]], "format": "zip"},
            )
            assert headers.get("content-type") == "application/zip", headers
            assert "attachment" in headers.get("content-disposition", ""), headers

            with zipfile.ZipFile(BytesIO(zip_body)) as archive:
                assert archive.testzip() is None
                names = set(archive.namelist())
                assert "索引.md" in names, names
                assert "索引.json" in names, names
                records = json.loads(archive.read("索引.json").decode("utf-8"))[
                    "收藏内容"
                ]
                assert len(records) == 1, records
                record = records[0]
                code_filename = record["代码文件"]
                assert isinstance(code_filename, str) and code_filename, record
                assert names == {"索引.md", "索引.json", code_filename}, names
                assert record["标题"] == TITLE, record
                assert record["标签"] == TAGS, record
                assert record["语言"] == "python", record
                assert code_filename.startswith("代码/"), code_filename
                assert code_filename.endswith(f"-{clip['id']}.py"), code_filename
                assert archive.read(code_filename).decode("utf-8") == CONTENT
                markdown_index = archive.read("索引.md").decode("utf-8")
                assert TITLE in markdown_index, markdown_index
                assert "标签：" + "、".join(TAGS) in markdown_index, markdown_index
                assert code_filename in markdown_index, markdown_index

            _, _, empty_body = request(
                base_url,
                "/api/bundle-export/download",
                method="POST",
                expected_status=422,
                payload={"clip_ids": [], "format": "zip"},
            )
            empty_error = json.loads(empty_body)
            assert empty_error.get("detail") == "请至少选择一条收藏内容", empty_error
        finally:
            server_details = stop_server(server)
            if server.returncode not in (0, -signal.SIGINT):
                raise RuntimeError(
                    f"ClipNest server exited with {server.returncode}:\n{server_details}"
                )


def main() -> None:
    run_smoke()
    print("PASS: real HTTP selected-code ZIP export")


if __name__ == "__main__":
    main()
