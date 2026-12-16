#!/usr/bin/env python3
"""Exercise tagged snippet export delivery through the real app and CLI."""

from __future__ import annotations

import json
import os
import re
import signal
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

TAG = "恢复交付 # smoke"
MISSING_TAG = "恢复交付 # no-match"
FIRST_TITLE = "恢复片段 #1 `first`"
SECOND_TITLE = "恢复片段 #2 [second]"
FIRST_CONTENT = 'print("first π")\nquote = "A & B"\n'
SECOND_CONTENT = 'def second():\n    return "literal ``` fence + 雪"\n'
NEAR_MATCH_TITLE = "恢复片段 near-match"
NON_CODE_TITLE = "恢复片段 non-code match"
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


def request_bytes(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    expected_status: int = 200,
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
            content = response.read()
            status = response.status
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} returned HTTP {error.code}: {details}"
        ) from error
    assert status == expected_status, (
        f"{method} {path} returned HTTP {status}, expected {expected_status}"
    )
    return content


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    expected_status: int = 200,
) -> Any:
    content = request_bytes(
        base_url,
        path,
        method=method,
        payload=payload,
        expected_status=expected_status,
    )
    return json.loads(content) if content else None


def create_clip(
    base_url: str,
    *,
    title: str,
    content: str,
    tag: str,
    source_type: str = "code",
    language: str | None = "python",
) -> dict[str, Any]:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        expected_status=201,
        payload={
            "title": title,
            "source_type": source_type,
            "content": content,
            "language": language,
            "tags": [tag],
        },
    )
    assert isinstance(created, dict), created
    assert created["title"] == title, created
    assert created["content"] == content, created
    assert created["source_type"] == source_type, created
    assert created["tags"] == [tag], created
    if source_type == "code":
        assert created["language"] == language, created
    return created


def run_export(database_path: Path, tag: str, output_path: Path) -> str:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part
        for part in (str(ROOT / "src"), environment.get("PYTHONPATH", ""))
        if part
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "clipnest",
            "export-snippets",
            tag,
            "--output",
            str(output_path),
            "--db-path",
            str(database_path),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, (
        f"snippet export exited {result.returncode}: {result.stderr}"
    )
    assert output_path.is_file(), f"CLI did not write {output_path}"
    return result.stdout


def assert_snippet_section(
    markdown: str,
    *,
    number: int,
    title: str,
    content: str,
) -> None:
    escaped_title = title.replace("`", r"\`").replace("#", r"\#").replace(
        "[", r"\["
    ).replace("]", r"\]")
    heading = f"## {number}. {escaped_title}"
    start = markdown.index(heading)
    next_heading = markdown.find("\n## ", start + len(heading))
    section = markdown[start:] if next_heading < 0 else markdown[start:next_heading]
    escaped_tag = TAG.replace("#", r"\#")
    assert f"- 标签：{escaped_tag}" in section, section
    assert "- 语言：python" in section, section

    blocks = re.finditer(r"(?ms)^(`{3,})([^\n`]*)\n(.*?)\n\1$", section)
    assert any(
        match.group(2) == "python" and match.group(3) == content.rstrip("\n")
        for match in blocks
    ), section


def run_smoke() -> None:
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-delivery-", dir=temporary_root
    ) as directory:
        directory_path = Path(directory)
        database_path = directory_path / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            first = create_clip(
                base_url,
                title=FIRST_TITLE,
                content=FIRST_CONTENT,
                tag=TAG,
            )
            second = create_clip(
                base_url,
                title=SECOND_TITLE,
                content=SECOND_CONTENT,
                tag=TAG,
            )
            near_match = create_clip(
                base_url,
                title=NEAR_MATCH_TITLE,
                content='print("near match")\n',
                tag=f"{TAG}-extra",
            )
            non_code = create_clip(
                base_url,
                title=NON_CODE_TITLE,
                content="ordinary text, not source code",
                tag=TAG,
                source_type="text",
                language=None,
            )

            expected_query_ids = [non_code["id"], second["id"], first["id"]]
            tag_query = f"/api/clips?{urlencode({'tag': TAG})}"
            query_results = request_json(base_url, tag_query)
            assert [clip["id"] for clip in query_results] == expected_query_ids, (
                query_results
            )
            repeated_query = request_json(base_url, tag_query)
            assert [clip["id"] for clip in repeated_query] == expected_query_ids, (
                repeated_query
            )
            assert near_match["id"] not in expected_query_ids

            web_markdown = request_bytes(
                base_url,
                "/api/bundle-export/download",
                method="POST",
                payload={
                    "clip_ids": [second["id"], first["id"]],
                    "template_ids": [],
                    "format": "markdown",
                },
            ).decode("utf-8")

            markdown_path = directory_path / "matching-snippets.md"
            cli_stdout = run_export(database_path, TAG, markdown_path)
            assert "已将 2 条" in cli_stdout, cli_stdout
            markdown = markdown_path.read_text(encoding="utf-8")
            assert web_markdown == markdown, web_markdown
            assert_snippet_section(
                markdown,
                number=1,
                title=SECOND_TITLE,
                content=SECOND_CONTENT,
            )
            assert_snippet_section(
                markdown,
                number=2,
                title=FIRST_TITLE,
                content=FIRST_CONTENT,
            )
            assert markdown.index("## 1.") < markdown.index("## 2."), markdown
            assert NON_CODE_TITLE not in markdown, markdown
            assert NEAR_MATCH_TITLE not in markdown, markdown
            assert "literal ``` fence + 雪" in markdown, markdown

            repeated_path = directory_path / "matching-snippets-repeat.md"
            run_export(database_path, TAG, repeated_path)
            assert repeated_path.read_text(encoding="utf-8") == markdown

            empty_query = f"/api/clips?{urlencode({'tag': MISSING_TAG})}"
            empty_results = request_json(base_url, empty_query)
            assert empty_results == [], empty_results
            empty_path = directory_path / "empty-snippets.md"
            empty_stdout = run_export(database_path, MISSING_TAG, empty_path)
            assert "未找到带有标签" in empty_stdout, empty_stdout
            empty_markdown = empty_path.read_text(encoding="utf-8")
            assert MISSING_TAG in empty_markdown, empty_markdown
            assert "没有找到带有此标签的代码片段" in empty_markdown, (
                empty_markdown
            )
            assert FIRST_TITLE not in empty_markdown, empty_markdown
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)


def main() -> None:
    run_smoke()
    print("PASS: snippet delivery recovery and Markdown export")


if __name__ == "__main__":
    main()
