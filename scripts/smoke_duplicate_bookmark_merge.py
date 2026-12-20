#!/usr/bin/env python3
"""Exercise duplicate-bookmark merge preview, cancel, and confirmation in Chromium."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from smoke_bulk_url_capture import request_json, start_server, stop_server


DUPLICATE_URL = "https://duplicates.example.test/articles/merge-contract"
UNIQUE_URL = "https://duplicates.example.test/articles/merge-unique"
MERGED_TITLE = "合并后标题 merge-title-token"
MERGED_NOTES = "合并后的备注第一行\n第二行保留中文：标签、来源。"


def chromium_executable(chromium: Any) -> Path:
    configured = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    executable_path = Path(configured) if configured else Path(chromium.executable_path)
    browser_root = Path(
        os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"
        )
    )
    if executable_path.is_file():
        return executable_path

    candidates = [
        *browser_root.glob("chromium-*/chrome-linux/chrome"),
        *browser_root.glob("chromium-*/chrome-linux64/chrome"),
    ]
    candidates.sort(
        key=lambda candidate: int(
            candidate.parent.parent.name.removeprefix("chromium-")
        ),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    raise RuntimeError(
        "No cached Chromium executable found; checked "
        f"{executable_path} and {browser_root}. Set "
        "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH or PLAYWRIGHT_BROWSERS_PATH."
    )


def assert_no_browser_errors(browser_errors: list[str]) -> None:
    assert not browser_errors, f"Browser errors detected:\n{chr(10).join(browser_errors)}"


def expect_duplicate_group(page: Any, fixture: dict[str, Any]) -> None:
    group = page.locator("#clipList .duplicate-group")
    group.wait_for()
    assert page.locator("#clipList .duplicate-group").count() == 1
    assert group.locator(".duplicate-clip").count() == len(fixture["duplicates"])
    assert fixture["url"] in (group.locator(".duplicate-group-url").text_content() or "")


def open_merge_preview(page: Any, fixture: dict[str, Any]) -> tuple[Any, Any]:
    expect_duplicate_group(page, fixture)
    preview_button = page.locator(
        '#clipList .duplicate-group button[data-action="preview-duplicate-merge"]'
    )
    assert preview_button.count() == 1, "Expected one duplicate-merge preview action"
    preview_button.click()
    dialog = page.locator("#duplicateMergeDialog")
    dialog.wait_for(state="visible")
    radios = dialog.locator('input[type="radio"]')
    assert radios.count() == len(fixture["duplicates"]), "Keeper radios missing"
    dialog_text = dialog.text_content() or ""
    for clip in fixture["duplicates"]:
        for tag in clip["tags"]:
            assert tag in dialog_text, f"Preview is missing source tag {tag}"
        assert clip["notes"] in dialog_text, (
            f"Preview is missing source notes for {clip['id']}"
        )
    combined_notes = page.locator("#duplicateMergeNotes").input_value()
    for clip in fixture["duplicates"]:
        assert clip["notes"] in combined_notes, (
            f"Editable merge preview omitted source notes for {clip['id']}"
        )
    return dialog, radios


def browser_origin(url: str) -> tuple[str, str]:
    parsed = urlsplit(url)
    return parsed.scheme, parsed.netloc


def run_browser_stage(
    base_url: str,
    fixture: dict[str, Any],
    stage: str,
    evidence_directory: Path,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Python Playwright is required; install repository requirements and "
            "provide an already-cached Chromium browser."
        ) from error

    browser_errors: list[str] = []
    origin = browser_origin(base_url)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(chromium_executable(playwright.chromium)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
            page.on(
                "console",
                lambda message: browser_errors.append(
                    f"console.error: {message.text}"
                )
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
            page.on(
                "response",
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )

            def restrict_requests(route: Any) -> None:
                request_url = urlsplit(route.request.url)
                request_origin = (request_url.scheme, request_url.netloc)
                if request_url.scheme in {"data", "blob", "about"} or request_origin == origin:
                    route.continue_()
                    return
                browser_errors.append(f"external request: {route.request.url}")
                route.abort()

            page.route("**/*", restrict_requests)
            page.goto(base_url, wait_until="domcontentloaded")
            if stage == "cancel":
                dialog, _ = open_merge_preview(page, fixture)
                page.screenshot(
                    path=str(evidence_directory / "merge-preview.png"), full_page=True
                )
                dialog.locator("#cancelDuplicateMerge").click()
                dialog.wait_for(state="hidden")
                assert_no_browser_errors(browser_errors)
                return

            assert stage == "confirm"
            dialog, radios = open_merge_preview(page, fixture)
            keeper_radio = dialog.locator(
                f'input[name="duplicateMergeKeeper"][value="{fixture["keepId"]}"]'
            )
            assert keeper_radio.count() == 1, (
                f"Fixture keeper {fixture['keepId']} is not a duplicate candidate"
            )
            keeper_radio.check()
            assert keeper_radio.is_checked()
            page.locator("#duplicateMergeTitle").fill(fixture["mergedTitle"])
            page.locator("#duplicateMergeNotes").fill(fixture["mergedNotes"])

            with page.expect_response(
                lambda response: response.request.method == "POST"
                and urlsplit(response.url).path == "/api/clips/duplicates/merge"
            ) as merge_response_info:
                page.locator("#confirmDuplicateMerge").click()
            merge_response = merge_response_info.value
            assert merge_response.status == 200, (
                f"Merge returned HTTP {merge_response.status}"
            )
            request_payload = json.loads(merge_response.request.post_data or "{}")
            assert request_payload["url"] == fixture["url"]
            assert request_payload["keep_id"] == fixture["keepId"]
            assert set(request_payload["clip_ids"]) == {
                clip["id"] for clip in fixture["duplicates"]
            }
            assert request_payload["title"] == fixture["mergedTitle"]
            assert request_payload["notes"] == fixture["mergedNotes"]
            merge_result = merge_response.json()
            assert merge_result["clip"]["id"] == fixture["keepId"]
            assert merge_result["clip"]["url"] == fixture["url"]
            assert merge_result["clip"]["title"] == fixture["mergedTitle"]
            assert merge_result["clip"]["notes"] == fixture["mergedNotes"]
            assert isinstance(merge_result.get("merged_ids"), list), (
                "Merge response is missing merged_ids"
            )
            for clip in fixture["duplicates"]:
                if clip["id"] != fixture["keepId"]:
                    assert clip["id"] in merge_result["merged_ids"], (
                        f"Response omitted merged clip {clip['id']}"
                    )
            dialog.wait_for(state="hidden")

            def visible_ids() -> list[int]:
                return page.locator(
                    '#clipList .clip-card button[data-action="open-clip"]'
                ).evaluate_all("buttons => buttons.map(button => Number(button.dataset.id))")

            page.get_by_text("找到 2 条剪藏", exact=True).wait_for()
            assert set(visible_ids()) == {fixture["keepId"], fixture["unique"]["id"]}

            page.reload(wait_until="domcontentloaded")
            page.get_by_text("找到 2 条剪藏", exact=True).wait_for()
            assert set(visible_ids()) == {fixture["keepId"], fixture["unique"]["id"]}

            with page.expect_response(
                lambda response: response.request.method == "GET"
                and urlsplit(response.url).path == "/api/clips"
                and fixture["searchToken"]
                in parse_qs(urlsplit(response.url).query).get("q", [])
            ):
                page.locator("#queryFilter").fill(fixture["searchToken"])
                page.locator('#filterForm button[type="submit"]').click()
            page.get_by_text("找到 1 条剪藏", exact=True).wait_for()
            assert visible_ids() == [fixture["keepId"]]

            with page.expect_response(
                lambda response: response.request.method == "GET"
                and urlsplit(response.url).path == "/api/clips"
                and fixture["inheritedTag"]
                in parse_qs(urlsplit(response.url).query).get("tags", [])
            ):
                page.locator("#clearFilters").click()
                page.locator("#tagFilter").fill(fixture["inheritedTag"])
                page.locator('#filterForm button[type="submit"]').click()
            page.get_by_text("找到 1 条剪藏", exact=True).wait_for()
            assert visible_ids() == [fixture["keepId"]]
            rendered_tags = page.locator("#clipList .clip-card .tag").all_text_contents()
            for tag in fixture["mergedTags"]:
                assert tag in rendered_tags, f"UI omitted merged tag {tag}"

            page.reload(wait_until="domcontentloaded")
            page.get_by_text("找到 2 条剪藏", exact=True).wait_for()
            assert set(visible_ids()) == {fixture["keepId"], fixture["unique"]["id"]}
            assert_no_browser_errors(browser_errors)
            page.screenshot(
                path=str(evidence_directory / "merged-results-after-reload.png"),
                full_page=True,
            )
        finally:
            browser.close()


def create_clip(
    base_url: str,
    title: str,
    url: str,
    notes: str,
    tags: list[str],
) -> dict[str, Any]:
    clip = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={"title": title, "url": url, "notes": notes, "tags": tags},
    )
    assert isinstance(clip, dict) and isinstance(clip.get("id"), int), (
        f"剪藏创建响应异常：{clip!r}"
    )
    response_tags = clip.get("tags")
    assert isinstance(response_tags, list) and set(response_tags) == set(tags), (
        f"剪藏创建后标签异常：{clip!r}"
    )
    return clip


def database_snapshot(database_path: Path) -> dict[str, list[dict[str, Any]]]:
    snapshot: dict[str, list[dict[str, Any]]] = {}
    with sqlite3.connect(database_path, timeout=10) as connection:
        connection.row_factory = sqlite3.Row
        table_names = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for table_row in table_names:
            table_name = str(table_row["name"])
            quoted_table_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_table_name}"').fetchall()
            table_snapshot = [
                {
                    key: {"blob_hex": value.hex()} if isinstance(value, bytes) else value
                    for key, value in dict(row).items()
                }
                for row in rows
            ]
            table_snapshot.sort(
                key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True)
            )
            snapshot[table_name] = table_snapshot
    return snapshot


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify_final_database(
    database_path: Path,
    unique: dict[str, Any],
    duplicates: list[dict[str, Any]],
    before_cancel: dict[str, list[dict[str, Any]]],
    keep_id: int,
    merged_title: str,
    merged_notes: str,
    merged_tags: list[str],
) -> None:
    snapshot = database_snapshot(database_path)
    clips_by_id = {clip["id"]: clip for clip in snapshot["clips"]}
    duplicate_rows = [clip for clip in snapshot["clips"] if clip["url"] == DUPLICATE_URL]
    assert len(duplicate_rows) == 1, f"Duplicate URL should leave only keeper: {duplicate_rows!r}"
    kept = duplicate_rows[0]
    assert kept["id"] == keep_id, f"Unexpected keeper in DB: {kept!r}"
    assert kept["title"] == merged_title, f"Merged title mismatch in DB: {kept!r}"
    assert kept["notes"] == merged_notes, f"Merged notes mismatch in DB: {kept!r}"
    assert set(clips_by_id) == {keep_id, unique["id"]}, f"Unexpected clip IDs in DB: {set(clips_by_id)!r}"

    tags_by_clip: dict[int, list[str]] = {}
    for row in snapshot["clip_tags"]:
        tags_by_clip.setdefault(row["clip_id"], []).append(row["tag"])
    assert set(tags_by_clip.get(keep_id, [])) == set(merged_tags), (
        f"Merged keeper tags mismatch: {tags_by_clip.get(keep_id)!r}"
    )
    unique_row = clips_by_id[unique["id"]]
    assert unique_row["url"] == unique["url"]
    assert unique_row["title"] == unique["title"]
    assert unique_row["notes"] == unique["notes"]
    assert set(tags_by_clip.get(unique["id"], [])) == set(unique["tags"]), (
        f"Unique clip tags changed: {tags_by_clip.get(unique['id'])!r}"
    )

    expected = {
        table_name: [dict(row) for row in rows]
        for table_name, rows in before_cancel.items()
    }
    merged_ids = {clip["id"] for clip in duplicates}
    expected["clips"] = [
        {
            **clip,
            "title": merged_title,
            "notes": merged_notes,
            "updated_at": kept["updated_at"],
        }
        if clip["id"] == keep_id
        else clip
        for clip in expected["clips"]
        if clip["id"] == keep_id or clip["id"] not in merged_ids
    ]
    expected["clip_tags"] = [
        tag_row
        for tag_row in expected["clip_tags"]
        if tag_row["clip_id"] not in merged_ids
    ] + [{"clip_id": keep_id, "tag": tag} for tag in merged_tags]
    for rows in expected.values():
        rows.sort(key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))
    assert snapshot == expected, (
        "Confirmation changed unexpected SQLite data outside the keeper, duplicate rows, "
        "and merged tags"
    )


def main() -> None:
    temp_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    temp_parent.mkdir(parents=True, exist_ok=True)
    run_directory = Path(tempfile.mkdtemp(prefix="clipnest-duplicate-bookmark-merge-", dir=temp_parent))
    data_directory = run_directory / "data"
    data_directory.mkdir()
    evidence_directory = run_directory / "evidence"
    evidence_directory.mkdir()
    database_path = data_directory / "clipnest.sqlite3"
    server = None

    first_notes = "第一条来源备注\n包含原始详情\n不可丢失"
    second_notes = "第二条来源备注\n保留多行说明\n合并前存在"
    unique_notes = "唯一收藏备注第一行\n第二行仍完整"
    duplicates: list[dict[str, Any]] = []
    before_cancel: dict[str, list[dict[str, Any]]] = {}

    try:
        server, base_url = start_server(database_path)
        duplicates = [
            create_clip(
                base_url,
                "合并候选标题甲",
                DUPLICATE_URL,
                first_notes,
                ["共享合并标签", "来源标签甲"],
            ),
            create_clip(
                base_url,
                "合并候选标题乙",
                DUPLICATE_URL,
                second_notes,
                ["共享合并标签", "来源标签乙"],
            ),
        ]
        unique = create_clip(
            base_url,
            "唯一收藏标题",
            UNIQUE_URL,
            unique_notes,
            ["唯一标签"],
        )
        keep_id = duplicates[1]["id"]
        merged_tags = ["共享合并标签", "来源标签甲", "来源标签乙"]
        fixture = {
            "url": DUPLICATE_URL,
            "duplicates": duplicates,
            "unique": unique,
            "keepId": keep_id,
            "mergedTitle": MERGED_TITLE,
            "mergedNotes": MERGED_NOTES,
            "mergedTags": merged_tags,
            "inheritedTag": "来源标签甲",
            "searchToken": "merge-title-token",
        }

        before_cancel = database_snapshot(database_path)
        write_json(evidence_directory / "database-before-cancel.json", before_cancel)
        run_browser_stage(base_url, fixture, "cancel", evidence_directory)
        after_cancel = database_snapshot(database_path)
        write_json(evidence_directory / "database-after-cancel.json", after_cancel)
        assert after_cancel == before_cancel, "Cancel changed user-table data in SQLite"

        run_browser_stage(base_url, fixture, "confirm", evidence_directory)
        final_snapshot = database_snapshot(database_path)
        write_json(evidence_directory / "database-after-confirm.json", final_snapshot)
        verify_final_database(
            database_path,
            unique,
            duplicates,
            before_cancel,
            keep_id,
            MERGED_TITLE,
            MERGED_NOTES,
            merged_tags,
        )
        write_json(
            evidence_directory / "evidence.json",
            {
                "database": str(database_path),
                "screenshots": [
                    str(evidence_directory / "merge-preview.png"),
                    str(evidence_directory / "merged-results-after-reload.png"),
                ],
                "snapshots": [
                    str(evidence_directory / "database-before-cancel.json"),
                    str(evidence_directory / "database-after-cancel.json"),
                    str(evidence_directory / "database-after-confirm.json"),
                ],
            },
        )
    finally:
        if server is not None:
            active_exception = sys.exc_info()[0] is not None
            stderr = stop_server(server)
            if server.returncode != 0 and not active_exception:
                raise AssertionError(
                    f"ClipNest server exited with status {server.returncode}:\n{stderr}"
                )
            if server.returncode != 0 and stderr:
                print(stderr, file=sys.stderr)

    print(
        "PASS: duplicate bookmark merge preview/cancel/confirm, UI search/tag filtering, "
        "reload, and SQLite integrity verified."
    )
    print(f"Evidence: {evidence_directory}")
    print(f"Database: {database_path}")


if __name__ == "__main__":
    main()
