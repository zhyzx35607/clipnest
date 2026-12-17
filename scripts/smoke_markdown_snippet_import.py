#!/usr/bin/env python3
"""Smoke-test Markdown code-snippet import through the CLI and live API."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
TITLE = "Markdown import smoke target"
LANGUAGE = "python"
CONTENT = (
    'def markdown_import_smoke():\n'
    '    return "MARKDOWN_SNIPPET_IMPORT_SMOKE_CONTENT"\n'
)
NO_IMPORT_MESSAGE = "未识别到可导入的 Markdown 代码片段"
SERVER_START_TIMEOUT_SECONDS = 30


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[str]) -> str:
    if server.poll() is None:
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


def start_server(
    database_path: Path, environment: dict[str, str]
) -> tuple[subprocess.Popen[str], str]:
    port = reserve_port()
    base_url = f"http://127.0.0.1:{port}"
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
        env={**environment, "CLIPNEST_DB_PATH": str(database_path)},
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


def request_clips(base_url: str, query: str) -> list[dict[str, object]]:
    path = f"/api/clips?{urlencode({'q': query})}"
    try:
        with urlopen(f"{base_url}{path}", timeout=15) as response:
            clips = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"GET {path} returned HTTP {error.code}: {details}"
        ) from error
    assert isinstance(clips, list), f"GET {path} should return a list: {clips!r}"
    return clips


def assert_imported_clip(base_url: str) -> None:
    clips = request_clips(base_url, TITLE)
    matching = [clip for clip in clips if clip.get("source_type") == "code"]
    assert len(matching) == 1, f"expected one matching code clip, got {clips!r}"
    clip = matching[0]
    assert clip.get("title") == TITLE, clip
    assert clip.get("language") == LANGUAGE, clip
    assert clip.get("content") == CONTENT, clip


def run_cli_import(
    markdown_path: Path, database_path: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "clipnest",
            "import-markdown",
            str(markdown_path),
            "--db-path",
            str(database_path),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


def assert_no_import(
    markdown_path: Path, database_path: Path, environment: dict[str, str]
) -> None:
    result = run_cli_import(markdown_path, database_path, environment)
    assert result.returncode == 0, (
        f"CLI rejected {markdown_path.name}:\n{result.stdout}{result.stderr}"
    )
    assert NO_IMPORT_MESSAGE in result.stdout, (
        f"CLI should clearly report no import for {markdown_path.name}: "
        f"{result.stdout!r}"
    )


def run_smoke() -> None:
    temporary_root = Path(
        os.environ.get("TMPDIR", tempfile.gettempdir())
    ).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(temporary_root)
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["PYTHONDONTWRITEBYTECODE"] = "1"

    with tempfile.TemporaryDirectory(
        prefix="clipnest-markdown-import-", dir=temporary_root
    ) as directory:
        temporary_path = Path(directory)
        database_path = temporary_path / "clipnest.sqlite3"
        markdown_path = temporary_path / "snippets.md"
        markdown_path.write_text(
            "# 代码片段导入烟测\n\n"
            f"## {TITLE}\n\n"
            f"- 语言：{LANGUAGE}\n\n"
            f"```{LANGUAGE}\n{CONTENT}```\n",
            encoding="utf-8",
        )

        imported = run_cli_import(markdown_path, database_path, environment)
        assert imported.returncode == 0, (
            f"Markdown import CLI failed:\n{imported.stdout}{imported.stderr}"
        )
        assert "已导入 1 条代码片段" in imported.stdout, imported.stdout

        empty_path = temporary_path / "empty.md"
        empty_path.write_text("", encoding="utf-8")
        assert_no_import(empty_path, database_path, environment)

        no_fences_path = temporary_path / "no-code-fences.md"
        no_fences_path.write_text(
            "# 普通 Markdown\n\nThis document contains no fenced code blocks.\n",
            encoding="utf-8",
        )
        assert_no_import(no_fences_path, database_path, environment)

        server, base_url = start_server(database_path, environment)
        try:
            assert_imported_clip(base_url)
        finally:
            details = stop_server(server)
            if details.strip():
                print(details, file=sys.stderr)


def main() -> None:
    run_smoke()
    print("Markdown snippet CLI import and API verification passed")


if __name__ == "__main__":
    main()
