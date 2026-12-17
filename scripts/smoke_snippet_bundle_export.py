#!/usr/bin/env python3
"""Exercise selected code-snippet ZIP export and import over local HTTP."""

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
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
TITLE = "Snippet bundle export smoke target"
CONTENT = 'def bundle_export_smoke():\n    return "SNIPPET_BUNDLE_EXPORT_INCLUDED"\n'
TAGS = ["snippetbundleexportsmoke"]
SECOND_TITLE = "Snippet bundle second smoke target"
SECOND_CONTENT = 'def second_bundle_export_smoke():\n    return "SECOND_SNIPPET_INCLUDED"\n'
SECOND_TAGS = ["second", "snippetbundleexportsmoke", "ß", "z"]
UNSELECTED_TITLE = "Snippet bundle unselected smoke target"
UNSELECTED_CONTENT = 'def unselected_bundle_export_smoke():\n    return "MUST_NOT_BE_EXPORTED"\n'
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
    raw_body: bytes | None = None,
    content_type: str | None = None,
    expected_status: int = 200,
) -> tuple[int, dict[str, str], bytes]:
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
        f"{base_url}{path}",
        data=body,
        method=method,
        headers=headers,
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
    temporary_root = Path(
        os.environ.get("TMPDIR") or tempfile.gettempdir()
    ).expanduser().resolve()
    with tempfile.TemporaryDirectory(
        prefix="clipnest-snippet-bundle-export-", dir=temporary_root
    ) as directory:
        source_database = Path(directory) / "source.sqlite3"
        source_server, source_url = start_server(source_database)
        try:
            _, _, page = request(source_url, "/")
            page_text = page.decode("utf-8")
            assert "下载已选代码 ZIP" in page_text, "ZIP export action is missing"

            selected_clips = []
            for title, content, tags in (
                (TITLE, CONTENT, TAGS),
                (SECOND_TITLE, SECOND_CONTENT, SECOND_TAGS),
            ):
                _, _, created_body = request(
                    source_url,
                    "/api/clips",
                    method="POST",
                    expected_status=201,
                    payload={
                        "title": title,
                        "source_type": "code",
                        "content": content,
                        "language": "python",
                        "tags": tags,
                    },
                )
                clip = json.loads(created_body)
                assert clip["title"] == title, clip
                assert clip["source_type"] == "code", clip
                assert clip["content"] == content, clip
                assert clip["language"] == "python", clip
                assert set(clip["tags"]) == set(tags), clip
                selected_clips.append(clip)

            _, _, unselected_body = request(
                source_url,
                "/api/clips",
                method="POST",
                expected_status=201,
                payload={
                    "title": UNSELECTED_TITLE,
                    "source_type": "code",
                    "content": UNSELECTED_CONTENT,
                    "language": "python",
                    "tags": TAGS,
                },
            )
            unselected_clip = json.loads(unselected_body)

            _, headers, zip_body = request(
                source_url,
                "/api/bundle-export/download",
                method="POST",
                payload={
                    "clip_ids": [clip["id"] for clip in selected_clips],
                    "format": "zip",
                },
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
                assert len(records) == 2, records
                assert {record["标题"] for record in records} == {
                    TITLE,
                    SECOND_TITLE,
                }, records
                assert UNSELECTED_TITLE not in {record["标题"] for record in records}
                expected_names = {"索引.md", "索引.json"}
                for record in records:
                    clip = next(
                        item for item in selected_clips if item["title"] == record["标题"]
                    )
                    code_filename = record["代码文件"]
                    expected_names.add(code_filename)
                    assert record["bundle_id"] == clip["bundle_id"], record
                    assert record["标签"] == clip["tags"], record
                    assert record["语言"] == "python", record
                    assert code_filename.startswith("代码/"), code_filename
                    assert code_filename.endswith(f"-{clip['id']}.py"), code_filename
                    assert archive.read(code_filename).decode("utf-8") == clip["content"]
                assert names == expected_names, names
                markdown_index = archive.read("索引.md").decode("utf-8")
                assert TITLE in markdown_index, markdown_index
                assert "标签：" + "、".join(TAGS) in markdown_index, markdown_index
                assert SECOND_TITLE in markdown_index, markdown_index
                assert UNSELECTED_TITLE not in markdown_index, markdown_index

            _, _, empty_body = request(
                source_url,
                "/api/bundle-export/download",
                method="POST",
                expected_status=422,
                payload={"clip_ids": [], "format": "zip"},
            )
            empty_error = json.loads(empty_body)
            assert empty_error.get("detail") == "请至少选择一条收藏内容", empty_error
        finally:
            source_server_details = stop_server(source_server)
            if source_server.returncode not in (0, -signal.SIGINT):
                raise RuntimeError(
                    f"ClipNest source server exited with {source_server.returncode}:\n"
                    f"{source_server_details}"
                )

        target_database = Path(directory) / "target.sqlite3"
        target_server, target_url = start_server(target_database)
        try:
            _, _, settings_page = request(target_url, "/?settings=1")
            assert "导入收藏合集" in settings_page.decode("utf-8"), (
                "bundle import action is missing"
            )
            filename_query = "?" + urlencode({"filename": "收藏导出.zip"})
            _, _, preview_body = request(
                target_url,
                f"/api/bundle-import/preview{filename_query}",
                method="POST",
                raw_body=zip_body,
                content_type="application/zip",
            )
            preview = json.loads(preview_body)
            assert preview["count"] == 2, preview
            assert [item["status"] for item in preview["items"]] == [
                "ready",
                "ready",
            ], preview

            _, _, import_body = request(
                target_url,
                f"/api/bundle-import/confirm{filename_query}",
                method="POST",
                raw_body=zip_body,
                content_type="application/zip",
            )
            imported = json.loads(import_body)
            assert imported["imported"] == 2, imported
            assert imported["skipped"] == 0, imported
            assert imported["conflicts"] == 0, imported

            _, _, clips_body = request(target_url, "/api/clips")
            imported_clips = json.loads(clips_body)
            assert len(imported_clips) == 2, imported_clips
            for expected in selected_clips:
                actual = next(
                    item for item in imported_clips if item["title"] == expected["title"]
                )
                assert actual["content"] == expected["content"], actual
                assert actual["language"] == expected["language"], actual
                assert actual["tags"] == expected["tags"], actual
                assert actual["bundle_id"] == expected["bundle_id"], actual
            assert all(item["title"] != unselected_clip["title"] for item in imported_clips)

            _, _, duplicate_body = request(
                target_url,
                f"/api/bundle-import/confirm{filename_query}",
                method="POST",
                raw_body=zip_body,
                content_type="application/zip",
            )
            duplicate = json.loads(duplicate_body)
            assert duplicate["imported"] == 0, duplicate
            assert duplicate["skipped"] == 2, duplicate
            assert duplicate["conflicts"] == 0, duplicate

            with zipfile.ZipFile(BytesIO(zip_body)) as source_archive:
                archive_entries = {
                    name: source_archive.read(name) for name in source_archive.namelist()
                }
            index = json.loads(archive_entries["索引.json"].decode("utf-8"))
            index["收藏内容"][0]["正文"] += "# changed after export\n"
            conflict_zip = BytesIO()
            with zipfile.ZipFile(
                conflict_zip, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                for name, content in archive_entries.items():
                    if name == "索引.json":
                        content = json.dumps(index, ensure_ascii=False).encode("utf-8")
                    archive.writestr(name, content)
            _, _, conflict_body = request(
                target_url,
                f"/api/bundle-import/confirm{filename_query}",
                method="POST",
                raw_body=conflict_zip.getvalue(),
                content_type="application/zip",
            )
            conflict = json.loads(conflict_body)
            assert conflict["imported"] == 0, conflict
            assert conflict["skipped"] == 1, conflict
            assert conflict["conflicts"] == 1, conflict
            _, _, after_conflict_body = request(target_url, "/api/clips")
            after_conflict = json.loads(after_conflict_body)
            assert len(after_conflict) == 2, after_conflict
            original_clip = next(
                item for item in after_conflict if item["title"] == TITLE
            )
            assert original_clip["content"] == CONTENT, original_clip
        finally:
            target_server_details = stop_server(target_server)
            if target_server.returncode not in (0, -signal.SIGINT):
                raise RuntimeError(
                    f"ClipNest target server exited with {target_server.returncode}:\n"
                    f"{target_server_details}"
                )


def main() -> None:
    run_smoke()
    print(
        "PASS: real HTTP multi-select ZIP export, metadata-preserving import, "
        "duplicate skip, conflict protection"
    )


if __name__ == "__main__":
    main()
