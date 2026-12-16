#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证相似内容保存提示。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from smoke_bulk_url_capture import start_server, stop_server


ORIGINAL_TITLE = "Smoke original source · duplicate-warning-source-67291"
MAIN_SIMILAR_TITLE = "Smoke main similar · duplicate-warning-pending-67291"
QUICK_SIMILAR_TITLE = "Smoke quick similar · duplicate-warning-quick-67291"
ORIGINAL_CONTENT = """duplicate-warning-source-67291
This synthetic source clip contains a distinctive paragraph for the duplicate
warning end-to-end check. It describes a quiet reading room, careful notes, and
the exact same sequence of details so a lightly revised copy should be recognized.
The original remains available to inspect after the warning is dismissed.
"""
SIMILAR_CONTENT = """duplicate-warning-source-67291
This synthetic source clip contains a distinctive paragraph for the duplicate
warning end-to-end check. It describes a quiet reading room, careful notes, and
the exact same sequence of details so a lightly revised copy should be recognized.
The original remains available to inspect after the warning is dismissed.
This similar copy adds one short follow-up sentence.
"""


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any]:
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
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        response_body = error.read().decode("utf-8", errors="replace")
        try:
            decoded_body = json.loads(response_body)
        except json.JSONDecodeError:
            decoded_body = response_body
        return error.code, decoded_body


def expect_json(
    base_url: str,
    path: str,
    expected_status: int,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    status, response = request_json(base_url, path, method=method, payload=payload)
    assert status == expected_status, (
        f"{method} {path} 应返回 HTTP {expected_status}，实际为 HTTP {status}："
        f"{response!r}"
    )
    return response


def contains_clip_destination(value: Any, clip_id: int) -> bool:
    detail_path = f"/api/clips/{clip_id}"
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"id", "clip_id", "source_clip_id"} and item == clip_id:
                return True
            if isinstance(item, str) and detail_path in item:
                return True
            if contains_clip_destination(item, clip_id):
                return True
    elif isinstance(value, list):
        return any(contains_clip_destination(item, clip_id) for item in value)
    return False


def clip_row_count(database_path: Path) -> int:
    with sqlite3.connect(database_path) as connection:
        result = connection.execute("SELECT COUNT(*) FROM clips").fetchone()
    assert result is not None
    return int(result[0])


def assert_duplicate_warning(
    base_url: str,
    database_path: Path,
    path: str,
    payload: dict[str, Any],
    original_id: int,
    entry_name: str,
) -> None:
    status, warning = request_json(base_url, path, method="POST", payload=payload)
    assert status == 409, (
        f"{entry_name} 相似内容应返回 HTTP 409，实际为 HTTP {status}：{warning!r}"
    )
    warning_text = json.dumps(warning, ensure_ascii=False)
    assert ORIGINAL_TITLE in warning_text or "duplicate-warning-source-67291" in warning_text, (
        f"{entry_name} 的 409 响应未标识原始内容来源：{warning!r}"
    )
    assert contains_clip_destination(warning, original_id), (
        f"{entry_name} 的 409 响应未包含原剪藏的查看入口 ID/URL：{warning!r}"
    )
    assert clip_row_count(database_path) == 1, (
        f"{entry_name} 的相似提示不应提前创建待保存剪藏"
    )


def assert_original_clip(base_url: str, original_id: int, action: str) -> None:
    detail = expect_json(base_url, f"/api/clips/{original_id}", 200)
    assert detail.get("id") == original_id, f"{action} 后原始剪藏详情 ID 不匹配：{detail!r}"
    assert detail.get("title") == ORIGINAL_TITLE, (
        f"{action} 后原始剪藏标题被覆盖：{detail!r}"
    )
    assert detail.get("content") == ORIGINAL_CONTENT.strip(), (
        f"{action} 后原始剪藏内容被覆盖：{detail!r}"
    )


def verify_duplicate_warning(base_url: str, database_path: Path) -> tuple[int, int, int]:
    original = expect_json(
        base_url,
        "/api/clips",
        201,
        method="POST",
        payload={
            "source_type": "text",
            "title": ORIGINAL_TITLE,
            "content": ORIGINAL_CONTENT,
        },
    )
    original_id = original.get("id") if isinstance(original, dict) else None
    assert isinstance(original_id, int), f"原始剪藏创建响应缺少 ID：{original!r}"

    main_pending_payload = {
        "source_type": "text",
        "title": MAIN_SIMILAR_TITLE,
        "content": SIMILAR_CONTENT,
    }
    quick_pending_payload = {
        "title": QUICK_SIMILAR_TITLE,
        "text": SIMILAR_CONTENT,
    }
    assert_duplicate_warning(
        base_url,
        database_path,
        "/api/clips",
        main_pending_payload,
        original_id,
        "主保存入口",
    )
    assert_original_clip(base_url, original_id, "主保存入口提示")
    assert_duplicate_warning(
        base_url,
        database_path,
        "/api/quick-capture",
        quick_pending_payload,
        original_id,
        "快速剪藏入口",
    )
    assert_original_clip(base_url, original_id, "快速剪藏提示")

    main_allowed = expect_json(
        base_url,
        "/api/clips",
        201,
        method="POST",
        payload={**main_pending_payload, "confirmed": True},
    )
    main_id = main_allowed.get("id") if isinstance(main_allowed, dict) else None
    assert isinstance(main_id, int) and main_id != original_id, (
        f"主保存入口 confirmed 后应创建新剪藏：{main_allowed!r}"
    )
    assert_original_clip(base_url, original_id, "主保存入口 confirmed 保存")
    main_detail = expect_json(base_url, f"/api/clips/{main_id}", 200)
    assert main_detail.get("title") == MAIN_SIMILAR_TITLE, (
        f"主保存入口新剪藏详情异常：{main_detail!r}"
    )
    assert main_detail.get("content") == SIMILAR_CONTENT.strip(), (
        f"主保存入口新剪藏内容异常：{main_detail!r}"
    )
    assert clip_row_count(database_path) == 2, "主保存入口 confirmed 后应新增一条剪藏"

    quick_allowed = expect_json(
        base_url,
        "/api/quick-capture",
        201,
        method="POST",
        payload={**quick_pending_payload, "confirmed": True},
    )
    quick_clip = quick_allowed.get("clip") if isinstance(quick_allowed, dict) else None
    quick_id = quick_clip.get("id") if isinstance(quick_clip, dict) else None
    assert isinstance(quick_id, int) and quick_id not in {original_id, main_id}, (
        f"快速剪藏入口 confirmed 后应创建另一条新剪藏：{quick_allowed!r}"
    )
    assert_original_clip(base_url, original_id, "快速剪藏入口 confirmed 保存")
    quick_detail = expect_json(base_url, f"/api/clips/{quick_id}", 200)
    assert quick_detail.get("title") == QUICK_SIMILAR_TITLE, (
        f"快速剪藏入口新剪藏详情异常：{quick_detail!r}"
    )
    assert quick_detail.get("content") == SIMILAR_CONTENT.strip(), (
        f"快速剪藏入口新剪藏内容异常：{quick_detail!r}"
    )
    assert clip_row_count(database_path) == 3, (
        f"最终数据库应保留原始和两条已确认剪藏，实际为 {clip_row_count(database_path)} 条"
    )
    return original_id, main_id, quick_id


def main() -> None:
    server = None
    with tempfile.TemporaryDirectory(prefix="clipnest-duplicate-clip-warning-") as temp_dir:
        database_path = Path(temp_dir) / "clipnest.sqlite3"
        try:
            server, base_url = start_server(database_path)
            original_id, main_id, quick_id = verify_duplicate_warning(
                base_url, database_path
            )
        finally:
            if server is not None:
                stderr = stop_server(server)
                if server.returncode != 0:
                    raise AssertionError(
                        f"ClipNest 服务退出异常（退出码 {server.returncode}）：\n{stderr}"
                    )

    print(
        "相似剪藏提示冒烟检查通过：主保存和快速剪藏入口均返回 HTTP 409 并指向原剪藏；"
        f"confirmed 后分别创建剪藏 {main_id}、{quick_id}，原剪藏 {original_id} 未被覆盖。"
    )


if __name__ == "__main__":
    main()
