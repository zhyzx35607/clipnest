from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from clipnest.collections import CollectionStore


class SnippetVersionHistoryStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "clipnest.sqlite3"
        self.store = CollectionStore(self.database)
        self.addCleanup(self.store.close)

    def _create_code_clip(
        self,
        *,
        content: str,
        title: str = "Code sample",
        language: str = "python",
        notes: str = "Original notes",
        tags: list[str] | None = None,
        collection_id: int | str | None = None,
    ) -> dict[str, object]:
        return self.store.create_clip(
            url="https://example.test/snippet",
            title=title,
            source_type="code",
            content=content,
            language=language,
            notes=notes,
            tags=tags,
            collection_id=collection_id,
        )

    def test_content_edit_records_previous_code_version(self) -> None:
        clip = self._create_code_clip(content="print('before')")
        self.assertEqual(self.store.list_clip_versions(clip["id"]), [])

        updated = self.store.update_clip(clip["id"], content="print('after')")

        self.assertEqual(updated["content"], "print('after')")
        versions = self.store.list_clip_versions(clip["id"])
        self.assertEqual(len(versions), 1)
        version = versions[0]
        self.assertEqual(version["clip_id"], clip["id"])
        self.assertEqual(version["content"], "print('before')")
        self.assertEqual(version["title"], "Code sample")
        self.assertEqual(version["language"], "python")
        self.assertEqual(version["notes"], "Original notes")
        self.assertEqual(
            self.store.get_clip_version(clip["id"], version["id"]), version
        )

    def test_unchanged_code_edit_does_not_create_a_version(self) -> None:
        clip = self._create_code_clip(content="print('same')")

        updated = self.store.update_clip(
            clip["id"],
            title="Code sample",
            content="print('same')",
            notes="Original notes",
            language="python",
        )

        self.assertEqual(updated["content"], "print('same')")
        self.assertEqual(self.store.list_clip_versions(clip["id"]), [])

    def test_restore_snapshots_current_content_and_retains_selected_version(self) -> None:
        clip = self._create_code_clip(content="print('first')")
        self.store.update_clip(clip["id"], content="print('second')")
        selected = self.store.list_clip_versions(clip["id"])[0]

        restored = self.store.restore_clip_version(clip["id"], selected["id"])

        self.assertEqual(restored["content"], "print('first')")
        versions = self.store.list_clip_versions(clip["id"])
        versions_by_id = {version["id"]: version for version in versions}
        self.assertIn(selected["id"], versions_by_id)
        self.assertEqual(versions_by_id[selected["id"]], selected)
        self.assertEqual(
            self.store.get_clip_version(clip["id"], selected["id"]), selected
        )
        self.assertEqual(
            {version["content"] for version in versions},
            {"print('first')", "print('second')"},
        )

    def test_empty_code_content_can_be_versioned_retrieved_and_restored(self) -> None:
        clip = self._create_code_clip(content="")
        self.assertEqual(self.store.list_clip_versions(clip["id"]), [])

        self.store.update_clip(clip["id"], content="print('not empty')")
        empty_version = self.store.list_clip_versions(clip["id"])[0]
        self.assertEqual(empty_version["content"], "")
        self.assertEqual(
            self.store.get_clip_version(clip["id"], empty_version["id"])["content"],
            "",
        )

        restored = self.store.restore_clip_version(clip["id"], empty_version["id"])

        self.assertEqual(restored["content"], "")
        self.assertEqual(
            {version["content"] for version in self.store.list_clip_versions(clip["id"])},
            {"", "print('not empty')"},
        )

    def test_non_code_clip_edits_do_not_create_versions(self) -> None:
        text_clip = self.store.create_clip(
            source_type="text", title="Saved text", content="before"
        )
        web_clip = self.store.create_clip(
            url="https://example.test/article",
            title="Saved page",
            content="before",
        )

        self.store.update_clip(text_clip["id"], content="after")
        self.store.update_clip(web_clip["id"], content="after")

        self.assertEqual(self.store.list_clip_versions(text_clip["id"]), [])
        self.assertEqual(self.store.list_clip_versions(web_clip["id"]), [])

    def test_restore_preserves_current_tags_and_collection_membership(self) -> None:
        original_collection = self.store.create_collection("Original collection")
        additional_collection = self.store.create_collection("Additional collection")
        clip = self._create_code_clip(
            content="print('before')",
            tags=["original-tag"],
            collection_id=original_collection["id"],
        )
        self.store.add_clip(additional_collection["id"], clip["id"])
        self.store.update_clip(clip["id"], content="print('after')")
        self.store.update_clip(clip["id"], tags=["current-tag"])
        selected = self.store.list_clip_versions(clip["id"])[0]

        self.store.restore_clip_version(clip["id"], selected["id"])
        restored = self.store.get_clip(clip["id"])

        self.assertEqual(restored["content"], "print('before')")
        self.assertEqual(restored["tags"], ["current-tag"])
        self.assertEqual(
            set(restored["collection_ids"]),
            {original_collection["id"], additional_collection["id"]},
        )


if __name__ == "__main__":
    unittest.main()
