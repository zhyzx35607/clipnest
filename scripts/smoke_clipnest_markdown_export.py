#!/usr/bin/env python3
"""Run the selected-clip Markdown export smoke test through ClipNest's CLI."""

from __future__ import annotations

import os
import socket
import sys
import tempfile
import time
from pathlib import Path
from subprocess import DEVNULL, PIPE, Popen
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from smoke_clip_collection_export import run_browser_smoke
from smoke_code_snippet_preview import stop_server


ROOT = Path(__file__).resolve().parents[1]
SERVER_START_TIMEOUT_SECONDS = 30


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def start_official_app(database_path: Path) -> tuple[Popen[str], str]:
    """Start the same application entry point users run from the command line."""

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
    server = Popen(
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
        stdout=DEVNULL,
        stderr=PIPE,
        text=True,
        encoding="utf-8",
    )
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                details = stop_server(server)
                raise RuntimeError(
                    "ClipNest CLI exited before becoming ready "
                    f"(status {server.returncode})\n{details}"
                )
            try:
                with urlopen(f"{base_url}/api/clips", timeout=2) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        details = stop_server(server)
        raise RuntimeError(
            "ClipNest CLI did not become ready within "
            f"{SERVER_START_TIMEOUT_SECONDS} seconds\n{details}"
        )
    except BaseException:
        stop_server(server)
        raise


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-markdown-export-") as directory:
        workspace = Path(directory)
        database_path = workspace / "clipnest.sqlite3"
        download_path = workspace / "selected-clips.md"
        server, base_url = start_official_app(database_path)
        try:
            clip_count = run_browser_smoke(base_url, download_path)
        finally:
            stop_server(server)

    print(
        "Selected-clip Markdown export smoke passed through `python -m clipnest`: "
        f"{clip_count} clips created, the selected Markdown file was verified, "
        "and an empty selection made no export request."
    )


if __name__ == "__main__":
    main()
