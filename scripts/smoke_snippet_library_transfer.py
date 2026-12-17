#!/usr/bin/env python3
"""Exercise code-snippet library transfer between isolated ClipNest services."""

from __future__ import annotations

import json
import os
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
import zipfile
from io import BytesIO


ROOT = Path(__file__).resolve().parents[1]
SERVER_START_TIMEOUT_SECONDS = 30

SNIPPETS = (
    {
        "title": "Snippet library transfer smoke target",
        "content": 'def transfer_smoke():\n    return "TRANSFER_SNIPPET_INCLUDED"\n',
        "language": "python",
        "tags": ["transfer-smoke", "代码迁移"],
        "url": "https://example.com/snippets/transfer-smoke",
        "notes": "Snippet transfer metadata smoke test",
    },
    {
        "title": "Snippet library transfer second target",
        "content": "SELECT transfer_id, title FROM snippets;\n",
        "language": "sql",
        "tags": ["transfer-smoke", "database"],
        "url": "https://example.com/snippets/transfer-second",
        "notes": "Second snippet with distinct fields",
    },
    {
        "title": "Snippet library transfer unselected target",
        "content": "const transferId = 'library-wide';\n",
        "language": "javascript",
        "tags": ["transfer-smoke", "unselected"],
        "url": "https://example.com/snippets/transfer-unselected",
        "notes": "This code snippet is outside the selected IDs",
    },
)

NON_CODE_CLIP = {
    "title": "Favorite outside the code library",
    "content": "A favorited text clip must not be included in a code export.",
    "source_type": "text",
    "tags": ["transfer-smoke", "non-code"],
    "notes": "This text clip must stay outside the code library export",
}


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    raw_body: bytes | None = None,
    content_type: str | None = None,
    expected_status: int = 200,
) -> tuple[dict[str, str], bytes]:
    if payload is not None and raw_body is not None:
        raise ValueError("Choose either a JSON payload or a raw request body")
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else raw_body
    )
    headers = {}
    if body is not None:
        headers["Content-Type"] = content_type or "application/json"
    http_request = Request(
        f"{base_url}{path}", data=body, method=method, headers=headers
    )
    try:
        with urlopen(http_request, timeout=15) as response:
            status = response.status
            response_headers = dict(response.headers.items())
            content = response.read()
    except HTTPError as error:
        status = error.code
        response_headers = dict(error.headers.items())
        content = error.read()
    if status != expected_status:
        raise AssertionError(
            f"{method} {path} returned HTTP {status}, expected {expected_status}: "
            f"{content.decode('utf-8', errors='replace')}"
        )
    return response_headers, content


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
                request(base_url, "/api/clips")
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


def json_response(base_url: str, path: str, **kwargs: Any) -> Any:
    _, content = request(base_url, path, **kwargs)
    return json.loads(content.decode("utf-8"))


def assert_transferred_fields(
    base_url: str,
    expected: dict[str, Any],
    *,
    favorited: bool = False,
    bundle_id: str | None = None,
) -> None:
    clips = json_response(base_url, "/api/clips")
    matching = [clip for clip in clips if clip["title"] == expected["title"]]
    assert len(matching) == 1, f"expected one {expected['title']!r}, got {matching!r}"
    clip = matching[0]
    for field in ("title", "content", "language", "url", "notes"):
        assert clip[field] == expected[field], (field, clip, expected)
    assert set(clip["tags"]) == set(expected["tags"]), (clip, expected)
    assert clip["source_type"] == "code", clip
    assert clip.get("bundle_id"), clip
    if bundle_id is not None:
        assert clip["bundle_id"] == bundle_id, (clip, expected, bundle_id)
    assert clip["favorited"] is favorited, (clip, expected, favorited)


def archive_records(content: bytes, *, zipped: bool) -> list[dict[str, Any]]:
    if zipped:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            index_data = archive.read("索引.json")
    else:
        index_data = content
    index = json.loads(index_data.decode("utf-8"))
    records = index.get("收藏内容")
    assert isinstance(records, list), index
    return records


def assert_code_records(
    records: list[dict[str, Any]],
    expected: tuple[dict[str, Any], ...],
    source_clips: list[dict[str, Any]],
) -> None:
    assert len(records) == len(expected), records
    clips_by_title = {clip["title"]: clip for clip in source_clips}
    records_by_title = {record["标题"]: record for record in records}
    assert set(records_by_title) == {snippet["title"] for snippet in expected}, records
    for snippet in expected:
        title = snippet["title"]
        record = records_by_title[title]
        source_clip = clips_by_title[title]
        assert record["类型"] == "代码片段", record
        assert record["正文"] == snippet["content"], record
        assert record["语言"] == snippet["language"], record
        assert set(record["标签"]) == set(snippet["tags"]), record
        assert record["链接"] == snippet["url"], record
        assert record["备注"] == snippet["notes"], record
        assert record["bundle_id"] == source_clip["bundle_id"], record
        assert record["favorited"] is (source_clip["title"] == SNIPPETS[0]["title"]), record
    assert NON_CODE_CLIP["title"] not in records_by_title, records


def run_smoke() -> None:
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-library-transfer-", dir=temporary_root
    ) as directory:
        temporary_path = Path(directory)
        source_server, source_url = start_server(temporary_path / "source.sqlite3")
        destination_server: subprocess.Popen[str] | None = None
        try:
            _, home = request(source_url, "/")
            home_html = home.decode("utf-8")
            assert 'id="downloadSnippetLibraryJson"' in home_html, (
                "full-library code JSON export action is missing from the home page"
            )
            assert 'id="downloadSnippetLibraryZip"' in home_html, (
                "full-library code ZIP export action is missing from the home page"
            )
            assert "导出全部代码片段（JSON）" in home_html, home_html
            assert "导出全部代码片段（ZIP）" in home_html, home_html

            source_clips = []
            for snippet in SNIPPETS:
                clip = json_response(
                    source_url,
                    "/api/clips",
                    method="POST",
                    expected_status=201,
                    payload={
                        **snippet,
                        "source_type": "code",
                        "send_to_inbox": False,
                    },
                )
                assert clip["title"] == snippet["title"], clip
                source_clips.append(clip)

            favorited_code = json_response(
                source_url,
                f"/api/clips/{source_clips[0]['id']}/favorite",
                method="PATCH",
                payload={"favorited": True},
            )
            assert favorited_code["favorited"] is True, favorited_code
            non_code_clip = json_response(
                source_url,
                "/api/clips",
                method="POST",
                expected_status=201,
                payload={
                    **NON_CODE_CLIP,
                    "send_to_inbox": False,
                },
            )
            assert non_code_clip["source_type"] == "text", non_code_clip

            export_payload = {
                "clip_ids": [source_clips[0]["id"]],
                "all_snippets": True,
            }
            exports = {}
            for export_format in ("json", "zip"):
                preview = json_response(
                    source_url,
                    "/api/bundle-export/preview",
                    method="POST",
                    payload={**export_payload, "format": export_format},
                )
                assert preview["count"] == len(SNIPPETS), preview
                assert {item["title"] for item in preview["items"]} == {
                    snippet["title"] for snippet in SNIPPETS
                }, preview
                _, export_body = request(
                    source_url,
                    "/api/bundle-export/download",
                    method="POST",
                    payload={**export_payload, "format": export_format},
                )
                export_records = archive_records(
                    export_body, zipped=export_format == "zip"
                )
                assert_code_records(export_records, SNIPPETS, source_clips)
                exports[export_format] = export_body

            json_records = archive_records(exports["json"], zipped=False)
            json_favorites = {
                record["标题"]: record["favorited"] for record in json_records
            }
            assert json_favorites[SNIPPETS[0]["title"]] is True, json_favorites
            assert json_favorites[SNIPPETS[1]["title"]] is False, json_favorites

            zip_records = archive_records(exports["zip"], zipped=True)
            zip_favorites = {
                record["标题"]: record["favorited"] for record in zip_records
            }
            assert zip_favorites == json_favorites, (zip_favorites, json_favorites)

            destination_server, destination_url = start_server(
                temporary_path / "destination.sqlite3"
            )
            _, destination_home = request(destination_url, "/")
            assert "导入收藏合集" in destination_home.decode("utf-8"), (
                "snippet library import section is missing from the home page"
            )

            def bundle_import_path(action: str, export_format: str) -> str:
                filename = urlencode({"filename": f"snippet-library.{export_format}"})
                return f"/api/bundle-import/{action}?{filename}"

            def send_bundle(
                action: str, export_format: str
            ) -> dict[str, Any]:
                content_type = (
                    "application/zip"
                    if export_format == "zip"
                    else "application/json"
                )
                return json_response(
                    destination_url,
                    bundle_import_path(action, export_format),
                    method="POST",
                    raw_body=exports[export_format],
                    content_type=content_type,
                )

            json_preview = send_bundle("preview", "json")
            assert json_preview["count"] == len(SNIPPETS), json_preview
            assert json_preview["unsupported_count"] == 0, json_preview
            assert [item["status"] for item in json_preview["items"]] == [
                "ready"
            ] * len(SNIPPETS), json_preview
            assert json_response(destination_url, "/api/clips") == [], (
                "preview must not write snippets to the destination database"
            )

            json_import = send_bundle("confirm", "json")
            assert json_import["imported"] == len(SNIPPETS), json_import
            assert json_import["skipped"] == 0, json_import
            assert json_import["conflicts"] == 0, json_import
            assert json_import["unsupported"] == 0, json_import
            for index, snippet in enumerate(SNIPPETS):
                assert_transferred_fields(
                    destination_url,
                    snippet,
                    favorited=index == 0,
                    bundle_id=source_clips[index]["bundle_id"],
                )
            assert len(json_response(destination_url, "/api/clips")) == len(
                SNIPPETS
            )

            repeated_json_preview = send_bundle("preview", "json")
            assert repeated_json_preview["count"] == len(SNIPPETS), repeated_json_preview
            assert repeated_json_preview["unsupported_count"] == 0, repeated_json_preview
            assert [item["status"] for item in repeated_json_preview["items"]] == [
                "skipped"
            ] * len(SNIPPETS), repeated_json_preview
            repeated_json_import = send_bundle("confirm", "json")
            assert repeated_json_import["imported"] == 0, repeated_json_import
            assert repeated_json_import["skipped"] == len(SNIPPETS), repeated_json_import
            assert repeated_json_import["conflicts"] == 0, repeated_json_import
            assert repeated_json_import["unsupported"] == 0, repeated_json_import
            assert len(json_response(destination_url, "/api/clips")) == len(
                SNIPPETS
            )

            zip_preview = send_bundle("preview", "zip")
            assert zip_preview["count"] == len(SNIPPETS), zip_preview
            assert zip_preview["unsupported_count"] == 0, zip_preview
            assert [item["status"] for item in zip_preview["items"]] == [
                "skipped"
            ] * len(SNIPPETS), zip_preview
            zip_import = send_bundle("confirm", "zip")
            assert zip_import["imported"] == 0, zip_import
            assert zip_import["skipped"] == len(SNIPPETS), zip_import
            assert zip_import["conflicts"] == 0, zip_import
            assert zip_import["unsupported"] == 0, zip_import

            final_clips = json_response(destination_url, "/api/clips")
            assert len(final_clips) == len(SNIPPETS), final_clips
            assert NON_CODE_CLIP["title"] not in {
                clip["title"] for clip in final_clips
            }, final_clips
            for index, snippet in enumerate(SNIPPETS):
                assert_transferred_fields(
                    destination_url,
                    snippet,
                    favorited=index == 0,
                    bundle_id=source_clips[index]["bundle_id"],
                )
        finally:
            if destination_server is not None:
                details = stop_server(destination_server)
                if details.strip():
                    print(details, file=sys.stderr)
            details = stop_server(source_server)
            if details.strip():
                print(details, file=sys.stderr)


def main() -> None:
    run_smoke()
    print(
        "Snippet library transfer smoke passed: ZIP export, preview, confirm, "
        "metadata preservation, and duplicate import skip"
    )


if __name__ == "__main__":
    main()
