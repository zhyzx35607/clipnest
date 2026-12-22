"""Selected-link accessibility checks through the clips API."""

from __future__ import annotations

import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import clipnest.app as app_module
from clipnest.app import create_app


class LinkHealthAPITests(unittest.TestCase):
    def test_checks_only_selected_links_and_exports_failures_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    available_url = "https://example.test/available"
                    unavailable_url = "https://example.test/fail?x=comma,value"
                    unsupported_url = "ftp://example.test/archive"
                    unselected_url = "https://example.test/unselected"
                    unavailable_title = 'Unavailable, "reference"'

                    available = self._create_clip(
                        client,
                        title="Available link",
                        url=available_url,
                        source_type="link",
                    )
                    unavailable = self._create_clip(
                        client,
                        title=unavailable_title,
                        url=unavailable_url,
                        source_type="link",
                    )
                    unsupported = self._create_clip(
                        client,
                        title="Unsupported address",
                        url="https://example.test/legacy-address",
                        source_type="link",
                    )
                    unselected = self._create_clip(
                        client,
                        title="Unselected link",
                        url=unselected_url,
                        source_type="link",
                    )
                    non_link = self._create_clip(
                        client,
                        title="Code snippet",
                        source_type="code",
                        content="print('not a link')",
                    )

                    store = app.state.collection_store
                    with store._connection:
                        store._connection.execute(
                            "UPDATE clips SET url = ? WHERE id = ?",
                            (unsupported_url, unsupported["id"]),
                        )
                    before_response = client.get("/api/clips")
                    self.assertEqual(before_response.status_code, 200)
                    before_values = self._title_url_values(before_response.json())
                    changes_before_request = store._connection.total_changes

                    def fake_check(url: str) -> dict[str, object]:
                        if url == available_url:
                            return {
                                "accessible": True,
                                "status_code": 204,
                                "error": None,
                            }
                        if url == unavailable_url:
                            return {
                                "accessible": False,
                                "status_code": 503,
                                "error": "HTTP 请求失败（状态码 503）",
                            }
                        if url == unsupported_url:
                            return {
                                "accessible": False,
                                "status_code": None,
                                "error": "仅支持有效的 HTTP 或 HTTPS 链接",
                            }
                        self.fail(f"unexpected URL checked: {url}")

                    with patch.object(
                        app_module,
                        "check_url_accessibility",
                        side_effect=fake_check,
                    ) as check_url:
                        response = client.post(
                            "/api/clips/link-health",
                            json={
                                "clip_ids": [
                                    available["id"],
                                    unavailable["id"],
                                    unsupported["id"],
                                    non_link["id"],
                                ]
                            },
                        )

                    self.assertEqual(response.status_code, 200, response.text)
                    result = response.json()
                    results = result["results"]
                    self.assertEqual(
                        {entry["id"] for entry in results},
                        {available["id"], unavailable["id"], unsupported["id"]},
                    )
                    result_by_id = {entry["id"]: entry for entry in results}
                    self.assertEqual(
                        {
                            key: result_by_id[available["id"]][key]
                            for key in ("title", "url", "accessible", "status_code")
                        },
                        {
                            "title": "Available link",
                            "url": available_url,
                            "accessible": True,
                            "status_code": 204,
                        },
                    )
                    self.assertEqual(
                        {
                            key: result_by_id[unavailable["id"]][key]
                            for key in ("title", "url", "accessible", "status_code")
                        },
                        {
                            "title": unavailable_title,
                            "url": unavailable_url,
                            "accessible": False,
                            "status_code": 503,
                        },
                    )
                    self.assertEqual(result["failed_count"], 2)
                    self.assertEqual(
                        {call.args[0] for call in check_url.call_args_list},
                        {available_url, unavailable_url, unsupported_url},
                    )
                    self.assertNotIn(unselected["id"], result_by_id)
                    self.assertNotIn(non_link["id"], result_by_id)
                    self.assertFalse(result_by_id[unsupported["id"]]["accessible"])
                    self.assertIsNone(result_by_id[unsupported["id"]]["status_code"])

                    failed_csv = result["failed_csv"]
                    self.assertTrue(failed_csv.startswith("\ufeff"))
                    self.assertIn('"Unavailable, ""reference"""', failed_csv)
                    self.assertIn(f'"{unavailable_url}"', failed_csv)
                    self.assertNotIn(available_url, failed_csv)
                    csv_rows = list(csv.reader(io.StringIO(failed_csv.lstrip("\ufeff"))))
                    self.assertEqual(
                        csv_rows,
                        [
                            ["标题", "网址", "状态码", "错误原因"],
                            [
                                unavailable_title,
                                unavailable_url,
                                "503",
                                "HTTP 请求失败（状态码 503）",
                            ],
                            [
                                "Unsupported address",
                                unsupported_url,
                                "",
                                "仅支持有效的 HTTP 或 HTTPS 链接",
                            ],
                        ],
                    )

                    after_response = client.get("/api/clips")
                    self.assertEqual(after_response.status_code, 200)
                    after_values = self._title_url_values(after_response.json())
                    self.assertEqual(after_values, before_values)
                    self.assertEqual(
                        store._connection.total_changes, changes_before_request
                    )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_empty_selection_returns_empty_report_and_skips_missing_clip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    with patch.object(
                        app_module, "check_url_accessibility"
                    ) as check_url:
                        empty_response = client.post(
                            "/api/clips/link-health", json={"clip_ids": []}
                        )
                        self.assertEqual(
                            empty_response.status_code, 200, empty_response.text
                        )
                        empty_result = empty_response.json()
                        self.assertEqual(empty_result["results"], [])
                        self.assertEqual(empty_result["failed_count"], 0)
                        self.assertEqual(
                            empty_result["failed_csv"],
                            "\ufeff标题,网址,状态码,错误原因\r\n",
                        )

                        missing_response = client.post(
                            "/api/clips/link-health", json={"clip_ids": [999999]}
                        )
                    self.assertEqual(missing_response.status_code, 200)
                    self.assertEqual(missing_response.json()["results"], [])
                    check_url.assert_not_called()
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    @staticmethod
    def _create_clip(
        client: TestClient,
        *,
        title: str,
        source_type: str,
        url: str | None = None,
        content: str | None = None,
    ) -> dict[str, object]:
        response = client.post(
            "/api/clips",
            json={
                "title": title,
                "source_type": source_type,
                "url": url,
                "content": content,
            },
        )
        if response.status_code != 201:
            raise AssertionError(response.text)
        return response.json()

    @staticmethod
    def _title_url_values(clips: list[dict[str, object]]) -> dict[int, tuple[object, object]]:
        return {
            int(clip["id"]): (clip.get("title"), clip.get("url")) for clip in clips
        }
