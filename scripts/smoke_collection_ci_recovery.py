#!/usr/bin/env python3
"""Exercise collection persistence, combined filtering, and bookmark export."""

from __future__ import annotations

import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SEARCH_MARKER = "ci-recovery-smoke-8741"
COLLECTION_NAME = "CI Recovery Smoke"
EXPECTED_BOOKMARKS = {
    "https://docs.example.test/recovery-target": "Recovery Smoke Target",
    "https://docs.example.test/recovery-tag-only": "Recovery Tag Only",
    "https://docs.example.test/recovery-keyword-only": "Recovery Keyword Only",
}


class BookmarkDocumentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.folder_names: list[str] = []
        self.bookmarks: list[tuple[str, str]] = []
        self._in_heading = False
        self._heading_parts: list[str] = []
        self._in_anchor = False
        self._anchor_href = ""
        self._anchor_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "h3":
            self._in_heading = True
            self._heading_parts = []
        elif tag.lower() == "a":
            self._in_anchor = True
            self._anchor_href = dict(attrs).get("href") or ""
            self._anchor_parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "h3" and self._in_heading:
            self.folder_names.append("".join(self._heading_parts).strip())
            self._in_heading = False
        elif tag.lower() == "a" and self._in_anchor:
            title = "".join(self._anchor_parts).strip()
            self.bookmarks.append((self._anchor_href, title))
            self._in_anchor = False

    def handle_data(self, data: str) -> None:
        if self._in_heading:
            self._heading_parts.append(data)
        if self._in_anchor:
            self._anchor_parts.append(data)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def http_request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=10) as response:
            headers = {name.lower(): value for name, value in response.headers.items()}
            return response.status, headers, response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{method} {path} returned HTTP {error.code}: {details}") from error


def expect_json(
    base_url: str,
    path: str,
    expected_status: int,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, str]]:
    status, headers, body = http_request(base_url, path, method=method, payload=payload)
    assert status == expected_status, f"{method} {path} returned HTTP {status}"
    return json.loads(body.decode("utf-8")), headers


def stop_server(server: subprocess.Popen[str]) -> tuple[int, str]:
    if server.poll() is None:
        server.send_signal(signal.SIGINT)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    details = server.stderr.read() if server.stderr is not None else ""
    if server.stderr is not None:
        server.stderr.close()
    return int(server.returncode), details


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
            "--db-path",
            str(database_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if server.poll() is not None:
            exit_code, details = stop_server(server)
            raise RuntimeError(
                f"ClipNest exited during startup with code {exit_code}:\n{details}"
            )
        try:
            with urlopen(f"{base_url}/", timeout=1) as response:
                if response.status == 200:
                    return server, base_url
        except (HTTPError, URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)

    exit_code, details = stop_server(server)
    raise RuntimeError(
        "ClipNest did not become ready within 30 seconds "
        f"(exit code {exit_code}):\n{details}"
    )


def assert_collection_persisted(database_path: Path) -> None:
    with sqlite3.connect(database_path) as connection:
        collection_count = connection.execute(
            "SELECT COUNT(*) FROM collections"
        ).fetchone()[0]
        clip_count = connection.execute("SELECT COUNT(*) FROM clips").fetchone()[0]
        membership_count = connection.execute(
            "SELECT COUNT(*) FROM clip_collections"
        ).fetchone()[0]
    assert collection_count == 1, f"expected one collection, found {collection_count}"
    assert clip_count == 3, f"expected three persisted clips, found {clip_count}"
    assert membership_count == 3, f"expected three collection clips, found {membership_count}"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-collection-recovery-") as temp_dir:
        temp_path = Path(temp_dir)
        database_path = temp_path / "clipnest.sqlite3"
        export_path = temp_path / "collection-bookmarks.html"
        assert not database_path.exists(), "smoke database must start empty"

        server: subprocess.Popen[str] | None = None
        try:
            server, base_url = start_server(database_path)
            status, _, _ = http_request(base_url, "/")
            assert status == 200, f"home page returned HTTP {status}"

            collection, _ = expect_json(
                base_url,
                "/api/collections",
                201,
                method="POST",
                payload={"name": COLLECTION_NAME},
            )
            collection_id = collection["id"]
            clip_ids: dict[str, int] = {}
            clip_payloads = (
                {
                    "key": "target",
                    "title": EXPECTED_BOOKMARKS[
                        "https://docs.example.test/recovery-target"
                    ],
                    "url": "https://docs.example.test/recovery-target",
                    "tags": ["recovery", "ci"],
                    "content": f"Unique searchable marker: {SEARCH_MARKER}",
                },
                {
                    "key": "tag_only",
                    "title": EXPECTED_BOOKMARKS[
                        "https://docs.example.test/recovery-tag-only"
                    ],
                    "url": "https://docs.example.test/recovery-tag-only",
                    "tags": ["recovery"],
                    "content": "This record matches the tag only.",
                },
                {
                    "key": "keyword_only",
                    "title": EXPECTED_BOOKMARKS[
                        "https://docs.example.test/recovery-keyword-only"
                    ],
                    "url": "https://docs.example.test/recovery-keyword-only",
                    "tags": ["other"],
                    "content": f"This record matches {SEARCH_MARKER} only.",
                },
            )
            for clip_payload in clip_payloads:
                payload = {key: value for key, value in clip_payload.items() if key != "key"}
                payload.update({"source_type": "link", "collection_id": collection_id})
                clip, _ = expect_json(
                    base_url,
                    "/api/clips",
                    201,
                    method="POST",
                    payload=payload,
                )
                clip_ids[clip_payload["key"]] = clip["id"]

            initial_clips, _ = expect_json(base_url, "/api/clips", 200)
            assert len(initial_clips) == 3, f"expected three clips before restart, found {len(initial_clips)}"

            exit_code, details = stop_server(server)
            server = None
            assert exit_code == 0, f"ClipNest exited with code {exit_code}:\n{details}"

            server, base_url = start_server(database_path)
            restored_clips, _ = expect_json(base_url, "/api/clips", 200)
            assert len(restored_clips) == 3, f"expected three clips after restart, found {len(restored_clips)}"

            query = urlencode({"tag": "recovery", "q": SEARCH_MARKER})
            filtered_clips, _ = expect_json(
                base_url, f"/api/clips?{query}", 200
            )
            assert [clip["id"] for clip in filtered_clips] == [clip_ids["target"]], (
                "combined tag and keyword filter should return only the matching clip; "
                f"got {[clip['id'] for clip in filtered_clips]}"
            )
            assert filtered_clips[0]["tags"] == ["ci", "recovery"]
            assert "content" in filtered_clips[0]["match_sources"]

            export_status, export_headers, export_body = http_request(
                base_url,
                f"/api/collections/{collection_id}/bookmarks.html",
            )
            assert export_status == 200, f"bookmark export returned HTTP {export_status}"
            assert export_headers.get("x-clipnest-invalid-url-count") == "0"
            assert export_headers.get("content-type", "").startswith("text/html")
            export_path.write_bytes(export_body)

            html = export_path.read_text(encoding="utf-8")
            parsed = BookmarkDocumentParser()
            parsed.feed(html)
            assert COLLECTION_NAME in parsed.folder_names, (
                f"export file is missing collection folder {COLLECTION_NAME!r}"
            )
            exported_bookmarks = dict(parsed.bookmarks)
            assert exported_bookmarks == EXPECTED_BOOKMARKS, (
                f"unexpected exported bookmark content: {exported_bookmarks}"
            )

            exit_code, details = stop_server(server)
            server = None
            assert exit_code == 0, f"ClipNest exited with code {exit_code}:\n{details}"
            assert_collection_persisted(database_path)
            print(
                "PASS: temporary SQLite created and loaded 3 clips after restart; "
                "tag=recovery plus content keyword filtering returned 1 clip; "
                "/api/collections/{id}/bookmarks.html export contained all 3 records."
            )
        finally:
            if server is not None:
                stop_server(server)


if __name__ == "__main__":
    main()
