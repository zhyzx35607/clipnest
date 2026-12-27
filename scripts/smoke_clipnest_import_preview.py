#!/usr/bin/env python3
"""用独立服务、真实 Chromium 和只读 SQLite 核验 HTML 书签导入。"""

from __future__ import annotations

import argparse
import json
import os
import random
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples/bookmark_import_preview/bookmarks.html"
EXISTING_URL = "https://example.com/guide?lang=zh"
NEW_URLS = (
    "https://example.com/reading?topic=python",
    "https://example.com/reading?topic=sqlite",
    "http://example.com/reading?topic=python",
    "https://example.com/reading?topic=python#notes",
)
FIXTURE_URLS = (EXISTING_URL, NEW_URLS[0], NEW_URLS[1], NEW_URLS[0], *NEW_URLS[2:])
ORIGINAL_TITLE = "本地原有指南：标题不可覆盖"
ORIGINAL_NOTES = "本地原有备注第一行。\n第二行保留换行与中文。\n第三行仍须原样保留。"
ORIGINAL_TAGS = ["本地标签", "保留标签"]
ORIGINAL_COLLECTIONS = ["烟测原有收藏集甲", "烟测原有收藏集乙"]
COUNT_KEYS = (
    "new_count", "existing_count", "file_duplicate_count", "duplicate_count",
    "importable_count", "total_count", "valid_count", "invalid_count",
    "imported_count", "updated_count", "skipped_count",
)


def save_observations(artifacts: Path, observations: dict[str, Any]) -> None:
    def sanitized(value: Any, key: str = "") -> Any:
        if key in {"html", "json_backup", "dump", "notes"}:
            return {"redacted": True}
        if isinstance(value, dict):
            return {name: sanitized(content, name) for name, content in value.items()}
        if isinstance(value, list):
            return [sanitized(content) for content in value]
        return value

    (artifacts / "observations.json").write_text(
        json.dumps(sanitized(observations), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def request_json(
    base_url: str,
    path: str,
    observations: dict[str, Any],
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    request = Request(
        base_url + path, data=body, method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=10) as response:
            content = response.read()
            return json.loads(content) if content else None
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        if error.code >= 500:
            observations["errors"]["http_5xx"].append(
                {"status": error.code, "url": base_url + path, "body": details}
            )
        raise AssertionError(f"{method} {path}: HTTP {error.code}: {details}") from error


def private_port() -> int:
    candidates = list(range(20000, 49001))
    random.SystemRandom().shuffle(candidates)
    for port in candidates:
        with socket.socket() as listener:
            try:
                listener.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("No private port available in 20000–49000")


def stop_server(server: subprocess.Popen[str] | None) -> None:
    if server is None or server.poll() is not None:
        return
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


def wait_for_server(
    server: subprocess.Popen[str], base_url: str, observations: dict[str, Any]
) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"Own ClipNest server exited with code {server.returncode}")
        try:
            request_json(base_url, "/api/clips", observations)
            return
        except (URLError, TimeoutError, ConnectionError, OSError):
            time.sleep(0.1)
    raise RuntimeError("Own ClipNest server did not become ready in 30 seconds")


def cached_chromium(playwright: Any) -> Path:
    explicit = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    if explicit:
        executable = Path(explicit).expanduser().resolve()
        if not executable.is_file():
            raise RuntimeError(f"Configured cached Chromium does not exist: {executable}")
        return executable
    candidates = []
    roots = [Path.home() / ".cache/ms-playwright", Path("/root/.cache/ms-playwright")]
    browser_root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if browser_root and browser_root != "0":
        roots.insert(0, Path(browser_root).expanduser())
    for root in roots:
        candidates.extend(sorted(root.glob("chromium_headless_shell-*/chrome-*/chrome-headless-shell"), reverse=True))
        candidates.extend(sorted(root.glob("chromium_headless_shell-*/chrome-*/headless_shell"), reverse=True))
    candidates.append(Path(playwright.chromium.executable_path))
    for root in roots:
        candidates.extend(sorted(root.glob("chromium-*/chrome-linux*/chrome"), reverse=True))
    for executable in candidates:
        if executable.is_file() and os.access(executable, os.X_OK):
            return executable.resolve()
    raise RuntimeError("No cached Chromium found; this smoke never installs browsers")


def seed_existing(base_url: str, observations: dict[str, Any]) -> dict[str, Any]:
    collections = [
        request_json(base_url, "/api/collections", observations, method="POST", payload={"name": name})
        for name in ORIGINAL_COLLECTIONS
    ]
    clip = request_json(
        base_url, "/api/clips", observations, method="POST",
        payload={
            "url": EXISTING_URL, "title": ORIGINAL_TITLE, "notes": ORIGINAL_NOTES,
            "tags": ORIGINAL_TAGS, "source_type": "link", "collection_id": collections[0]["id"],
        },
    )
    request_json(
        base_url, f"/api/collections/{collections[1]['id']}/clips/{clip['id']}",
        observations, method="PUT",
    )
    request_json(base_url, f"/api/clips/{clip['id']}/snapshot", observations)
    return {"clip_id": clip["id"], "collection_ids": [item["id"] for item in collections]}


def database_snapshot(database: Path, seed: dict[str, Any]) -> dict[str, Any]:
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        table_counts = {}
        for table in tables:
            quoted_table = table.replace('"', '""')
            table_counts[table] = connection.execute(f'SELECT COUNT(*) FROM "{quoted_table}"').fetchone()[0]
        existing = connection.execute("SELECT * FROM clips WHERE id=?", (seed["clip_id"],)).fetchone()
        placeholders = ",".join("?" for collection_id in seed["collection_ids"])
        return {
            "table_counts": table_counts,
            "clip_count": table_counts["clips"],
            "collection_count": table_counts["collections"],
            "urls": [row[0] for row in connection.execute("SELECT url FROM clips ORDER BY id")],
            "existing_clip": dict(existing) if existing else None,
            "existing_tags": [row[0] for row in connection.execute("SELECT tag FROM clip_tags WHERE clip_id=? ORDER BY tag", (seed["clip_id"],))],
            "existing_memberships": [dict(row) for row in connection.execute("SELECT * FROM clip_collections WHERE clip_id=? ORDER BY collection_id", (seed["clip_id"],))],
            "original_collections": [dict(row) for row in connection.execute(f"SELECT * FROM collections WHERE id IN ({placeholders}) ORDER BY id", seed["collection_ids"])],
            "dump": list(connection.iterdump()),
        }


def record_stage(
    name: str, page: Any, database: Path, seed: dict[str, Any],
    artifacts: Path, observations: dict[str, Any], api: dict[str, Any] | None = None,
) -> dict[str, Any]:
    snapshot = database_snapshot(database, seed)
    stage = {"database": snapshot, "page_url": page.url}
    observations["stages"][name] = stage
    save_observations(artifacts, observations)
    stage["page_counts"] = {
        "preview_visible": page.locator("#bookmarkImportPreview").is_visible(),
        "rows": page.locator("#bookmarkImportList .bookmark-import-item").count(),
        **{status: page.locator(f'#bookmarkImportList [data-status="{status}"]').count() for status in ("new", "existing", "file_duplicate", "invalid")},
    }
    if api is not None:
        stage["api_counts"] = {key: api[key] for key in COUNT_KEYS if key in api}
    screenshot = artifacts / f"{len(observations['stages']):02d}-{name}.png"
    page.screenshot(path=str(screenshot), full_page=True)
    stage["screenshot"] = str(screenshot)
    save_observations(artifacts, observations)
    print(
        f"Stage {name}: DB clips={snapshot['clip_count']} collections={snapshot['collection_count']}; "
        f"page={json.dumps(stage['page_counts'])}; API={json.dumps(stage.get('api_counts', {}))}; "
        f"screenshot={screenshot}", flush=True,
    )
    return snapshot


def assert_original_unchanged(snapshot: dict[str, Any], baseline: dict[str, Any]) -> None:
    for key in ("existing_clip", "existing_tags", "existing_memberships", "original_collections"):
        assert snapshot[key] == baseline[key], f"Original saved data changed: {key}"


def preview_via_ui(page: Any, artifacts: Path, observations: dict[str, Any], label: str) -> dict[str, Any]:
    fixture = Path(observations["fixture_path"])
    page.locator("#bookmarkImportFile").set_input_files(str(fixture))
    page.locator("#bookmarkImportFolderMode").select_option("collections")
    expect(page.locator("#previewBookmarkImport")).to_be_enabled()
    expect(page.locator("#bookmarkImportDuplicateMode")).to_be_disabled()
    expect(page.locator("#bookmarkImportDuplicateMode")).to_have_value("skip")
    with page.expect_response(lambda response: urlsplit(response.url).path == "/api/bookmark-import/preview" and response.request.method == "POST") as pending:
        page.locator("#previewBookmarkImport").click()
    response = pending.value
    payload = response.json()
    observations["api"][label] = {"status": response.status, "request": response.request.post_data_json, "response": payload}
    save_observations(artifacts, observations)
    assert response.status == 200, payload
    assert response.request.post_data_json == {"html": fixture.read_text(encoding="utf-8"), "folder_mode": "collections", "duplicate_mode": "skip"}
    expect(page.locator("#bookmarkImportPreview")).to_be_visible()
    expect(page.locator("#confirmBookmarkImport")).to_be_enabled()
    expect(page.locator("#bookmarkImportStatus")).to_have_text("预览已完成；确认前不会写入剪藏。")
    return payload


def assert_preview(page: Any, preview: dict[str, Any], seed: dict[str, Any], *, repeated: bool = False) -> None:
    counts = {"new_count": 0 if repeated else 4, "existing_count": 5 if repeated else 1, "file_duplicate_count": 1, "duplicate_count": 6 if repeated else 2, "importable_count": 0 if repeated else 4, "total_count": 6, "valid_count": 6, "invalid_count": 0}
    for key, value in counts.items():
        assert preview.get(key) == value, f"Preview {key}: {preview.get(key)!r}, expected {value}"
    statuses = ["existing", "existing", "existing", "file_duplicate", "existing", "existing"] if repeated else ["existing", "new", "new", "file_duplicate", "new", "new"]
    assert [item["status"] for item in preview["bookmarks"]] == statuses, preview
    assert [item["url"] for item in preview["bookmarks"]] == list(FIXTURE_URLS)
    assert preview["bookmarks"][3]["duplicate_of_index"] == 1
    assert preview["bookmarks"][0]["existing_clips"] == [{"id": seed["clip_id"], "title": ORIGINAL_TITLE, "url": EXISTING_URL}]
    expect(page.locator("#bookmarkImportNewCount")).to_have_text(f"新增 {counts['new_count']} 项")
    expect(page.locator("#bookmarkImportExistingCount")).to_have_text(f"库内已存在 {counts['existing_count']} 项")
    expect(page.locator("#bookmarkImportFileDuplicateCount")).to_have_text("文件内重复 1 项")
    rows = page.locator("#bookmarkImportList .bookmark-import-item")
    expect(rows).to_have_count(6)
    assert rows.evaluate_all("items => items.map(item => item.dataset.status)") == statuses
    assert page.locator("#bookmarkImportList .bookmark-import-item-url").all_text_contents() == list(FIXTURE_URLS)
    expect(rows.nth(3).locator(".bookmark-import-file-duplicate")).to_contain_text("源文件第 2 项")


def confirm_via_ui(page: Any, artifacts: Path, observations: dict[str, Any], label: str) -> dict[str, Any]:
    with page.expect_response(lambda response: urlsplit(response.url).path == "/api/bookmark-import/confirm" and response.request.method == "POST") as pending:
        page.locator("#confirmBookmarkImport").click()
    response = pending.value
    payload = response.json()
    observations["api"][label] = {"status": response.status, "request": response.request.post_data_json, "response": payload}
    save_observations(artifacts, observations)
    assert response.status == 200, payload
    preview_label = "repeat_preview" if label == "repeat_confirm" else "second_preview"
    assert response.request.post_data_json == observations["api"][preview_label]["request"], "Confirm did not reuse the previewed import payload"
    expect(page.locator("#bookmarkImportReturn")).to_be_visible()
    expect(page.locator("#confirmBookmarkImport")).to_be_disabled()
    expect(page.locator("#bookmarkImportFile")).to_have_value("")
    page.wait_for_load_state("networkidle")
    return payload


def assert_import(result: dict[str, Any], added: int, skipped: int) -> None:
    for key, value in {"imported_count": added, "updated_count": 0, "skipped_count": skipped, "invalid_count": 0}.items():
        assert result.get(key) == value, f"Import {key}: {result.get(key)!r}, expected {value}"
    assert len(result["clip_ids"]) == added, result
    assert result["updated_clip_ids"] == [], result


def browser_workflow(base_url: str, database: Path, artifacts: Path, observations: dict[str, Any], seed: dict[str, Any]) -> None:
    errors = observations["errors"]
    with sync_playwright() as playwright:
        executable = cached_chromium(playwright)
        observations["chromium_executable"] = str(executable)
        browser = playwright.chromium.launch(executable_path=str(executable), headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(viewport={"width": 1440, "height": 1100}, locale="zh-CN", service_workers="block")
        context.set_default_timeout(15000)

        def attach_page(page: Any) -> None:
            page.on("console", lambda message: errors["console_error"].append({"url": page.url, "text": message.text}) if message.type == "error" else None)
            page.on("pageerror", lambda error: errors["pageerror"].append({"url": page.url, "text": str(error)}))

        def observe_request(request: Any) -> None:
            observations["browser_requests"].append({"method": request.method, "url": request.url, "type": request.resource_type})
            parsed = urlsplit(request.url)
            if parsed.scheme in {"http", "https"} and f"{parsed.scheme}://{parsed.netloc}" != base_url:
                errors["external_requests"].append(request.url)
            if request.url in FIXTURE_URLS or parsed.hostname == "example.com":
                errors["bookmark_target_requests"].append(request.url)

        def guard_route(route: Any) -> None:
            parsed = urlsplit(route.request.url)
            if f"{parsed.scheme}://{parsed.netloc}" == base_url or parsed.scheme in {"about", "data", "blob"}:
                route.continue_()
            else:
                errors["blocked_requests"].append(route.request.url)
                route.abort()

        context.on("page", attach_page)
        context.on("request", observe_request)
        context.on("response", lambda response: errors["http_5xx"].append({"status": response.status, "url": response.url}) if response.status >= 500 else None)
        context.route("**/*", guard_route)
        page = context.new_page()
        try:
            page.goto(base_url, wait_until="networkidle")
            expect(page.locator("#settingsLink")).to_be_visible()
            page.locator("#settingsLink").click()
            expect(page.locator("#settingsView")).to_be_visible()
            page.wait_for_load_state("networkidle")
            baseline = record_stage("settings_baseline", page, database, seed, artifacts, observations)
            assert baseline["clip_count"] == 1 and baseline["collection_count"] == 2
            assert baseline["existing_clip"]["title"] == ORIGINAL_TITLE
            assert baseline["existing_clip"]["notes"] == ORIGINAL_NOTES
            assert set(baseline["existing_tags"]) == set(ORIGINAL_TAGS)
            assert [item["collection_id"] for item in baseline["existing_memberships"]] == seed["collection_ids"]

            preview = preview_via_ui(page, artifacts, observations, "first_preview")
            snapshot = record_stage("first_preview", page, database, seed, artifacts, observations, preview)
            assert snapshot["dump"] == baseline["dump"], "Preview changed SQLite tables"
            assert_preview(page, preview, seed)
            details = page.locator("#bookmarkImportDetails")
            if details.evaluate("element => element.open"):
                page.locator("#bookmarkImportDetailsSummary").click()
            expect(page.locator("#bookmarkImportList")).to_be_hidden()
            page.locator("#bookmarkImportDetailsSummary").click()
            expect(page.locator("#bookmarkImportList")).to_be_visible()
            page.locator('#bookmarkImportList [data-status="file_duplicate"]').scroll_into_view_if_needed()
            snapshot = record_stage("expanded_link_details", page, database, seed, artifacts, observations, preview)
            assert snapshot["dump"] == baseline["dump"], "Expanding details changed SQLite tables"

            existing_link = page.locator(".bookmark-import-existing-link").first
            expect(existing_link).to_have_text(f"打开已有收藏：{ORIGINAL_TITLE}")
            assert urljoin(base_url, existing_link.get_attribute("href")) == f"{base_url}/?clip={seed['clip_id']}"
            separate_page = existing_link.get_attribute("target") == "_blank"
            if separate_page:
                with page.expect_popup() as pending_detail:
                    existing_link.click()
                detail_page = pending_detail.value
                detail_page.wait_for_load_state("networkidle")
            else:
                existing_link.click()
                detail_page = page
            assert detail_page.url.startswith(base_url + "/"), detail_page.url
            expect(detail_page.locator("#detailDialog")).to_be_visible()
            expect(detail_page.locator("#detailTitle")).to_have_text(ORIGINAL_TITLE)
            assert sorted(value.strip() for value in detail_page.locator("#detailTagsInput").input_value().split(",")) == sorted(ORIGINAL_TAGS)
            for name in ORIGINAL_COLLECTIONS:
                expect(detail_page.locator("#detailCollectionMemberships")).to_contain_text(name)
            snapshot = record_stage("existing_local_detail", detail_page, database, seed, artifacts, observations)
            assert snapshot["dump"] == baseline["dump"], "Inspecting local detail changed SQLite tables"
            detail_page.locator("#closeDialog").click()
            if separate_page:
                detail_page.close()
            expect(page.locator("#bookmarkImportPreview")).to_be_visible()
            page.locator("#cancelBookmarkImport").click()
            expect(page.locator("#bookmarkImportStatus")).to_have_text("已取消预览；收藏库未发生更改。")
            expect(page.locator("#bookmarkImportPreview")).to_be_hidden()
            expect(page.locator("#bookmarkImportFile")).to_have_value("")
            expect(page.locator("#confirmBookmarkImport")).to_be_disabled()
            snapshot = record_stage("cancelled_preview", page, database, seed, artifacts, observations)
            assert snapshot["dump"] == baseline["dump"], "Cancel changed SQLite tables"

            preview = preview_via_ui(page, artifacts, observations, "second_preview")
            snapshot = record_stage("second_preview", page, database, seed, artifacts, observations, preview)
            assert snapshot["dump"] == baseline["dump"], "Second preview changed SQLite tables"
            assert_preview(page, preview, seed)
            result = confirm_via_ui(page, artifacts, observations, "first_confirm")
            imported = record_stage("first_confirm", page, database, seed, artifacts, observations, result)
            assert_import(result, 4, 2)
            assert imported["clip_count"] == 5 and imported["collection_count"] == 4
            assert Counter(imported["urls"]) == Counter([EXISTING_URL, *NEW_URLS]), imported["urls"]
            assert_original_unchanged(imported, baseline)

            preview = preview_via_ui(page, artifacts, observations, "repeat_preview")
            snapshot = record_stage("repeat_preview", page, database, seed, artifacts, observations, preview)
            assert snapshot["dump"] == imported["dump"], "Repeated preview changed SQLite tables"
            assert_preview(page, preview, seed, repeated=True)
            assert_original_unchanged(snapshot, baseline)
            result = confirm_via_ui(page, artifacts, observations, "repeat_confirm")
            snapshot = record_stage("repeat_confirm", page, database, seed, artifacts, observations, result)
            assert_import(result, 0, 6)
            assert snapshot["dump"] == imported["dump"], "Repeated import changed SQLite tables"
            assert_original_unchanged(snapshot, baseline)
            for kind, entries in errors.items():
                assert not entries, f"Unexpected {kind}: {entries}"
        except Exception:
            observations["failure_database"] = database_snapshot(database, seed)
            for index, open_page in enumerate(context.pages, start=1):
                try:
                    screenshot = artifacts / f"failure-page-{index}.png"
                    open_page.screenshot(path=str(screenshot), full_page=True, timeout=5000)
                    observations.setdefault("failure_screenshots", []).append(str(screenshot))
                except Exception as error:
                    observations.setdefault("screenshot_errors", []).append(str(error))
            raise
        finally:
            try:
                context.close()
            finally:
                browser.close()
                observations["cleanup"]["browser_closed"] = True
                save_observations(artifacts, observations)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", "--artifacts-dir", dest="output_dir", type=Path, help="仅保存截图与脱敏日志的空目录；SQLite 与夹具始终保留在 $TMPDIR 下")
    arguments = parser.parse_args()
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    artifacts = arguments.output_dir.expanduser().resolve() if arguments.output_dir else Path(tempfile.mkdtemp(prefix="clipnest-import-preview-evidence-", dir=temporary_root))
    if arguments.output_dir and artifacts.exists() and (not artifacts.is_dir() or any(artifacts.iterdir())):
        parser.error("--output-dir must be an empty directory to protect existing evidence")
    artifacts.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="clipnest-import-preview-work-", dir=temporary_root))
    fixture = workdir / FIXTURE.name
    observations: dict[str, Any] = {
        "status": "running", "artifacts_dir": str(artifacts), "fixture": str(FIXTURE),
        "workdir": str(workdir), "fixture_path": str(fixture),
        "api": {}, "stages": {}, "browser_requests": [],
        "errors": {kind: [] for kind in ("console_error", "pageerror", "http_5xx", "external_requests", "bookmark_target_requests", "blocked_requests")},
        "cleanup": {"browser_closed": False, "server_stopped": False},
    }
    database = workdir / "clipnest.sqlite3"
    server = None
    server_log = (artifacts / "server.log").open("w", encoding="utf-8")
    started = time.monotonic()
    try:
        checked_out_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True
        ).stdout.strip()
        observations.update({
            "checked_out_sha": checked_out_sha,
            "head_sha": os.environ.get("SOURCE_HEAD_SHA", "").strip() or checked_out_sha,
            "worktree_status": subprocess.run(
                ["git", "status", "--porcelain"], cwd=ROOT, check=True, capture_output=True, text=True
            ).stdout,
        })
        assert FIXTURE.is_file(), f"Missing actual HTML fixture: {FIXTURE}"
        shutil.copyfile(FIXTURE, fixture)
        port = private_port()
        base_url = f"http://127.0.0.1:{port}"
        command = [sys.executable, "-m", "clipnest", "--host", "127.0.0.1", "--port", str(port), "--db-path", str(database)]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = os.pathsep.join(part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        observations.update({"startup_command": shlex.join(command), "startup_cwd": str(ROOT), "startup_environment": {key: environment[key] for key in ("PYTHONPATH", "PYTHONDONTWRITEBYTECODE")}, "base_url": base_url, "database_path": str(database), "server_log": str(artifacts / "server.log")})
        print(f"Artifacts: {artifacts}\nTemporary workdir: {workdir}\nStartup command: {shlex.join(command)}\nStartup cwd: {ROOT}\nStartup PYTHONPATH: {environment['PYTHONPATH']}", flush=True)
        save_observations(artifacts, observations)
        server = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=server_log, stderr=subprocess.STDOUT, text=True)
        observations["server_pid"] = server.pid
        wait_for_server(server, base_url, observations)
        seed = seed_existing(base_url, observations)
        observations["seed"] = seed
        browser_workflow(base_url, database, artifacts, observations, seed)
        observations["status"] = "passed"
        return_code = 0
    except Exception:
        observations["status"] = "failed"
        observations["failure"] = traceback.format_exc()
        print(observations["failure"], file=sys.stderr, flush=True)
        return_code = 1
    finally:
        stop_server(server)
        server_log.close()
        observations["cleanup"]["server_stopped"] = server is None or server.poll() is not None
        observations["server_returncode"] = server.returncode if server else None
        observations["elapsed_seconds"] = round(time.monotonic() - started, 3)
        observations["error_counts"] = {kind: len(entries) for kind, entries in observations["errors"].items()}
        save_observations(artifacts, observations)
        print(f"Errors: {json.dumps(observations['error_counts'])}", flush=True)
        print(f"Result: {observations['status']}; elapsed={observations['elapsed_seconds']}s; observations={artifacts / 'observations.json'}; server_log={artifacts / 'server.log'}; cleanup={json.dumps(observations['cleanup'])}", flush=True)
    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
