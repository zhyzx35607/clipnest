#!/usr/bin/env python3
"""Exercise selected-link health checks against local HTTP fixtures."""

from __future__ import annotations

import csv
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from typing import Any
from urllib.request import urlopen

from smoke_bulk_url_capture import request_json, start_server, stop_server


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "examples" / "link_health" / "fixtures.json"
CSV_HEADERS = ["标题", "网址", "状态码", "错误原因"]


def load_fixtures() -> list[dict[str, Any]]:
    with FIXTURE_PATH.open(encoding="utf-8") as fixture_file:
        fixtures = json.load(fixture_file).get("clips")
    assert isinstance(fixtures, list) and len(fixtures) == 2, fixtures
    assert {fixture.get("key") for fixture in fixtures} == {"accessible", "missing"}, (
        fixtures
    )
    return fixtures


def start_fixture_server(
    fixtures: list[dict[str, Any]],
) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    routes = {
        fixture["path"]: int(fixture["status_code"])
        for fixture in fixtures
    }

    class FixtureHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status_code = routes.get(self.path, 404)
            body = b"local link health fixture"
            self.send_response(status_code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format_string: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fixture_base_url = f"http://127.0.0.1:{server.server_port}"
    return server, thread, fixture_base_url


def stop_fixture_server(
    server: ThreadingHTTPServer, thread: threading.Thread
) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    assert not thread.is_alive(), "本地链接夹具服务未能停止"


def get_html(base_url: str, path: str) -> str:
    with urlopen(f"{base_url}{path}", timeout=10) as response:
        return response.read().decode("utf-8")


def create_fixture_clips(
    base_url: str,
    fixture_base_url: str,
    fixtures: list[dict[str, Any]],
) -> dict[str, int]:
    clip_ids: dict[str, int] = {}
    for fixture in fixtures:
        key = str(fixture["key"])
        created = request_json(
            base_url,
            "/api/clips",
            method="POST",
            payload={
                "title": fixture["title"],
                "url": f"{fixture_base_url}{fixture['path']}",
            },
        )
        assert isinstance(created, dict), created
        clip_id = created.get("id")
        assert isinstance(clip_id, int), created
        clip_ids[key] = clip_id
    return clip_ids


def verify_ui(base_url: str) -> None:
    page = get_html(base_url, "/")
    assert "检查已选链接" in page, "首页未呈现已选链接健康检查入口"
    assert "CSV" in page and "失败" in page, "首页未呈现失败链接 CSV 入口"


def verify_link_health(
    base_url: str,
    fixture_base_url: str,
    fixtures: list[dict[str, Any]],
) -> None:
    clip_ids = create_fixture_clips(
        base_url,
        fixture_base_url=fixture_base_url,
        fixtures=fixtures,
    )
    before = request_json(base_url, "/api/clips")
    assert isinstance(before, list), before

    response = request_json(
        base_url,
        "/api/clips/link-health",
        method="POST",
        payload={"clip_ids": [clip_ids[fixture["key"]] for fixture in fixtures]},
    )
    assert isinstance(response, dict), response
    assert response.get("checked_count") == len(fixtures), response
    assert response.get("failed_count") == 1, response

    result_by_id = {result.get("id"): result for result in response.get("results", [])}
    assert set(result_by_id) == set(clip_ids.values()), response
    fixtures_by_key = {str(fixture["key"]): fixture for fixture in fixtures}
    accessible = result_by_id[clip_ids["accessible"]]
    assert accessible.get("accessible") is True, accessible
    assert accessible.get("status_code") == fixtures_by_key["accessible"]["status_code"], (
        accessible
    )
    assert accessible.get("error") is None, accessible

    missing = result_by_id[clip_ids["missing"]]
    assert missing.get("accessible") is False, missing
    assert missing.get("status_code") == fixtures_by_key["missing"]["status_code"], (
        missing
    )
    assert missing.get("error"), missing

    failed_csv = response.get("failed_csv")
    assert isinstance(failed_csv, str), response
    assert failed_csv.startswith("\ufeff"), "失败链接 CSV 缺少 UTF-8 BOM"
    assert failed_csv.encode("utf-8").startswith(b"\xef\xbb\xbf"), failed_csv
    csv_rows = list(csv.reader(StringIO(failed_csv.removeprefix("\ufeff"))))
    assert csv_rows[0] == CSV_HEADERS, csv_rows
    assert len(csv_rows) == 2, csv_rows
    assert csv_rows[1][0] == missing.get("title"), csv_rows
    assert csv_rows[1][1] == missing.get("url"), csv_rows
    assert csv_rows[1][2] == str(fixtures_by_key["missing"]["status_code"]), csv_rows
    assert csv_rows[1][3] == missing.get("error"), csv_rows
    assert accessible.get("title") not in failed_csv, failed_csv
    assert accessible.get("url") not in failed_csv, failed_csv

    after = request_json(base_url, "/api/clips")
    assert after == before, "链接健康检查修改了已保存剪藏"


def main() -> None:
    fixtures = load_fixtures()
    fixture_server, fixture_thread, fixture_base_url = start_fixture_server(fixtures)
    try:
        with tempfile.TemporaryDirectory(prefix="clipnest-link-health-") as temp_dir:
            server, base_url = start_server(Path(temp_dir) / "smoke.sqlite3")
            try:
                verify_ui(base_url)
                verify_link_health(base_url, fixture_base_url, fixtures)
            finally:
                stop_server(server)
    finally:
        stop_fixture_server(fixture_server, fixture_thread)
    print("链接健康冒烟检查通过：本地 HTTP 200/404 检查及失败 CSV 验证成功。")


if __name__ == "__main__":
    main()
