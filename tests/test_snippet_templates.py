"""Small functional checks for reusable fill-in templates."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app
from clipnest.snippet_templates import (
    SnippetTemplateStore,
    extract_fields,
    fill_template,
    missing_fields,
)


class SnippetTemplateTests(unittest.TestCase):
    def test_repeated_fields_are_extracted_once_and_filled_everywhere(self) -> None:
        body = "{{姓名}}，{{项目}}已于{{日期}}发布。{{姓名}}，欢迎体验{{项目}}。"

        self.assertEqual(extract_fields(body), ["姓名", "项目", "日期"])
        self.assertEqual(
            fill_template(body, {"姓名": "林晓", "项目": "ClipNest", "日期": "12月11日"}),
            "林晓，ClipNest已于12月11日发布。林晓，欢迎体验ClipNest。",
        )

    def test_missing_fields_preserve_order_and_treat_blank_values_as_missing(self) -> None:
        body = "{{项目}} / {{姓名}} / {{项目}} / {{日期}}"

        self.assertEqual(
            missing_fields(
                body,
                {"项目": "ClipNest", "姓名": "  ", "日期": ""},
            ),
            ["姓名", "日期"],
        )
        self.assertEqual(missing_fields(body, {"项目": 123}), ["项目", "姓名", "日期"])

    def test_render_and_save_template_validate_fields_and_preserve_source_clip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    content = 'print("{{姓名}} / {{项目}}")\n'
                    created = client.post(
                        "/api/clips",
                        json={
                            "title": "Template source",
                            "source_type": "code",
                            "content": content,
                            "language": "python",
                        },
                    )
                    self.assertEqual(created.status_code, 201, created.text)
                    source_id = created.json()["id"]

                    favorited = client.patch(
                        f"/api/clips/{source_id}/favorite",
                        json={"favorited": True},
                    )
                    self.assertEqual(favorited.status_code, 200, favorited.text)

                    converted = client.post(f"/api/clips/{source_id}/template", json={})
                    self.assertEqual(converted.status_code, 201, converted.text)
                    template_id = converted.json()["id"]

                    updated = client.patch(
                        f"/api/clips/{source_id}",
                        json={"content": 'print("changed")\n'},
                    )
                    self.assertEqual(updated.status_code, 200, updated.text)
                    source_before_save = client.get(f"/api/clips/{source_id}").json()
                    versions_before_save = client.get(
                        f"/api/clips/{source_id}/versions"
                    ).json()

                    rendered = client.post(
                        f"/api/templates/{template_id}/render",
                        json={"values": {"姓名": "林晓", "项目": "  "}},
                    )
                    self.assertEqual(rendered.status_code, 200, rendered.text)
                    self.assertEqual(rendered.json()["fields"], ["姓名", "项目"])
                    self.assertEqual(rendered.json()["missing"], ["项目"])
                    self.assertEqual(rendered.json()["text"], 'print("林晓 /   ")\n')

                    incomplete = client.post(
                        f"/api/templates/{template_id}/clips",
                        json={"values": {"姓名": "林晓", "项目": ""}},
                    )
                    self.assertEqual(incomplete.status_code, 422, incomplete.text)
                    self.assertIn("项目", incomplete.json()["detail"])

                    saved = client.post(
                        f"/api/templates/{template_id}/clips",
                        json={
                            "values": {"姓名": "林晓", "项目": "ClipNest"},
                            "title": "Filled template",
                        },
                    )
                    self.assertEqual(saved.status_code, 201, saved.text)
                    self.assertEqual(saved.json()["source_type"], "text")
                    self.assertEqual(saved.json()["content"], 'print("林晓 / ClipNest")')

                    self.assertEqual(
                        client.get(f"/api/clips/{source_id}").json(), source_before_save
                    )
                    self.assertEqual(
                        client.get(f"/api/clips/{source_id}/versions").json(),
                        versions_before_save,
                    )

                    missing_template = client.post(
                        "/api/templates/999/render", json={"values": {}}
                    )
                    self.assertEqual(missing_template.status_code, 404)
                    missing_clip = client.get("/api/clips/999")
                    self.assertEqual(missing_clip.status_code, 404)
            finally:
                for store_name in ("snippet_template_store", "collection_store"):
                    store = getattr(app.state, store_name, None)
                    if store is not None:
                        store.close()

    def test_template_can_be_edited_searched_and_reopened(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "clipnest.sqlite3"
            store = SnippetTemplateStore(database)
            saved = store.create_template(
                "发布通知", "{{姓名}}，{{项目}}已发布。{{姓名}}，欢迎使用。", source_clip_id=7
            )
            store.update_template(
                saved["id"], "新版通知", "{{姓名}}，{{项目}}将在{{日期}}发布。"
            )
            store.close()

            reopened = SnippetTemplateStore(database)
            try:
                result = reopened.get_template(saved["id"])
                self.assertEqual(result["name"], "新版通知")
                self.assertEqual(result["fields"], ["姓名", "项目", "日期"])
                self.assertEqual(reopened.list_templates("新版"), [result])
                self.assertEqual(
                    fill_template(
                        result["body"],
                        {"姓名": "林晓", "项目": "ClipNest", "日期": "12月11日"},
                    ),
                    "林晓，ClipNest将在12月11日发布。",
                )
            finally:
                reopened.close()

    def test_converting_clip_preserves_body_whitespace_and_favorite_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    content = '\n    print("{{message}}")\n\n'
                    created = client.post(
                        "/api/clips",
                        json={
                            "title": "Whitespace-preserving snippet",
                            "source_type": "code",
                            "content": content,
                            "language": "python",
                        },
                    )
                    self.assertEqual(created.status_code, 201, created.text)
                    clip_id = created.json()["id"]

                    favorite = client.patch(
                        f"/api/clips/{clip_id}/favorite",
                        json={"favorited": True},
                    )
                    self.assertEqual(favorite.status_code, 200, favorite.text)

                    converted = client.post(f"/api/clips/{clip_id}/template", json={})
                    self.assertEqual(converted.status_code, 201, converted.text)
                    self.assertEqual(converted.json()["body"], content)
                    self.assertEqual(converted.json()["source_clip_id"], clip_id)

                    original = client.get(f"/api/clips/{clip_id}")
                    self.assertEqual(original.status_code, 200, original.text)
                    self.assertEqual(original.json()["content"], content)
                    self.assertTrue(original.json()["favorited"])
            finally:
                for store_name in ("snippet_template_store", "collection_store"):
                    store = getattr(app.state, store_name, None)
                    if store is not None:
                        store.close()


if __name__ == "__main__":
    unittest.main()
