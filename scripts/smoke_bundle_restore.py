#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证 ZIP 合集导出与恢复。"""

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
import uuid
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SEARCH_MARKER = "BUNDLE-RESTORE-SMOKE-4917"
CLIP_PAYLOAD = {
    "title": "中文合集恢复测试",
    "url": "https://restore.example.test/clipnest-bundle-restore-smoke",
    "tags": ["中文恢复标签", "bundle-restore-smoke"],
    "content": (
        f"第一行保留中文，标记为 {SEARCH_MARKER}。\n"
        "第二行保留缩进和标点。\n"
        "    第三行保留前导空格。\n"
    ),
    "language": "python",
    "source_type": "code",
    "notes": "中文备注第一行\n中文备注第二行",
}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def http_request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    content_type: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    headers = {"Content-Type": content_type} if content_type else {}
    request = Request(
        f"{base_url}{path}", data=body, method=method, headers=headers
    )
    try:
        with urlopen(request, timeout=15) as response:
            response_headers = {
                name.lower(): value for name, value in response.headers.items()
            }
            return response.status, response_headers, response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} 返回 HTTP {error.code}: {details}"
        ) from error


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
    status, _, response_body = http_request(
        base_url,
        path,
        method=method,
        body=body,
        content_type="application/json" if body is not None else None,
    )
    assert status == 200 or (method == "POST" and status == 201), (
        f"{method} {path} 返回 HTTP {status}"
    )
    return json.loads(response_body.decode("utf-8"))


def request_archive_json(
    base_url: str, path: str, archive: bytes, *, filename: str
) -> Any:
    query = urlencode({"filename": filename})
    status, headers, response_body = http_request(
        base_url,
        f"{path}?{query}",
        method="POST",
        body=archive,
        content_type="application/zip",
    )
    assert status == 200, f"POST {path} 返回 HTTP {status}"
    assert headers.get("content-type", "").startswith("application/json"), headers
    return json.loads(response_body.decode("utf-8"))


def stop_server(server: subprocess.Popen[str]) -> tuple[int, str]:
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
                _, details = stop_server(server)
                raise RuntimeError(f"ClipNest 服务启动失败：\n{details}")
            try:
                clips = request_json(base_url, "/api/clips")
                assert isinstance(clips, list), clips
                return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        _, details = stop_server(server)
        raise RuntimeError(f"ClipNest 服务在 30 秒内未就绪：\n{details}")
    except BaseException:
        if server.poll() is None:
            stop_server(server)
        raise


def read_bundle_id(database_path: Path, clip_id: int) -> str:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT bundle_id FROM clips WHERE id = ?", (clip_id,)
        ).fetchone()
    assert row is not None and isinstance(row[0], str), clip_id
    return str(uuid.UUID(row[0]))


def export_source_bundle(database_path: Path) -> tuple[bytes, str]:
    server, base_url = start_server(database_path)
    try:
        assert request_json(base_url, "/api/clips") == [], "源数据库必须从空库开始"
        clip = request_json(
            base_url, "/api/clips", method="POST", payload=CLIP_PAYLOAD
        )
        assert isinstance(clip, dict) and isinstance(clip.get("id"), int), clip
        bundle_id = read_bundle_id(database_path, clip["id"])
        assert clip.get("title") == CLIP_PAYLOAD["title"], clip
        assert clip.get("url") == CLIP_PAYLOAD["url"], clip
        assert clip.get("content") == CLIP_PAYLOAD["content"], clip
        assert clip.get("language") == CLIP_PAYLOAD["language"], clip
        assert clip.get("source_type") == CLIP_PAYLOAD["source_type"], clip
        assert clip.get("tags") == CLIP_PAYLOAD["tags"], clip
        assert clip.get("notes") == CLIP_PAYLOAD["notes"], clip

        preview = request_json(
            base_url,
            "/api/bundle-export/preview",
            method="POST",
            payload={"clip_ids": [clip["id"]], "format": "zip"},
        )
        assert preview.get("count") == 1, preview
        assert preview.get("format") == "zip", preview

        status, headers, archive = http_request(
            base_url,
            "/api/bundle-export/download",
            method="POST",
            body=json.dumps(
                {"clip_ids": [clip["id"]], "format": "zip"}, ensure_ascii=False
            ).encode("utf-8"),
            content_type="application/json",
        )
        assert status == 200, status
        assert headers.get("content-type", "").startswith("application/zip"), headers
        with zipfile.ZipFile(BytesIO(archive)) as bundle:
            assert "索引.json" in bundle.namelist(), bundle.namelist()
            records = json.loads(bundle.read("索引.json").decode("utf-8"))["收藏内容"]
            assert len(records) == 1, records
            assert records[0].get("id") == clip["id"], records[0]
            assert records[0].get("类型") == "代码片段", records[0]
            assert records[0].get("标题") == CLIP_PAYLOAD["title"], records[0]
            assert records[0].get("链接") == CLIP_PAYLOAD["url"], records[0]
            assert records[0].get("正文") == CLIP_PAYLOAD["content"], records[0]
            assert records[0].get("标签") == CLIP_PAYLOAD["tags"], records[0]
            assert records[0].get("备注") == CLIP_PAYLOAD["notes"], records[0]
            assert records[0].get("language") == CLIP_PAYLOAD["language"], records[0]
            assert records[0].get("bundle_id") == bundle_id, records[0]
        return archive, bundle_id
    finally:
        exit_code, details = stop_server(server)
        assert exit_code == 0, f"源 ClipNest 退出码为 {exit_code}：\n{details}"


def clip_count(database_path: Path) -> int:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute("SELECT COUNT(*) FROM clips").fetchone()
    assert row is not None
    return int(row[0])


def clip_bundle_id(database_path: Path, clip_id: int) -> str:
    return read_bundle_id(database_path, clip_id)


def verify_restored_clip(base_url: str, clip_id: int) -> dict[str, Any]:
    detail = request_json(base_url, f"/api/clips/{clip_id}")
    for field in (
        "title",
        "url",
        "tags",
        "content",
        "language",
        "source_type",
        "notes",
    ):
        assert detail.get(field) == CLIP_PAYLOAD[field], (
            f"恢复字段 {field} 不匹配：预期 {CLIP_PAYLOAD[field]!r}，"
            f"实际 {detail.get(field)!r}"
        )
    assert SEARCH_MARKER in str(detail.get("content", "")), detail
    return detail


def verify_import(archive: bytes, database_path: Path, bundle_id: str) -> None:
    server, base_url = start_server(database_path)
    try:
        assert request_json(base_url, "/api/clips") == [], "目标数据库必须从空库开始"
        assert clip_count(database_path) == 0, "目标 SQLite 数据库必须从空库开始"

        archive_filename = "clipnest-restore-smoke.zip"
        preview = request_archive_json(
            base_url,
            "/api/bundle-import/preview",
            archive,
            filename=archive_filename,
        )
        assert isinstance(preview, dict), preview
        assert preview.get("count") == 1, preview
        assert preview.get("unsupported_count") == 0, preview
        assert len(preview.get("items", [])) == 1, preview
        assert preview["items"][0].get("title") == CLIP_PAYLOAD["title"], preview

        imported = request_archive_json(
            base_url,
            "/api/bundle-import/confirm",
            archive,
            filename=archive_filename,
        )
        assert isinstance(imported, dict), imported
        assert imported.get("imported") == 1, imported
        assert imported.get("skipped") == 0, imported
        assert imported.get("conflicts") == 0, imported
        assert imported.get("unsupported") == 0, imported

        clips = request_json(
            base_url,
            f"/api/clips?{urlencode({'q': SEARCH_MARKER})}",
        )
        assert isinstance(clips, list) and len(clips) == 1, clips
        restored_clip = clips[0]
        assert isinstance(restored_clip.get("id"), int), restored_clip
        tagged_clips = request_json(
            base_url,
            f"/api/clips?{urlencode({'tag': CLIP_PAYLOAD['tags'][0]})}",
        )
        assert len(tagged_clips) == 1, tagged_clips
        assert tagged_clips[0].get("id") == restored_clip["id"], tagged_clips
        assert clip_count(database_path) == 1, "导入后目标数据库应有一条记录"
        assert clip_bundle_id(database_path, restored_clip["id"]) == bundle_id, (
            "导入后必须保留合集中的稳定 ID"
        )
        verify_restored_clip(base_url, restored_clip["id"])

        duplicate_import = request_archive_json(
            base_url,
            "/api/bundle-import/confirm",
            archive,
            filename=archive_filename,
        )
        assert duplicate_import.get("imported") == 0, duplicate_import
        assert duplicate_import.get("skipped") == 1, duplicate_import
        assert duplicate_import.get("conflicts") == 0, duplicate_import
        assert clip_count(database_path) == 1, "相同合集重导不得新增数据库记录"

        local_conflict = {
            "title": "本地保留的标题",
            "tags": ["本地冲突标签"],
            "notes": "本地编辑内容应在冲突导入时保留",
        }
        status, _, response_body = http_request(
            base_url,
            f"/api/clips/{restored_clip['id']}",
            method="PATCH",
            body=json.dumps(local_conflict, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
        )
        assert status == 200, response_body.decode("utf-8", errors="replace")
        edited_detail = request_json(base_url, f"/api/clips/{restored_clip['id']}")
        assert edited_detail["title"] == local_conflict["title"], edited_detail
        assert edited_detail["tags"] == local_conflict["tags"], edited_detail
        assert edited_detail["notes"] == local_conflict["notes"], edited_detail

        conflict_import = request_archive_json(
            base_url,
            "/api/bundle-import/confirm",
            archive,
            filename=archive_filename,
        )
        assert isinstance(conflict_import, dict), conflict_import
        assert conflict_import.get("imported") == 0, conflict_import
        assert conflict_import.get("conflicts") == 1, conflict_import
        second_clips = request_json(base_url, "/api/clips")
        assert isinstance(second_clips, list) and len(second_clips) == 1, second_clips
        assert second_clips[0].get("id") == restored_clip["id"], second_clips
        assert clip_count(database_path) == 1, "重复导入不得新增数据库记录"
        assert clip_bundle_id(database_path, restored_clip["id"]) == bundle_id, (
            "冲突导入不得更改本地稳定 ID"
        )
        assert request_json(base_url, f"/api/clips/{restored_clip['id']}") == edited_detail, (
            "冲突导入不得改写目标库中已编辑的记录"
        )
    finally:
        exit_code, details = stop_server(server)
        assert exit_code == 0, f"目标 ClipNest 退出码为 {exit_code}：\n{details}"


def main() -> None:
    with tempfile.TemporaryDirectory(
        prefix="clipnest-bundle-restore-", dir=tempfile.gettempdir()
    ) as temp_dir:
        directory = Path(temp_dir)
        source_database = directory / "source.sqlite3"
        target_database = directory / "target.sqlite3"
        archive, bundle_id = export_source_bundle(source_database)
        assert source_database != target_database
        verify_import(archive, target_database, bundle_id)
    print("ZIP 合集恢复冒烟检查通过：字段完整、查询命中且重复导入保持幂等。")


if __name__ == "__main__":
    main()
