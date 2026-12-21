#!/usr/bin/env python3
"""Exercise saved-search persistence and live results through the browser UI."""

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
import traceback
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SEARCH_NAME = "saved-view-persistence-smoke"
EMPTY_SEARCH_NAME = "saved-view-empty-results-smoke"
QUERY = "view-pivot-token"
SNIPPET_QUERY = "snippet-needle"
TAG = "view-pivot"
SOURCE = "saved-view.example.test"
LANGUAGE = "python"
SERVER_START_TIMEOUT_SECONDS = 30
FILTERS = {
    "q": QUERY,
    "snippet_q": SNIPPET_QUERY,
    "tags": [TAG],
    "source": SOURCE,
    "language": LANGUAGE,
    "archived": "unarchived",
    "favorited_only": True,
}


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[bytes] | None) -> None:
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


def start_server(database_path: Path, log_path: Path) -> tuple[subprocess.Popen[bytes], str]:
    port = reserve_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    with log_path.open("wb") as server_log:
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
                "info",
            ],
            cwd=ROOT,
            env=environment,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError(
                    f"Uvicorn exited during startup; see {log_path}:\n"
                    + log_path.read_text(encoding="utf-8", errors="replace")
                )
            try:
                with urlopen(f"{base_url}/api/clips", timeout=2) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        raise RuntimeError(
            f"Uvicorn did not become ready within {SERVER_START_TIMEOUT_SECONDS} seconds; "
            f"see {log_path}:\n" + log_path.read_text(encoding="utf-8", errors="replace")
        )
    except BaseException:
        stop_server(server)
        raise


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=15) as response:
            content = response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{method} {path} returned HTTP {error.code}: {details}") from error
    return json.loads(content) if content else None


def create_collection(base_url: str) -> int:
    collection = request_json(
        base_url,
        "/api/collections",
        method="POST",
        payload={"name": "Saved view smoke collection"},
    )
    assert isinstance(collection, dict) and isinstance(collection.get("id"), int), collection
    return collection["id"]


def create_clip_through_ui(page: Any, base_url: str, clip: dict[str, Any]) -> int:
    slug = str(clip["slug"])
    source = str(clip.get("source", SOURCE))
    language = str(clip.get("language", LANGUAGE))
    content_parts = ["def saved_view_smoke():"]
    if clip.get("include_query", True):
        content_parts.append(f"    marker = '{QUERY}'")
    if clip.get("include_snippet_query", True):
        content_parts.append(f"    needle = '{SNIPPET_QUERY}'")
    content_parts.append("    return None")
    page.locator("#clipUrl").fill(f"https://{source}/{slug}")
    page.locator("#clipTitle").fill(str(clip["title"]))
    page.locator("#clipContent").fill("\n".join(content_parts) + "\n")
    page.locator("#clipTags").fill(str(clip.get("tag", TAG)))
    page.locator("#clipLanguage").fill(language)
    page.locator("#saveAsCode").set_checked(bool(language))
    page.locator("#sendToInbox").uncheck()
    with page.expect_response(
        lambda response: response.url == f"{base_url}/api/clips"
        and response.request.method == "POST"
    ) as response_info:
        page.locator('#clipForm button[type="submit"]').click()
    response = response_info.value
    assert response.status == 201, f"UI clip creation returned HTTP {response.status}"
    created = response.json()
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    page.wait_for_function("document.querySelector('#clipTitle').value === ''")
    return created["id"]


def create_clips_through_ui(
    base_url: str, clips: list[dict[str, Any]]
) -> tuple[dict[str, int], list[str]]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("Python Playwright is required to run this smoke test") from error

    browser_errors: list[str] = []
    clip_ids: dict[str, int] = {}
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        try:
            page = browser.new_page()
            page.on(
                "console",
                lambda message: browser_errors.append(message.text)
                if message.type == "error"
                else None,
            )
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on(
                "response",
                lambda response: browser_errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            for clip in clips:
                clip_ids[str(clip["key"])] = create_clip_through_ui(page, base_url, clip)
            assert not browser_errors, "浏览器错误：\n" + "\n".join(browser_errors)
            return clip_ids, browser_errors
        finally:
            browser.close()


def favorite_clips_through_ui(base_url: str, clip_ids: list[int]) -> list[str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("Python Playwright is required to run this smoke test") from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        try:
            page = browser.new_page()
            page.on("console", lambda message: browser_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on("response", lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 500 else None)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            for clip_id in clip_ids:
                favorite_button = page.locator(
                    f'#clipList button[data-action="toggle-favorite"][data-id="{clip_id}"]'
                )
                favorite_button.wait_for(state="visible")
                assert favorite_button.get_attribute("aria-pressed") == "false", clip_id
                favorite_button.click()
                page.wait_for_function(
                    "id => document.querySelector(`#clipList button[data-action=\\\"toggle-favorite\\\"][data-id=\\\"${id}\\\"]`)?.getAttribute('aria-pressed') === 'true'",
                    arg=clip_id,
                )
            assert not browser_errors, "浏览器错误：\n" + "\n".join(browser_errors)
            return browser_errors
        finally:
            browser.close()


def configure_clip(
    base_url: str,
    clip_id: int,
    *,
    collection_id: int | None,
    archived: bool,
    favorited: bool,
    notes: str | None = None,
) -> None:
    if collection_id is not None:
        request_json(
            base_url,
            f"/api/collections/{collection_id}/clips/{clip_id}",
            method="PUT",
        )
    if archived:
        request_json(
            base_url,
            "/api/clips/archive",
            method="POST",
            payload={"clip_ids": [clip_id], "archived": True},
        )
    if favorited:
        request_json(
            base_url,
            f"/api/clips/{clip_id}/favorite",
            method="PATCH",
            payload={"favorited": True},
        )
    if notes is not None:
        request_json(
            base_url,
            f"/api/clips/{clip_id}",
            method="PATCH",
            payload={"notes": notes},
        )


def filters_for_collection(collection_id: int) -> dict[str, Any]:
    return {"collection": collection_id, **FILTERS}


def chromium_executable(chromium: Any) -> Path:
    configured = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    executable_path = Path(configured) if configured else Path(chromium.executable_path)
    browser_root = Path(
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright")
    )
    if executable_path.is_file():
        return executable_path
    candidates = [
        *browser_root.glob("chromium-*/chrome-linux/chrome"),
        *browser_root.glob("chromium-*/chrome-linux64/chrome"),
    ]
    candidates.sort(
        key=lambda candidate: int(candidate.parent.parent.name.removeprefix("chromium-")),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    raise RuntimeError(
        f"No cached Chromium executable found at {executable_path} or under {browser_root}"
    )


def launch_browser(playwright: Any) -> Any:
    return playwright.chromium.launch(
        headless=True,
        executable_path=str(chromium_executable(playwright.chromium)),
        args=["--no-sandbox", "--disable-dev-shm-usage"],
    )


def visible_clip_ids(page: Any) -> list[int]:
    return page.locator("#clipList .clip-title").evaluate_all(
        "items => items.map(item => Number(item.dataset.id))"
    )


def set_filters(page: Any, filters: dict[str, Any]) -> None:
    page.locator("#filterForm").evaluate(
        "(form, filters) => {"
        " document.querySelector('#collectionFilter').value = String(filters.collection);"
        " document.querySelector('#queryFilter').value = filters.q;"
        " document.querySelector('#snippetQueryFilter').value = filters.snippet_q;"
        " document.querySelector('#tagFilter').value = filters.tags.join(', ');"
        " document.querySelector('#sourceFilter').value = filters.source;"
        " document.querySelector('#languageFilter').value = filters.language;"
        " document.querySelector('#archivedFilter').value = filters.archived;"
        " document.querySelector('#favoritedOnlyFilter').checked = filters.favorited_only;"
        " form.requestSubmit();"
        "}",
        filters,
    )


def run_save_browser_flow(
    base_url: str,
    collection_id: int,
    target_clip_id: int,
    screenshot_path: Path,
) -> tuple[int, list[str]]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("Python Playwright is required to run this smoke test") from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        try:
            page = browser.new_page()
            page.on("console", lambda message: browser_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on("response", lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 500 else None)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            page.locator(f'#collectionFilter option[value="{collection_id}"]').wait_for(state="attached")
            page.locator(f'#languageFilter option[value="{LANGUAGE}"]').wait_for(state="attached")
            page.locator("#savedSearchStatus").get_by_text("尚无专题", exact=False).wait_for()
            set_filters(page, filters_for_collection(collection_id))
            page.wait_for_function(
                "expected => { const ids = [...document.querySelectorAll('#clipList .clip-title')].map(item => Number(item.dataset.id)); return ids.length === 1 && ids[0] === expected; }",
                arg=target_clip_id,
            )
            page.locator("#savedSearchName").fill(SEARCH_NAME)
            page.locator("#saveCurrentSearch").click()
            page.locator("#savedSearchStatus").get_by_text("已保存专题", exact=False).wait_for()
            search_id = int(page.locator("#savedSearchSelect").input_value())
            assert search_id > 0
            page.screenshot(path=str(screenshot_path), full_page=True)
            assert not browser_errors, "浏览器错误：\n" + "\n".join(browser_errors)
            return search_id, browser_errors
        except BaseException:
            try:
                page.screenshot(path=str(screenshot_path), full_page=True)
            except Exception:
                pass
            raise
        finally:
            browser.close()


def run_open_browser_flow(
    base_url: str,
    collection_id: int,
    saved_search_id: int,
    expected_ids: set[int],
    expected_filters: dict[str, Any],
    empty_screenshot_path: Path,
    screenshot_path: Path,
) -> tuple[list[str], int]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("Python Playwright is required to run this smoke test") from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        try:
            page = browser.new_page()
            page.on("console", lambda message: browser_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on("response", lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}") if response.status >= 500 else None)
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            page.locator(f'#savedSearchSelect option[value="{saved_search_id}"]').wait_for(state="attached")
            page.locator("#savedSearchSelect").select_option(str(saved_search_id))
            page.locator("#openSavedSearch").click()
            page.wait_for_function(
                "expected => { const ids = [...document.querySelectorAll('#clipList .clip-title')].map(item => Number(item.dataset.id)); return ids.length === expected.length && expected.every(id => ids.includes(id)); }",
                arg=sorted(expected_ids),
            )
            page.locator("#savedSearchStatus").get_by_text(
                f"已打开专题「{SEARCH_NAME}」", exact=False
            ).wait_for()
            status = page.locator("#savedSearchStatus").inner_text()
            assert f"已打开专题「{SEARCH_NAME}」" in status, status
            actual_filters = {
                "collection": int(page.locator("#collectionFilter").input_value()),
                "q": page.locator("#queryFilter").input_value(),
                "snippet_q": page.locator("#snippetQueryFilter").input_value(),
                "tags": [tag.strip() for tag in page.locator("#tagFilter").input_value().split(",") if tag.strip()],
                "source": page.locator("#sourceFilter").input_value(),
                "language": page.locator("#languageFilter").input_value(),
                "archived": page.locator("#archivedFilter").input_value(),
                "favorited_only": page.locator("#favoritedOnlyFilter").is_checked(),
            }
            assert actual_filters == expected_filters, (actual_filters, expected_filters)

            empty_filters = {**expected_filters, "q": f"{QUERY}-no-match"}
            set_filters(page, empty_filters)
            empty_message = "没有已收藏的代码片段符合筛选条件。请调整或清除筛选条件。"
            page.locator("#clipList .empty").get_by_text(empty_message, exact=True).wait_for()
            assert page.locator("#clipList .clip-title").count() == 0
            assert page.locator("#resultCount").inner_text() == "找到 0 条剪藏"
            page.locator("#savedSearchName").fill(EMPTY_SEARCH_NAME)
            page.locator("#saveCurrentSearch").click()
            page.locator("#savedSearchStatus").get_by_text("已保存专题", exact=False).wait_for()
            empty_search_id = int(page.locator("#savedSearchSelect").input_value())
            assert empty_search_id > saved_search_id

            page.reload(wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            page.locator(f'#savedSearchSelect option[value="{empty_search_id}"]').wait_for(state="attached")
            page.locator("#savedSearchSelect").select_option(str(empty_search_id))
            page.locator("#openSavedSearch").click()
            page.locator("#clipList .empty").get_by_text(empty_message, exact=True).wait_for()
            assert page.locator("#clipList .clip-title").count() == 0
            assert page.locator("#resultCount").inner_text() == "找到 0 条剪藏"
            page.locator("#savedSearchStatus").get_by_text(
                f"已打开专题「{EMPTY_SEARCH_NAME}」", exact=False
            ).wait_for()
            status = page.locator("#savedSearchStatus").inner_text()
            assert f"已打开专题「{EMPTY_SEARCH_NAME}」" in status, status
            assert page.locator("#queryFilter").input_value() == empty_filters["q"]
            page.screenshot(path=str(empty_screenshot_path), full_page=True)

            page.reload(wait_until="domcontentloaded")
            page.locator("#clipForm").wait_for(state="visible")
            page.locator(f'#savedSearchSelect option[value="{saved_search_id}"]').wait_for(state="attached")
            page.locator("#savedSearchSelect").select_option(str(saved_search_id))
            page.locator("#openSavedSearch").click()
            page.wait_for_function(
                "expected => { const ids = [...document.querySelectorAll('#clipList .clip-title')].map(item => Number(item.dataset.id)); return ids.length === expected.length && expected.every(id => ids.includes(id)); }",
                arg=sorted(expected_ids),
            )
            page.locator("#savedSearchStatus").get_by_text(
                f"已打开专题「{SEARCH_NAME}」", exact=False
            ).wait_for()
            status = page.locator("#savedSearchStatus").inner_text()
            assert f"已打开专题「{SEARCH_NAME}」" in status, status
            reopened_filters = {
                "collection": int(page.locator("#collectionFilter").input_value()),
                "q": page.locator("#queryFilter").input_value(),
                "snippet_q": page.locator("#snippetQueryFilter").input_value(),
                "tags": [tag.strip() for tag in page.locator("#tagFilter").input_value().split(",") if tag.strip()],
                "source": page.locator("#sourceFilter").input_value(),
                "language": page.locator("#languageFilter").input_value(),
                "archived": page.locator("#archivedFilter").input_value(),
                "favorited_only": page.locator("#favoritedOnlyFilter").is_checked(),
            }
            assert reopened_filters == expected_filters, (reopened_filters, expected_filters)
            page.screenshot(path=str(screenshot_path), full_page=True)
            assert not browser_errors, "浏览器错误：\n" + "\n".join(browser_errors)
            return browser_errors, empty_search_id
        except BaseException:
            try:
                page.screenshot(path=str(screenshot_path), full_page=True)
            except Exception:
                pass
            raise
        finally:
            browser.close()


def snapshot_database(database_path: Path, snapshot_path: Path) -> None:
    with sqlite3.connect(database_path) as source, sqlite3.connect(snapshot_path) as destination:
        source.backup(destination)


def verify_saved_search_database(
    database_path: Path, saved_search_id: int, expected_filters: dict[str, Any]
) -> dict[str, Any]:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT id, name, filters FROM saved_searches WHERE id = ?", (saved_search_id,)
        ).fetchone()
    assert row is not None, f"saved search {saved_search_id} is missing from {database_path}"
    saved_search = {"id": row[0], "name": row[1], "filters": json.loads(row[2])}
    assert saved_search["name"] == SEARCH_NAME, saved_search
    assert saved_search["filters"] == expected_filters, (saved_search["filters"], expected_filters)
    return saved_search


def read_clip_state(database_path: Path) -> dict[str, dict[str, Any]]:
    with sqlite3.connect(database_path) as connection:
        connection.row_factory = sqlite3.Row
        clips = {
            str(row["id"]): dict(row)
            for row in connection.execute("SELECT * FROM clips ORDER BY id")
        }
        tags: dict[str, list[str]] = {clip_id: [] for clip_id in clips}
        for row in connection.execute("SELECT clip_id, tag FROM clip_tags ORDER BY clip_id, tag"):
            tags[str(row["clip_id"])].append(str(row["tag"]))
    return {"clips": clips, "tags": tags}


def compare_clip_states(
    before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    before_ids = set(before["clips"])
    after_ids = set(after["clips"])
    added_ids = sorted(after_ids - before_ids, key=int)
    removed_ids = sorted(before_ids - after_ids, key=int)
    changed = []
    for clip_id in sorted(before_ids & after_ids, key=int):
        previous = {"clip": before["clips"][clip_id], "tags": before["tags"][clip_id]}
        current = {"clip": after["clips"][clip_id], "tags": after["tags"][clip_id]}
        if previous != current:
            changed.append({"id": int(clip_id), "before": previous, "after": current})
    return {
        "added": [
            {"id": int(clip_id), "clip": after["clips"][clip_id], "tags": after["tags"][clip_id]}
            for clip_id in added_ids
        ],
        "removed": [
            {"id": int(clip_id), "clip": before["clips"][clip_id], "tags": before["tags"][clip_id]}
            for clip_id in removed_ids
        ],
        "changed": changed,
    }


def verify_clip_database(
    database_path: Path,
    clip_id: int,
    expected_collection_id: int,
    *,
    expected_favorited: bool,
    expected_archived: bool,
) -> dict[str, Any]:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT favorite, archived FROM clips WHERE id = ?", (clip_id,)
        ).fetchone()
        collection_ids = [
            int(item[0])
            for item in connection.execute(
                "SELECT collection_id FROM clip_collections WHERE clip_id = ? ORDER BY collection_id",
                (clip_id,),
            )
        ]
    assert row is not None, f"clip {clip_id} is missing from {database_path}"
    clip_state = {
        "id": clip_id,
        "favorited": bool(row[0]),
        "archived": bool(row[1]),
        "collection_ids": collection_ids,
    }
    assert clip_state["favorited"] is expected_favorited, clip_state
    assert clip_state["archived"] is expected_archived, clip_state
    assert expected_collection_id in collection_ids, clip_state
    return clip_state


def main() -> None:
    output_dir = os.environ.get("CLIPNEST_SAVED_SEARCH_OUTPUT_DIR")
    if output_dir:
        artifact_root = Path(output_dir)
        artifact_root.mkdir(parents=True, exist_ok=True)
        artifact_dir = Path(tempfile.mkdtemp(prefix="run-", dir=artifact_root))
    else:
        artifact_dir = Path(tempfile.mkdtemp(prefix="clipnest-saved-search-views-"))
    log_path = artifact_dir / "run.log"
    with log_path.open("w", encoding="utf-8") as run_log:
        server: subprocess.Popen[bytes] | None = None
        saved_search_id: int | None = None
        database_path = artifact_dir / "clipnest.sqlite3"
        try:
            print(f"Artifacts: {artifact_dir}", file=run_log, flush=True)
            print(f"Artifacts: {artifact_dir}", flush=True)
            server, base_url = start_server(database_path, artifact_dir / "uvicorn-first.log")
            collection_id = create_collection(base_url)
            fixture_specs = [
                {"key": "target", "slug": "target", "title": f"Target {QUERY}"},
                {
                    "key": "collection",
                    "slug": "collection-near",
                    "title": f"Collection near {QUERY}",
                },
                {
                    "key": "q",
                    "slug": "query-near",
                    "title": "Query near match",
                    "include_query": False,
                },
                {
                    "key": "snippet_q",
                    "slug": "snippet-near",
                    "title": f"Snippet near {QUERY}",
                    "include_snippet_query": False,
                },
                {
                    "key": "tags",
                    "slug": "tag-near",
                    "title": f"Tag near {QUERY}",
                    "tag": "other-tag",
                },
                {
                    "key": "source",
                    "slug": "source-near",
                    "title": f"Source near {QUERY}",
                    "source": "other.example.test",
                },
                {
                    "key": "language",
                    "slug": "language-near",
                    "title": f"Language near {QUERY}",
                    "language": "javascript",
                },
                {
                    "key": "archived",
                    "slug": "archived-near",
                    "title": f"Archived near {QUERY}",
                },
                {
                    "key": "favorited_only",
                    "slug": "favorite-near",
                    "title": f"Favorite near {QUERY}",
                },
            ]
            fixture_ids, _ = create_clips_through_ui(base_url, fixture_specs)
            target_clip_id = fixture_ids["target"]
            decoys = {key: value for key, value in fixture_ids.items() if key != "target"}
            for key, clip_id in fixture_ids.items():
                configure_clip(
                    base_url,
                    clip_id,
                    collection_id=None if key == "collection" else collection_id,
                    archived=key == "archived",
                    favorited=key != "favorited_only",
                )

            expected_filters = filters_for_collection(collection_id)
            saved_search_id, _ = run_save_browser_flow(
                base_url,
                collection_id,
                target_clip_id,
                artifact_dir / "saved-search-before-restart.png",
            )
            saved_search_api = request_json(base_url, f"/api/saved-searches/{saved_search_id}")
            assert saved_search_api == {
                "id": saved_search_id,
                "name": SEARCH_NAME,
                "filters": expected_filters,
                "created_at": saved_search_api.get("created_at"),
            }, saved_search_api
            stop_server(server)
            server = None
            before_restart_database = artifact_dir / "database-before-restart.sqlite3"
            snapshot_database(database_path, before_restart_database)
            database_saved_search = verify_saved_search_database(
                before_restart_database, saved_search_id, expected_filters
            )

            server, base_url = start_server(database_path, artifact_dir / "uvicorn-after-restart.log")
            persisted_search = request_json(base_url, f"/api/saved-searches/{saved_search_id}")
            assert persisted_search["filters"] == expected_filters, persisted_search
            late_clip_ids, _ = create_clips_through_ui(
                base_url,
                [
                    {
                        "key": "late-favorite",
                        "slug": "late-favorite",
                        "title": f"Late matching favorite {QUERY}",
                    },
                    {
                        "key": "late-nonmatching-favorite",
                        "slug": "late-nonmatching-favorite",
                        "title": "Late nonmatching favorite",
                        "include_query": False,
                    },
                ],
            )
            late_clip_id = late_clip_ids["late-favorite"]
            late_nonmatching_clip_id = late_clip_ids["late-nonmatching-favorite"]
            for clip_id in late_clip_ids.values():
                configure_clip(base_url, clip_id, collection_id=collection_id, archived=False, favorited=False)
            favorite_browser_errors = favorite_clips_through_ui(
                base_url, list(late_clip_ids.values())
            )
            query = urlencode(
                {
                    "collection": collection_id,
                    "q": QUERY,
                    "snippet_q": SNIPPET_QUERY,
                    "tags": TAG,
                    "source": SOURCE,
                    "language": LANGUAGE,
                    "archived": "unarchived",
                    "favorited_only": "true",
                }
            )
            filtered = request_json(base_url, f"/api/clips?{query}")
            filtered_ids = {int(clip["id"]) for clip in filtered}
            assert filtered_ids == {target_clip_id, late_clip_id}, filtered_ids
            assert late_nonmatching_clip_id not in filtered_ids, filtered_ids
            browser_errors, empty_search_id = run_open_browser_flow(
                base_url,
                collection_id,
                saved_search_id,
                {target_clip_id, late_clip_id},
                expected_filters,
                artifact_dir / "saved-search-empty-results.png",
                artifact_dir / "saved-search-after-restart.png",
            )
            empty_filters = {**expected_filters, "q": f"{QUERY}-no-match"}
            empty_search_api = request_json(base_url, f"/api/saved-searches/{empty_search_id}")
            assert empty_search_api["name"] == EMPTY_SEARCH_NAME, empty_search_api
            assert empty_search_api["filters"] == empty_filters, empty_search_api
            late_clip_state = verify_clip_database(
                database_path,
                late_clip_id,
                collection_id,
                expected_favorited=True,
                expected_archived=False,
            )
            late_nonmatching_clip_state = verify_clip_database(
                database_path,
                late_nonmatching_clip_id,
                collection_id,
                expected_favorited=True,
                expected_archived=False,
            )
            clip_state_delta = compare_clip_states(
                read_clip_state(before_restart_database), read_clip_state(database_path)
            )
            assert {clip["id"] for clip in clip_state_delta["added"]} == {
                late_clip_id,
                late_nonmatching_clip_id,
            }, clip_state_delta
            assert not clip_state_delta["removed"] and not clip_state_delta["changed"], (
                clip_state_delta
            )
            stop_server(server)
            server = None
            after_restart_database = artifact_dir / "database-after-restart.sqlite3"
            snapshot_database(database_path, after_restart_database)
            database_saved_search = verify_saved_search_database(
                after_restart_database, saved_search_id, expected_filters
            )
            verification = {
                "database": str(database_path),
                "saved_search": database_saved_search,
                "empty_saved_search": empty_search_api,
                "target_clip_id": target_clip_id,
                "near_match_clip_ids": decoys,
                "late_matching_favorite_clip_id": late_clip_id,
                "late_nonmatching_favorite_clip_id": late_nonmatching_clip_id,
                "late_clip_state": late_clip_state,
                "late_nonmatching_clip_state": late_nonmatching_clip_state,
                "clip_state_delta_after_restart": clip_state_delta,
                "matching_result_ids_after_restart": sorted(filtered_ids),
                "browser_checks": {
                    "save_via_ui": True,
                    "reopen_after_server_restart": True,
                    "empty_saved_search_reopens_after_page_refresh": True,
                    "matching_favorite_appears": late_clip_id in filtered_ids,
                    "nonmatching_favorite_is_excluded": late_nonmatching_clip_id not in filtered_ids,
                    "favorites_added_via_ui": True,
                    "browser_errors": browser_errors + favorite_browser_errors,
                },
            }
            (artifact_dir / "database-verification.json").write_text(
                json.dumps(verification, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            message = (
                "专题烟测通过：网页保存、SQLite 重启持久化、匹配与不匹配收藏、"
                "空结果专题重开及刷新均已验证。"
            )
            print(message, file=run_log, flush=True)
            print(message)
        except BaseException:
            details = traceback.format_exc()
            print(details, file=run_log, flush=True)
            print(details, file=sys.stderr)
            raise
        finally:
            stop_server(server)
            print(f"Artifacts: {artifact_dir}", file=run_log, flush=True)
            print(f"Artifacts: {artifact_dir}", flush=True)


if __name__ == "__main__":
    main()
