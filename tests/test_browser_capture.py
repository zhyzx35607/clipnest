"""浏览器网页正文剪藏的 API 集成检查。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app


class BrowserCaptureTests(unittest.TestCase):
    def test_captured_page_body_is_saved_listed_opened_and_searchable(self) -> None:
        content = (
            "冷链交接记录：到货后先核对封签，再记录箱内温度。"
            "本次追踪编号为 CN-4821-ZX。"
        )

        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    response = client.post(
                        "/api/clips",
                        json={
                            "url": "https://dispatch.example.test/handbook",
                            "title": "冷链交接手册",
                            "content": content,
                            "source_type": "web",
                            "send_to_inbox": True,
                        },
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                    saved = response.json()
                    clip_id = saved["id"]

                    listed = client.get("/api/clips").json()
                    self.assertIn(clip_id, [clip["id"] for clip in listed])
                    self.assertEqual(
                        next(clip for clip in listed if clip["id"] == clip_id)["content"],
                        content,
                    )

                    detail_response = client.get(f"/api/clips/{clip_id}")
                    self.assertEqual(detail_response.status_code, 200)
                    detail = detail_response.json()
                    self.assertEqual(detail["url"], "https://dispatch.example.test/handbook")
                    self.assertEqual(detail["title"], "冷链交接手册")
                    self.assertEqual(detail["content"], content)

                    search_response = client.get(
                        "/api/clips", params={"q": "CN-4821-ZX"}
                    )
                    self.assertEqual(search_response.status_code, 200)
                    self.assertEqual(
                        [clip["id"] for clip in search_response.json()], [clip_id]
                    )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()


if __name__ == "__main__":
    unittest.main()
