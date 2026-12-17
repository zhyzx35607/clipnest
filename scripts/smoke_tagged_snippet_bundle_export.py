#!/usr/bin/env python3
"""Exercise multi-tag snippet filtering and Markdown bundle export end to end."""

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

TAG_A = "smoketagalpha"
TAG_B = "smoketagbeta"
MISSING_TAG = "smoketagnomatch"
OTHER_TAG = "smoketagother"
TARGET_TITLE = "Tagged snippet bundle target"
TARGET_CONTENT = (
    "def tagged_bundle_smoke():\n"
    '    return "TAGGED_BUNDLE_SMOKE_INCLUDED"\n'
)
A_ONLY_TITLE = "Tagged snippet alpha only"
B_ONLY_TITLE = "Tagged snippet beta only"
UNRELATED_TITLE = "Tagged snippet unrelated"
NON_CODE_TITLE = "Tagged non-code both tags"
SERVER_START_TIMEOUT_SECONDS = 30


def reserve_port() -> int:
    """Reserve an ephemeral local port for the smoke-test server."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[str]) -> str:
    """Stop a uvicorn child and return anything it wrote to stderr."""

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
    """Start ClipNest on a random loopback port and wait for its HTTP endpoint."""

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
    """Make one real HTTP request and assert its status code."""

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
        if error.code != expected_status:
            raise AssertionError(
                f"{method} {path} returned HTTP {error.code}: {details}"
            ) from error
        content = details.encode("utf-8")
        status = error.code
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
    tags: list[str],
    source_type: str = "code",
    language: str | None = "python",
) -> dict[str, Any]:
    """Create a clip through the HTTP API and validate its persisted fields."""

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
            "tags": tags,
        },
    )
    assert isinstance(created, dict), created
    assert created["title"] == title, created
    assert created["content"] == content, created
    assert created["source_type"] == source_type, created
    assert created["tags"] == tags, created
    if source_type == "code":
        assert created["language"] == language, created
    return created


def run_export(
    database_path: Path, tags: list[str], output_path: Path
) -> str:
    """Run the real ``python -m clipnest export-snippets`` entry point."""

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
            *tags,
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


def assert_target_markdown(markdown: str) -> None:
    """Check the exported target's heading, metadata, and fenced source code."""

    assert markdown.startswith("# 收藏内容导出\n"), markdown
    heading = f"## 1. {TARGET_TITLE}"
    assert heading in markdown, markdown
    assert "- 类型：代码片段" in markdown, markdown
    assert f"- 标签：{TAG_A}、{TAG_B}" in markdown, markdown
    assert "- 语言：python" in markdown, markdown
    section_start = markdown.index(heading)
    section = markdown[section_start:]
    code_blocks = re.finditer(r"(?ms)^(`{3,})python\n(.*?)\n\1$", section)
    assert any(
        match.group(2) == TARGET_CONTENT.rstrip("\n") for match in code_blocks
    ), section
    assert TARGET_TITLE in markdown
    assert A_ONLY_TITLE not in markdown, markdown
    assert B_ONLY_TITLE not in markdown, markdown
    assert UNRELATED_TITLE not in markdown, markdown
    assert NON_CODE_TITLE not in markdown, markdown


def run_smoke() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-tagged-bundle-") as directory:
        directory_path = Path(directory)
        database_path = directory_path / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            target = create_clip(
                base_url,
                title=TARGET_TITLE,
                content=TARGET_CONTENT,
                tags=[TAG_A, TAG_B],
            )
            alpha_only = create_clip(
                base_url,
                title=A_ONLY_TITLE,
                content='print("ALPHA_ONLY_SHOULD_BE_EXCLUDED")\n',
                tags=[TAG_A],
            )
            beta_only = create_clip(
                base_url,
                title=B_ONLY_TITLE,
                content='print("BETA_ONLY_SHOULD_BE_EXCLUDED")\n',
                tags=[TAG_B],
            )
            unrelated = create_clip(
                base_url,
                title=UNRELATED_TITLE,
                content='print("UNRELATED_SHOULD_BE_EXCLUDED")\n',
                tags=[OTHER_TAG],
            )
            non_code = create_clip(
                base_url,
                title=NON_CODE_TITLE,
                content="plain text should not be exported as a snippet",
                tags=[TAG_A, TAG_B],
                source_type="text",
                language=None,
            )

            and_results = request_json(
                base_url,
                f"/api/clips?{urlencode([('tags', TAG_A), ('tags', TAG_B)])}",
            )
            assert isinstance(and_results, list), and_results
            and_ids = {clip["id"] for clip in and_results}
            assert and_ids == {
                target["id"],
                non_code["id"],
            }, and_results
            assert alpha_only["id"] not in and_ids
            assert beta_only["id"] not in and_ids
            assert unrelated["id"] not in and_ids
            code_ids = [
                clip["id"]
                for clip in and_results
                if clip["source_type"] == "code"
            ]
            assert code_ids == [target["id"]], code_ids

            web_markdown = request_bytes(
                base_url,
                "/api/bundle-export/download",
                method="POST",
                payload={
                    "tags": [TAG_A, TAG_B],
                    "template_ids": [],
                    "format": "markdown",
                },
            ).decode("utf-8")
            assert_target_markdown(web_markdown)

            markdown_path = directory_path / "matching-snippets.md"
            cli_stdout = run_export(
                database_path, [TAG_A, TAG_B], markdown_path
            )
            assert "已将 1 条" in cli_stdout, cli_stdout
            assert "（AND）" in cli_stdout, cli_stdout
            cli_markdown = markdown_path.read_text(encoding="utf-8")
            assert_target_markdown(cli_markdown)
            assert cli_markdown == web_markdown, (
                "CLI and HTTP Markdown exports differ:\n"
                f"CLI:\n{cli_markdown}\nHTTP:\n{web_markdown}"
            )

            empty_query = f"/api/clips?{urlencode({'tags': f'{TAG_A},{MISSING_TAG}'})}"
            assert request_json(base_url, empty_query) == []
            empty_api_download = request_bytes(
                base_url,
                "/api/bundle-export/download",
                method="POST",
                payload={
                    "tags": [TAG_A, MISSING_TAG],
                    "format": "markdown",
                },
                expected_status=422,
            ).decode("utf-8")
            assert "没有找到符合所选标签的代码片段" in empty_api_download
            empty_path = directory_path / "empty-snippets.md"
            empty_stdout = run_export(
                database_path, [MISSING_TAG, TAG_B], empty_path
            )
            assert "未找到同时带有标签" in empty_stdout, empty_stdout
            empty_markdown = empty_path.read_text(encoding="utf-8")
            assert MISSING_TAG in empty_markdown, empty_markdown
            assert "没有找到同时带有标签" in empty_markdown, empty_markdown
            assert TARGET_TITLE not in empty_markdown, empty_markdown
        finally:
            details = stop_server(server)
            if details.strip():
                print(f"ClipNest server output:\n{details}", file=sys.stderr)


def main() -> None:
    run_smoke()
    print("PASS: tagged snippet AND filtering and Markdown bundle export")


if __name__ == "__main__":
    main()
