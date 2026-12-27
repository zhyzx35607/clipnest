"""Persistence for saved clips, tags, and user collections."""

from __future__ import annotations

from contextlib import contextmanager
import json
import re
import secrets
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit


class CollectionStore:
    """Store ClipNest data in a local SQLite database."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:" and not self.database_path.startswith("file:"):
            self.database_path = str(Path(self.database_path).expanduser())
        if self.database_path != ":memory:" and not self.database_path.startswith("file:"):
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._transaction_depth = 0
        self._connection = sqlite3.connect(
            self.database_path,
            check_same_thread=False,
            uri=self.database_path.startswith("file:"),
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.create_function(
            "unicode_casefold", 1, self._unicode_casefold, deterministic=True
        )
        self._create_schema()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run related store writes atomically, supporting nested store methods."""
        with self._lock:
            is_nested = self._transaction_depth > 0
            savepoint = f"clipnest_{self._transaction_depth}"
            if is_nested:
                self._connection.execute(f"SAVEPOINT {savepoint}")
            else:
                self._connection.execute("BEGIN IMMEDIATE")
            self._transaction_depth += 1
            try:
                yield
            except BaseException:
                if is_nested:
                    self._connection.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self._connection.execute(f"RELEASE SAVEPOINT {savepoint}")
                else:
                    self._connection.rollback()
                raise
            else:
                if is_nested:
                    self._connection.execute(f"RELEASE SAVEPOINT {savepoint}")
                else:
                    self._connection.commit()
            finally:
                self._transaction_depth -= 1

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def create_clip(
        self,
        url: str | None = None,
        title: str | None = None,
        tags: list[str] | tuple[str, ...] | None = None,
        content: str | None = None,
        source_type: str = "web",
        send_to_inbox: bool = False,
        notes: str = "",
        collection_id: int | str | None = None,
        language: str | None = None,
    ) -> dict[str, object]:
        source_type = source_type.strip().lower() if isinstance(source_type, str) else ""
        if source_type not in {"web", "link", "text", "code"}:
            raise ValueError("剪藏类型必须是 web、link、text 或 code")
        if content is not None and not isinstance(content, str):
            raise ValueError("剪藏内容必须是字符串")
        normalized_content = content if isinstance(content, str) else ""
        if source_type != "code":
            normalized_content = normalized_content.strip()
        if language is not None and not isinstance(language, str):
            raise ValueError("语言标记必须是字符串")
        normalized_language = (language.strip() or None) if language is not None else None
        if title is not None and not isinstance(title, str):
            raise ValueError("标题必须是字符串")
        if not isinstance(notes, str):
            raise ValueError("备注必须是字符串")
        if not isinstance(send_to_inbox, bool):
            raise ValueError("收件箱选项必须是布尔值")
        if url is not None and not isinstance(url, str):
            raise ValueError("链接必须是字符串")
        if url and url.strip():
            normalized_url, source_domain = self._normalize_url(url)
        elif source_type in {"text", "code"} and normalized_content.strip():
            normalized_url, source_domain = "", ""
        else:
            raise ValueError("请提供有效的 http 或 https 链接，或文字内容")
        normalized_tags = self._normalize_tags(tags)
        normalized_notes = notes.strip()
        normalized_collection_id = (
            self._normalize_id(collection_id) if collection_id is not None else None
        )
        display_title = (title or "").strip() or normalized_url
        created_at = self._now()

        with self.transaction():
            if normalized_collection_id is not None:
                self._require_collection(normalized_collection_id)
            cursor = self._connection.execute(
                "INSERT INTO clips (url, title, source_domain, created_at, content, language, "
                "source_type, notes, updated_at, in_inbox, bundle_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    normalized_url,
                    display_title,
                    source_domain,
                    created_at,
                    normalized_content,
                    normalized_language,
                    source_type,
                    normalized_notes,
                    created_at,
                    int(bool(send_to_inbox)),
                    str(uuid.uuid4()),
                ),
            )
            clip_id = cursor.lastrowid
            self._connection.executemany(
                "INSERT INTO clip_tags (clip_id, tag) VALUES (?, ?)",
                ((clip_id, tag) for tag in normalized_tags),
            )
            if normalized_collection_id is not None:
                self._connection.execute(
                    "INSERT INTO clip_collections "
                    "(collection_id, clip_id, position) VALUES (?, ?, ?)",
                    (
                        normalized_collection_id,
                        clip_id,
                        self._next_collection_position(normalized_collection_id),
                    ),
                )
                self._connection.execute(
                    "UPDATE collections SET updated_at = ? WHERE id = ?",
                    (self._now(), normalized_collection_id),
                )
            return self._get_clip(clip_id)

    def create_image_clip(
        self,
        title: str | None,
        image_data: bytes | bytearray | memoryview,
        mime_type: str,
        filename: str,
        collection_id: int | str | None = None,
    ) -> dict[str, object]:
        if not isinstance(image_data, (bytes, bytearray, memoryview)) or not image_data:
            raise ValueError("图片内容不能为空")
        if not isinstance(mime_type, str):
            raise ValueError("图片类型无效")
        normalized_mime_type = mime_type.split(";", 1)[0].strip().lower()
        if not normalized_mime_type.startswith("image/"):
            raise ValueError("只支持图片文件")
        if not isinstance(filename, str):
            raise ValueError("图片文件名无效")
        normalized_filename = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not normalized_filename:
            raise ValueError("图片文件名不能为空")
        if title is not None and not isinstance(title, str):
            raise ValueError("标题必须是字符串")
        normalized_title = (title or "").strip() or normalized_filename
        normalized_collection_id = (
            self._normalize_id(collection_id) if collection_id is not None else None
        )
        created_at = self._now()

        with self._lock, self._connection:
            if normalized_collection_id is not None:
                self._require_collection(normalized_collection_id)
            cursor = self._connection.execute(
                "INSERT INTO clips (url, title, source_domain, created_at, content, source_type, "
                "notes, updated_at, in_inbox, bundle_id) "
                "VALUES ('', ?, '', ?, '', 'image', '', ?, 0, ?)",
                (normalized_title, created_at, created_at, str(uuid.uuid4())),
            )
            clip_id = cursor.lastrowid
            self._connection.execute(
                "INSERT INTO clip_images (clip_id, image_data, mime_type, filename) "
                "VALUES (?, ?, ?, ?)",
                (clip_id, bytes(image_data), normalized_mime_type, normalized_filename),
            )
            if normalized_collection_id is not None:
                self._connection.execute(
                    "INSERT INTO clip_collections "
                    "(collection_id, clip_id, position) VALUES (?, ?, ?)",
                    (
                        normalized_collection_id,
                        clip_id,
                        self._next_collection_position(normalized_collection_id),
                    ),
                )
                self._connection.execute(
                    "UPDATE collections SET updated_at = ? WHERE id = ?",
                    (self._now(), normalized_collection_id),
                )
            return self._get_clip(clip_id)

    def import_code_clip(
        self,
        bundle_id: str,
        title: str,
        content: str,
        language: str | None,
        tags: list[str] | tuple[str, ...] | None = None,
        url: str = "",
        notes: str = "",
        favorited: bool | None = None,
    ) -> tuple[str, dict[str, object]]:
        """Import a code clip by stable bundle identity, without overwriting local data."""
        normalized_bundle_id = self._normalize_bundle_id(bundle_id)
        if not isinstance(title, str) or not title.strip():
            raise ValueError("代码片段标题不能为空")
        if not isinstance(content, str):
            raise ValueError("代码片段正文必须是字符串")
        if language is not None and not isinstance(language, str):
            raise ValueError("语言标记必须是字符串")
        if not isinstance(url, str):
            raise ValueError("链接必须是字符串")
        if not isinstance(notes, str):
            raise ValueError("备注必须是字符串")
        if favorited is not None and not isinstance(favorited, bool):
            raise ValueError("收藏状态必须是布尔值")
        normalized_title = title.strip()
        normalized_language = (language.strip() or None) if language is not None else None
        normalized_tags = sorted(
            self._normalize_tags(tags), key=lambda tag: (tag.casefold(), tag)
        )
        normalized_url, source_domain = (
            self._normalize_url(url) if url.strip() else ("", "")
        )
        normalized_notes = notes.strip()

        with self._lock, self._connection:
            existing = self._connection.execute(
                "SELECT * FROM clips WHERE bundle_id = ?", (normalized_bundle_id,)
            ).fetchone()
            if existing is not None:
                clip = self._clip_dict(existing)
                same_content = (
                    self._is_code_source_type(str(clip["source_type"]))
                    and clip["title"] == normalized_title
                    and clip["content"] == content
                    and clip["language"] == normalized_language
                    and sorted(
                        clip["tags"], key=lambda tag: (tag.casefold(), tag)
                    )
                    == normalized_tags
                    and clip["url"] == normalized_url
                    and clip["notes"] == normalized_notes
                    and (
                        favorited is None
                        or clip["favorited"] is favorited
                    )
                )
                return ("skipped" if same_content else "conflict", clip)

            created_at = self._now()
            cursor = self._connection.execute(
                "INSERT INTO clips (url, title, source_domain, created_at, content, language, "
                "source_type, notes, updated_at, in_inbox, favorite, bundle_id) "
                "VALUES (?, ?, ?, ?, ?, ?, 'code', ?, ?, 0, ?, ?)",
                (
                    normalized_url,
                    normalized_title,
                    source_domain,
                    created_at,
                    content,
                    normalized_language,
                    normalized_notes,
                    created_at,
                    int(favorited is True),
                    normalized_bundle_id,
                ),
            )
            clip_id = cursor.lastrowid
            self._connection.executemany(
                "INSERT INTO clip_tags (clip_id, tag) VALUES (?, ?)",
                ((clip_id, tag) for tag in normalized_tags),
            )
            return "imported", self._get_clip(clip_id)

    def inspect_bundle_clip(
        self,
        bundle_id: str,
        title: str,
        content: str,
        language: str | None,
        tags: list[str] | tuple[str, ...] | None = None,
        url: str = "",
        notes: str = "",
        favorited: bool | None = None,
    ) -> tuple[str, dict[str, object] | None]:
        """Classify a code clip import without changing the database."""
        normalized_bundle_id = self._normalize_bundle_id(bundle_id)
        normalized_title = title.strip() if isinstance(title, str) else ""
        normalized_language = (language.strip() or None) if isinstance(language, str) else None
        normalized_tags = sorted(
            self._normalize_tags(tags), key=lambda tag: (tag.casefold(), tag)
        )
        normalized_url, _ = (
            self._normalize_url(url)
            if isinstance(url, str) and url.strip()
            else ("", "")
        )
        normalized_notes = notes.strip() if isinstance(notes, str) else ""
        if favorited is not None and not isinstance(favorited, bool):
            raise ValueError("收藏状态必须是布尔值")
        with self._lock:
            existing = self._connection.execute(
                "SELECT * FROM clips WHERE bundle_id = ?", (normalized_bundle_id,)
            ).fetchone()
            if existing is None:
                return "ready", None
            clip = self._clip_dict(existing)
            same_content = (
                self._is_code_source_type(str(clip["source_type"]))
                and clip["title"] == normalized_title
                and clip["content"] == content
                and clip["language"] == normalized_language
                and sorted(
                    clip["tags"], key=lambda tag: (tag.casefold(), tag)
                )
                == normalized_tags
                and clip["url"] == normalized_url
                and clip["notes"] == normalized_notes
                and (
                    favorited is None
                    or clip["favorited"] is favorited
                )
            )
            return ("skipped" if same_content else "conflict"), clip

    def get_clip_image(self, clip_id: int | str) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        with self._lock:
            row = self._connection.execute(
                "SELECT image_data, mime_type, filename FROM clip_images WHERE clip_id = ?",
                (normalized_id,),
            ).fetchone()
            if row is None:
                self._require_clip(normalized_id)
                raise LookupError("这条剪藏没有图片")
            return {
                "image_data": bytes(row["image_data"]),
                "mime_type": row["mime_type"],
                "filename": row["filename"],
            }

    def list_inbox(self) -> list[dict[str, object]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM clips WHERE in_inbox = 1 AND completed_at IS NULL "
                "ORDER BY created_at, id"
            ).fetchall()
            return [self._clip_dict(row) for row in rows]

    def inbox_count(self) -> int:
        with self._lock:
            row = self._connection.execute(
                "SELECT COUNT(*) FROM clips WHERE in_inbox = 1 AND completed_at IS NULL"
            ).fetchone()
            return row[0]

    def update_clip(
        self,
        clip_id: int | str,
        title: str | None = None,
        tags: list[str] | tuple[str, ...] | None = None,
        notes: str | None = None,
        content: str | None = None,
        language: str | None = None,
        collection_id: int | str | None = None,
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        if title is not None and not isinstance(title, str):
            raise ValueError("标题必须是字符串")
        if notes is not None and not isinstance(notes, str):
            raise ValueError("备注必须是字符串")
        if content is not None and not isinstance(content, str):
            raise ValueError("剪藏内容必须是字符串")
        if language is not None and not isinstance(language, str):
            raise ValueError("语言标记必须是字符串")
        normalized_tags = self._normalize_tags(tags) if tags is not None else None
        normalized_language = (language.strip() or None) if language is not None else None
        normalized_collection_id = (
            self._normalize_id(collection_id) if collection_id is not None else None
        )
        with self.transaction():
            self._require_clip(normalized_id)
            current = self._connection.execute(
                "SELECT * FROM clips WHERE id = ?", (normalized_id,)
            ).fetchone()
            clip_source_type = current["source_type"]
            if normalized_collection_id is not None:
                self._require_collection(normalized_collection_id)
            now = self._now()
            updates: list[str] = []
            values: list[object] = []
            next_title = title.strip() if title is not None else current["title"]
            next_notes = notes.strip() if notes is not None else current["notes"]
            next_content = (
                (content if self._is_code_source_type(clip_source_type) else content.strip())
                if content is not None
                else current["content"]
            )
            next_language = normalized_language if language is not None else current["language"]
            versioned_change = self._is_code_source_type(clip_source_type) and any(
                (
                    next_title != current["title"],
                    next_notes != current["notes"],
                    next_content != current["content"],
                    next_language != current["language"],
                )
            )
            if versioned_change:
                self._insert_clip_version(normalized_id, current)
            if title is not None and next_title != current["title"]:
                updates.append("title = ?")
                values.append(next_title)
            if notes is not None and next_notes != current["notes"]:
                updates.append("notes = ?")
                values.append(next_notes)
            if content is not None and next_content != current["content"]:
                updates.append("content = ?")
                values.append(next_content)
            if language is not None and next_language != current["language"]:
                updates.append("language = ?")
                values.append(next_language)
            if updates:
                updates.append("updated_at = ?")
                values.extend((now, normalized_id))
                self._connection.execute(
                    f"UPDATE clips SET {', '.join(updates)} WHERE id = ?", values
                )
            if normalized_tags is not None:
                self._connection.execute(
                    "DELETE FROM clip_tags WHERE clip_id = ?", (normalized_id,)
                )
                self._connection.executemany(
                    "INSERT INTO clip_tags (clip_id, tag) VALUES (?, ?)",
                    ((normalized_id, tag) for tag in normalized_tags),
                )
            if normalized_collection_id is not None:
                cursor = self._connection.execute(
                    "INSERT OR IGNORE INTO clip_collections "
                    "(collection_id, clip_id, position) VALUES (?, ?, ?)",
                    (
                        normalized_collection_id,
                        normalized_id,
                        self._next_collection_position(normalized_collection_id),
                    ),
                )
                if cursor.rowcount:
                    self._connection.execute(
                        "UPDATE collections SET updated_at = ? WHERE id = ?",
                        (now, normalized_collection_id),
                    )
            return self._get_clip(normalized_id)

    def list_clip_versions(self, clip_id: int | str) -> list[dict[str, object]]:
        normalized_id = self._normalize_id(clip_id)
        with self._lock:
            clip = self._connection.execute(
                "SELECT source_type FROM clips WHERE id = ?", (normalized_id,)
            ).fetchone()
            if clip is None:
                raise LookupError("找不到剪藏")
            if not self._is_code_source_type(clip["source_type"]):
                return []
            rows = self._connection.execute(
                "SELECT * FROM clip_versions WHERE clip_id = ? ORDER BY id DESC",
                (normalized_id,),
            ).fetchall()
            return [self._clip_version_dict(row) for row in rows]

    def get_clip_version(
        self, clip_id: int | str, version_id: int | str
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        normalized_version_id = self._normalize_id(version_id)
        with self._lock:
            self._require_clip(normalized_id)
            row = self._connection.execute(
                "SELECT * FROM clip_versions WHERE id = ? AND clip_id = ?",
                (normalized_version_id, normalized_id),
            ).fetchone()
            if row is None:
                raise LookupError("找不到代码片段版本")
            return self._clip_version_dict(row)

    def restore_clip_version(
        self, clip_id: int | str, version_id: int | str
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        normalized_version_id = self._normalize_id(version_id)
        with self._lock, self._connection:
            current = self._connection.execute(
                "SELECT * FROM clips WHERE id = ?", (normalized_id,)
            ).fetchone()
            if current is None:
                raise LookupError("找不到剪藏")
            if not self._is_code_source_type(current["source_type"]):
                raise LookupError("找不到代码片段版本")
            version = self._connection.execute(
                "SELECT * FROM clip_versions WHERE id = ? AND clip_id = ?",
                (normalized_version_id, normalized_id),
            ).fetchone()
            if version is None:
                raise LookupError("找不到代码片段版本")
            changed = any(
                current[field] != version[field]
                for field in ("title", "content", "language", "notes")
            )
            if changed:
                self._insert_clip_version(normalized_id, current)
                self._connection.execute(
                    "UPDATE clips SET title = ?, content = ?, language = ?, notes = ?, "
                    "updated_at = ? WHERE id = ?",
                    (
                        version["title"],
                        version["content"],
                        version["language"],
                        version["notes"],
                        self._now(),
                        normalized_id,
                    ),
                )
            return self._get_clip(normalized_id)

    def complete_clip(self, clip_id: int | str) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        with self._lock, self._connection:
            self._require_clip(normalized_id)
            now = self._now()
            self._connection.execute(
                "UPDATE clips SET in_inbox = 0, completed_at = ?, updated_at = ? WHERE id = ?",
                (now, now, normalized_id),
            )
            return self._get_clip(normalized_id)

    def set_clip_favorite(
        self, clip_id: int | str, favorited: bool
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        if not isinstance(favorited, bool):
            raise ValueError("收藏状态必须是布尔值")
        with self._lock, self._connection:
            self._require_clip(normalized_id)
            self._connection.execute(
                "UPDATE clips SET favorite = ?, updated_at = ? WHERE id = ?",
                (int(favorited), self._now(), normalized_id),
            )
            return self._get_clip(normalized_id)

    def get_image_text(self, clip_id: int | str) -> dict[str, str]:
        normalized_id = self._normalize_id(clip_id)
        with self._lock:
            row = self._connection.execute(
                "SELECT raw_ocr_text, corrected_ocr_text FROM clips WHERE id = ?",
                (normalized_id,),
            ).fetchone()
            if row is None:
                raise LookupError("找不到剪藏")
            return {
                "raw_ocr_text": row["raw_ocr_text"],
                "corrected_ocr_text": row["corrected_ocr_text"],
            }

    def update_image_text(
        self,
        clip_id: int | str,
        raw_ocr_text: str | None = None,
        corrected_ocr_text: str | None = None,
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        if raw_ocr_text is not None and not isinstance(raw_ocr_text, str):
            raise ValueError("原始识别文字必须是字符串")
        if corrected_ocr_text is not None and not isinstance(corrected_ocr_text, str):
            raise ValueError("修订文字必须是字符串")
        if raw_ocr_text is None and corrected_ocr_text is None:
            raise ValueError("请提供原始识别文字或修订文字")

        with self._lock, self._connection:
            self._require_clip(normalized_id)
            current = self._connection.execute(
                "SELECT raw_ocr_text, corrected_ocr_text FROM clips WHERE id = ?",
                (normalized_id,),
            ).fetchone()
            if corrected_ocr_text is None:
                corrected_ocr_text = current["corrected_ocr_text"]
                text_is_unmodified = corrected_ocr_text == current["raw_ocr_text"]
                if raw_ocr_text is not None and text_is_unmodified:
                    corrected_ocr_text = raw_ocr_text
            if raw_ocr_text is None:
                raw_ocr_text = current["raw_ocr_text"]
            self._connection.execute(
                "UPDATE clips SET raw_ocr_text = ?, corrected_ocr_text = ?, updated_at = ? "
                "WHERE id = ?",
                (raw_ocr_text, corrected_ocr_text, self._now(), normalized_id),
            )
            return self._get_clip(normalized_id)

    def list_clips(
        self,
        collection_id: int | str | None = None,
        tag: str | None = None,
        source: str | None = None,
        query: str | None = None,
        archived: str = "all",
        tags: list[str] | tuple[str, ...] | None = None,
        snippet_query: str | None = None,
        favorited_only: bool = False,
        language: str | None = None,
    ) -> list[dict[str, object]]:
        clauses: list[str] = []
        parameters: list[object] = []

        if not isinstance(favorited_only, bool):
            raise ValueError("收藏筛选必须是布尔值")
        if favorited_only:
            clauses.append("clips.favorite = 1")

        archived_filter = {"true": "archived", "false": "unarchived"}.get(
            archived, archived
        )
        if archived_filter not in {"all", "unarchived", "archived"}:
            raise ValueError("归档筛选必须是 all、unarchived 或 archived")
        if archived_filter == "unarchived":
            clauses.append("clips.archived = 0")
        elif archived_filter == "archived":
            clauses.append("clips.archived = 1")

        if collection_id is not None:
            collection_id = self._normalize_id(collection_id)
            with self._lock:
                self._require_collection(collection_id)
            clauses.append(
                "EXISTS (SELECT 1 FROM clip_collections cc "
                "WHERE cc.clip_id = clips.id AND cc.collection_id = ?)"
            )
            parameters.append(collection_id)

        normalized_tags = self._normalize_tags(tags)
        if tag is not None:
            normalized_tags = self._normalize_tags([tag, *normalized_tags])
        for requested_tag in normalized_tags:
            clauses.append(
                "EXISTS (SELECT 1 FROM clip_tags ct WHERE ct.clip_id = clips.id "
                "AND unicode_casefold(ct.tag) = unicode_casefold(?))"
            )
            parameters.append(requested_tag)

        if source is not None and source.strip():
            clauses.append("lower(source_domain) = lower(?)")
            parameters.append(self._normalize_source_filter(source))

        if language is not None and language.strip():
            clauses.append(
                "lower(replace(replace(trim(clips.source_type), '-', '_'), ' ', '_')) "
                "IN ('code', 'code_snippet') AND "
                "unicode_casefold(clips.language) = unicode_casefold(?)"
            )
            parameters.append(language.strip())

        search_term, _ = self._search_term(query)
        snippet_search_term, _ = self._search_term(snippet_query)
        snapshots_available = False
        if search_term:
            with self._lock:
                snapshots_available = self._connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                    "AND name = 'offline_snapshots'"
                ).fetchone() is not None
            search_pattern = f"%{self._escape_like(search_term)}%"
            snapshot_match = " OR offline_snapshots.content LIKE ? ESCAPE char(92)" if snapshots_available else ""
            clauses.append(
                "(clips.title LIKE ? ESCAPE char(92) OR clips.url LIKE ? ESCAPE char(92) "
                "OR clips.source_domain LIKE ? ESCAPE char(92) "
                "OR clips.content LIKE ? ESCAPE char(92) OR clips.notes LIKE ? ESCAPE char(92) "
                "OR clips.corrected_ocr_text LIKE ? ESCAPE char(92) OR EXISTS ("
                "SELECT 1 FROM clip_tags ct WHERE ct.clip_id = clips.id "
                "AND ct.tag LIKE ? ESCAPE char(92))"
                f"{snapshot_match})"
            )
            parameters.extend([search_pattern] * 7)
            if snapshots_available:
                parameters.append(search_pattern)

        if snippet_search_term:
            clauses.append(
                "lower(replace(replace(trim(clips.source_type), '-', '_'), ' ', '_')) "
                "IN ('code', 'code_snippet') AND clips.content LIKE ? ESCAPE char(92)"
            )
            parameters.append(f"%{self._escape_like(snippet_search_term)}%")

        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        if collection_id is not None:
            order_clause = (
                "ORDER BY (SELECT cc.position FROM clip_collections cc "
                "WHERE cc.collection_id = ? AND cc.clip_id = clips.id), clips.id"
            )
            parameters.append(collection_id)
        else:
            order_clause = "ORDER BY created_at DESC, id DESC"
        snapshot_join = (
            "LEFT JOIN offline_snapshots ON offline_snapshots.clip_id = clips.id"
            if snapshots_available
            else ""
        )
        selected_columns = "clips.*"
        if snapshots_available:
            selected_columns += ", offline_snapshots.content AS search_snapshot_content"
        with self._lock:
            rows = self._connection.execute(
                f"SELECT {selected_columns} FROM clips {snapshot_join} "
                f"{where_clause} {order_clause}",
                parameters,
            ).fetchall()
            clips = [self._clip_dict(row) for row in rows]
            match_term = snippet_search_term or search_term
            if match_term:
                for clip, row in zip(clips, rows, strict=True):
                    self._add_match_details(clip, row, match_term)
            return clips

    def list_clips_by_exact_urls(self, urls: list[str]) -> list[dict[str, object]]:
        """Return matching clips in ID order without normalizing their URLs."""
        unique_urls = list(dict.fromkeys(urls))
        if not unique_urls:
            return []

        with self._lock:
            batch_size = min(
                900, self._connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
            )
            rows: list[sqlite3.Row] = []
            for offset in range(0, len(unique_urls), batch_size):
                batch = unique_urls[offset : offset + batch_size]
                placeholders = ", ".join(["?"] * len(batch))
                rows.extend(
                    self._connection.execute(
                        "SELECT * FROM clips WHERE url COLLATE BINARY "
                        f"IN ({placeholders})",
                        batch,
                    ).fetchall()
                )
            rows.sort(key=lambda row: row["id"])
            return [self._clip_dict(row) for row in rows]

    def list_duplicate_groups(self) -> list[dict[str, object]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM clips ORDER BY created_at DESC, id DESC"
            ).fetchall()
            groups: dict[
                tuple[str, str, str, str, bool], dict[str, object]
            ] = {}
            for row in rows:
                normalized = self._duplicate_url_key(row["url"])
                if normalized is None:
                    continue
                key, normalized_url = normalized
                group = groups.setdefault(
                    key,
                    {"url": normalized_url, "count": 0, "clips": []},
                )
                clips = group["clips"]
                if isinstance(clips, list):
                    clips.append(self._clip_dict(row))
                    group["count"] = len(clips)

            return [group for group in groups.values() if group["count"] >= 2]

    def merge_duplicate_clips(
        self,
        url: str,
        keep_id: int | str,
        clip_ids: list[int | str],
        title: str,
        notes: str,
    ) -> tuple[dict[str, object], list[int]]:
        requested_url = self._duplicate_url_key(url)
        if requested_url is None:
            raise ValueError("请输入有效的 http 或 https 链接")
        if not isinstance(title, str):
            raise ValueError("标题必须是字符串")
        if not isinstance(notes, str):
            raise ValueError("备注必须是字符串")
        if not isinstance(clip_ids, list):
            raise ValueError("剪藏编号必须以列表提供")

        normalized_keep_id = self._normalize_id(keep_id)
        normalized_ids = [self._normalize_id(clip_id) for clip_id in clip_ids]
        if len(normalized_ids) < 2 or len(set(normalized_ids)) != len(normalized_ids):
            raise ValueError("请选择完整且不重复的重复剪藏分组")
        if normalized_keep_id not in normalized_ids:
            raise ValueError("保留的剪藏必须属于待合并分组")

        with self._lock, self._connection:
            self._connection.execute("BEGIN IMMEDIATE")
            rows = self._connection.execute(
                "SELECT * FROM clips ORDER BY created_at DESC, id DESC"
            ).fetchall()
            group_rows = [
                row
                for row in rows
                if (duplicate_key := self._duplicate_url_key(row["url"])) is not None
                and duplicate_key[0] == requested_url[0]
            ]
            current_ids = {int(row["id"]) for row in group_rows}
            if current_ids != set(normalized_ids) or len(group_rows) < 2:
                raise ValueError("重复剪藏分组已变化，请刷新后重试")

            keeper = next(row for row in group_rows if row["id"] == normalized_keep_id)
            merged_ids = [clip_id for clip_id in normalized_ids if clip_id != normalized_keep_id]
            preserved_fields = (
                "source_domain",
                "content",
                "language",
                "source_type",
                "raw_ocr_text",
                "corrected_ocr_text",
                "in_inbox",
                "completed_at",
                "archived",
                "favorite",
            )
            if any(
                any(row[field] != keeper[field] for field in preserved_fields)
                for row in group_rows
                if row["id"] != normalized_keep_id
            ):
                raise ValueError(
                    "重复收藏包含不同的正文、来源或状态资料，无法安全合并；请先分别整理后重试"
                )

            related_tables = (
                "clip_versions",
                "clip_images",
                "clip_collections",
                "shared_collection_clips",
                "reading_highlights",
            )
            for table in related_tables:
                placeholders = ", ".join("?" for _ in merged_ids)
                if self._connection.execute(
                    f"SELECT 1 FROM {table} WHERE clip_id IN ({placeholders}) LIMIT 1",
                    merged_ids,
                ).fetchone():
                    raise ValueError(
                        "待删除的重复收藏包含版本、图片、收藏集或阅读标注，无法安全合并；"
                        "请先分别整理后重试"
                    )
            snapshots_table = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'offline_snapshots'"
            ).fetchone()
            if snapshots_table and self._connection.execute(
                "SELECT 1 FROM offline_snapshots WHERE clip_id IN ("
                + ", ".join("?" for _ in merged_ids)
                + ") LIMIT 1",
                merged_ids,
            ).fetchone():
                raise ValueError(
                    "待删除的重复收藏包含离线网页正文，无法安全合并；请先分别整理后重试"
                )

            tags: list[str] = []
            for row in group_rows:
                tag_rows = self._connection.execute(
                    "SELECT tag FROM clip_tags WHERE clip_id = ? ORDER BY lower(tag), tag",
                    (row["id"],),
                ).fetchall()
                tags.extend(str(tag_row["tag"]) for tag_row in tag_rows)
            merged_tags = self._normalize_tags(tags)
            next_title = title.strip()
            next_notes = notes.strip()
            if self._is_code_source_type(keeper["source_type"]) and any(
                (next_title != keeper["title"], next_notes != keeper["notes"])
            ):
                self._insert_clip_version(normalized_keep_id, keeper)

            self._connection.execute(
                "UPDATE clips SET title = ?, notes = ?, updated_at = ? WHERE id = ?",
                (next_title, next_notes, self._now(), normalized_keep_id),
            )
            self._connection.execute(
                "DELETE FROM clip_tags WHERE clip_id = ?", (normalized_keep_id,)
            )
            self._connection.executemany(
                "INSERT INTO clip_tags (clip_id, tag) VALUES (?, ?)",
                ((normalized_keep_id, tag) for tag in merged_tags),
            )
            self._connection.executemany(
                "DELETE FROM clips WHERE id = ?", ((clip_id,) for clip_id in merged_ids)
            )
            return self._get_clip(normalized_keep_id), merged_ids

    def find_similar_clips(
        self,
        content: str,
        exclude_clip_id: int | str | None = None,
    ) -> list[dict[str, object]]:
        """Find text and code clips with exact or meaningful body matches."""
        if not isinstance(content, str):
            raise ValueError("待匹配正文必须是字符串")
        normalized_content = self._normalize_similarity_content(content)
        if not normalized_content:
            return []
        normalized_exclude_id = (
            self._normalize_id(exclude_clip_id)
            if exclude_clip_id is not None
            else None
        )

        matches: list[dict[str, object]] = []
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM clips WHERE trim(COALESCE(content, '')) <> '' "
                "AND lower(replace(replace(trim(source_type), '-', '_'), ' ', '_')) "
                "IN ('text', 'code', 'code_snippet') "
                "ORDER BY created_at DESC, id DESC"
            ).fetchall()
            for row in rows:
                if normalized_exclude_id is not None and row["id"] == normalized_exclude_id:
                    continue
                candidate_content = self._normalize_similarity_content(row["content"])
                if not candidate_content:
                    continue

                if candidate_content == normalized_content:
                    match_type = "exact"
                    similarity = 1.0
                    matched_length = len(normalized_content)
                else:
                    similarity, matched_length, longest_match = (
                        self._similarity_details(normalized_content, candidate_content)
                    )
                    if not self._is_meaningful_similarity(
                        normalized_content,
                        candidate_content,
                        similarity,
                        matched_length,
                        longest_match,
                    ):
                        continue
                    match_type = "similar"

                clip = self._clip_dict(row)
                clip["match_type"] = match_type
                clip["similarity"] = similarity
                clip["matched_length"] = matched_length
                matches.append(clip)

        matches.sort(
            key=lambda clip: (
                clip["match_type"] == "exact",
                float(clip["similarity"]),
                str(clip["created_at"]),
                int(clip["id"]),
            ),
            reverse=True,
        )
        return matches

    def archive_clips(
        self, clip_ids: list[int], archived: bool
    ) -> dict[str, object]:
        if not isinstance(archived, bool):
            raise ValueError("归档状态必须是布尔值")
        if not clip_ids:
            raise ValueError("请至少选择一条剪藏")

        results: list[dict[str, object]] = []
        success_count = 0
        with self._lock, self._connection:
            for clip_id in clip_ids:
                try:
                    normalized_id = self._normalize_id(clip_id)
                except ValueError:
                    error = "剪藏编号必须是正整数"
                else:
                    row = self._connection.execute(
                        "SELECT archived FROM clips WHERE id = ?", (normalized_id,)
                    ).fetchone()
                    if row is None:
                        error = "找不到剪藏"
                    elif bool(row["archived"]) == archived:
                        error = "剪藏已经归档" if archived else "剪藏尚未归档"
                    else:
                        now = self._now()
                        self._connection.execute(
                            "UPDATE clips SET archived = ?, updated_at = ? WHERE id = ?",
                            (int(archived), now, normalized_id),
                        )
                        results.append(
                            {"clip_id": clip_id, "status": "success", "error": None}
                        )
                        success_count += 1
                        continue
                results.append(
                    {"clip_id": clip_id, "status": "failed", "error": error}
                )

        return {
            "success_count": success_count,
            "failure_count": len(results) - success_count,
            "results": results,
        }

    @staticmethod
    def _unicode_casefold(value: object) -> object:
        return value.casefold() if isinstance(value, str) else value

    @staticmethod
    def _search_term(query: str | None) -> tuple[str | None, bool]:
        if not isinstance(query, str) or not query.strip():
            return None, False
        term = query.strip()
        quote_pairs = {'"': '"', "“": "”"}
        closing_quote = quote_pairs.get(term[:1])
        if closing_quote and term.endswith(closing_quote) and len(term) >= 2:
            return term[1:-1].strip() or None, True
        return term, False

    @staticmethod
    def _escape_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @staticmethod
    def _find_phrase(text: str, phrase: str) -> int:
        lowered_phrase = phrase.lower()
        lowered_offset = text.lower().find(lowered_phrase)
        if lowered_offset < 0:
            return -1

        lowered_length = 0
        for offset, character in enumerate(text):
            lowered_length += len(character.lower())
            if lowered_length > lowered_offset:
                return offset
        return -1

    @staticmethod
    def _find_phrase_offsets(text: str, phrase: str) -> list[int]:
        lowered_text = text.lower()
        lowered_phrase = phrase.lower()
        if not lowered_phrase:
            return []

        source_offsets: list[int] = []
        for offset, character in enumerate(text):
            source_offsets.extend([offset] * len(character.lower()))

        offsets: list[int] = []
        search_from = 0
        while True:
            lowered_offset = lowered_text.find(lowered_phrase, search_from)
            if lowered_offset < 0:
                return offsets
            source_offset = source_offsets[lowered_offset]
            if not offsets or offsets[-1] != source_offset:
                offsets.append(source_offset)
            search_from = lowered_offset + 1

    @classmethod
    def _excerpt(cls, text: str, phrase: str, offset: int) -> str:
        start = max(0, offset - 72)
        end = min(len(text), offset + len(phrase) + 72)
        excerpt = text[start:end]
        if start:
            excerpt = "…" + excerpt
        if end < len(text):
            excerpt += "…"
        return excerpt

    def _add_match_details(
        self, clip: dict[str, object], row: sqlite3.Row, phrase: str
    ) -> None:
        fields = (
            ("title", str(clip["title"])),
            ("url", str(clip["url"])),
            ("source_domain", str(clip["source_domain"])),
            ("content", str(clip["content"])),
            ("notes", str(clip["notes"])),
            ("corrected_ocr_text", str(clip["corrected_ocr_text"])),
            ("tags", "\n".join(str(tag) for tag in clip["tags"])),
        )
        matches: list[tuple[str, str, int]] = []
        for source, text in fields:
            offset = self._find_phrase(text, phrase)
            if offset >= 0:
                matches.append((source, text, offset))

        snapshot_text = (
            str(row["search_snapshot_content"])
            if "search_snapshot_content" in row.keys()
            else ""
        )
        snapshot_offset = self._find_phrase(snapshot_text, phrase)
        if snapshot_offset >= 0:
            matches.append(("snapshot", snapshot_text, snapshot_offset))

        sources = [source for source, _, _ in matches]
        body_matches = [
            match for match in matches if match[0] in {"content", "snapshot"}
        ]
        selected_match = body_matches[0] if body_matches else matches[0]
        source, text, offset = selected_match
        clip["match_sources"] = sources
        clip["match_excerpt"] = self._excerpt(text, phrase, offset)
        clip["match_phrase"] = phrase
        clip["match_target"] = source if source in {"content", "snapshot"} else None
        clip["match_offset"] = offset if source in {"content", "snapshot"} else None
        clip["match_hits"] = (
            [
                {"offset": hit_offset, "excerpt": self._excerpt(text, phrase, hit_offset)}
                for hit_offset in self._find_phrase_offsets(text, phrase)
            ]
            if source in {"content", "snapshot"}
            else []
        )
        clip["match_body_available"] = bool(
            str(clip["content"]).strip() or snapshot_text.strip()
        )

    def get_clip(self, clip_id: int | str) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        with self._lock:
            return self._get_clip(normalized_id)

    def create_highlight(
        self,
        clip_id: int | str,
        selected_text: str,
        annotation: str = "",
        start_offset: int | None = None,
        end_offset: int | None = None,
        prefix: str = "",
        suffix: str = "",
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        if not isinstance(selected_text, str) or not selected_text.strip():
            raise ValueError("高亮内容不能为空")
        if not isinstance(annotation, str):
            raise ValueError("批注必须是字符串")
        if not isinstance(prefix, str) or not isinstance(suffix, str):
            raise ValueError("摘录上下文必须是字符串")
        if (start_offset is None) != (end_offset is None):
            raise ValueError("摘录位置必须同时提供起止偏移")
        if start_offset is not None and (
            isinstance(start_offset, bool)
            or isinstance(end_offset, bool)
            or not isinstance(start_offset, int)
            or not isinstance(end_offset, int)
            or start_offset < 0
            or end_offset <= start_offset
        ):
            raise ValueError("摘录位置无效")

        now = self._now()
        with self._lock, self._connection:
            self._require_clip(normalized_id)
            cursor = self._connection.execute(
                "INSERT INTO reading_highlights "
                "(clip_id, selected_text, annotation, start_offset, end_offset, "
                "prefix, suffix, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    normalized_id,
                    selected_text,
                    annotation.strip(),
                    start_offset,
                    end_offset,
                    prefix,
                    suffix,
                    now,
                    now,
                ),
            )
            self._connection.execute(
                "UPDATE clips SET updated_at = ? WHERE id = ?", (now, normalized_id)
            )
            return self._get_highlight(cursor.lastrowid)

    def list_highlights(self, clip_id: int | str) -> list[dict[str, object]]:
        normalized_id = self._normalize_id(clip_id)
        with self._lock:
            self._require_clip(normalized_id)
            rows = self._connection.execute(
                "SELECT * FROM reading_highlights WHERE clip_id = ? "
                "ORDER BY CASE WHEN start_offset IS NULL THEN 1 ELSE 0 END, "
                "start_offset, id",
                (normalized_id,),
            ).fetchall()
            return [self._highlight_dict(row) for row in rows]

    def list_collection_highlights(
        self, collection_id: int | str
    ) -> list[dict[str, object]]:
        normalized_id = self._normalize_id(collection_id)
        with self._lock:
            self._require_collection(normalized_id)
            rows = self._connection.execute(
                "SELECT reading_highlights.*, clips.title AS clip_title, "
                "clips.url AS clip_url "
                "FROM reading_highlights "
                "JOIN clips ON clips.id = reading_highlights.clip_id "
                "JOIN clip_collections ON clip_collections.clip_id = clips.id "
                "WHERE clip_collections.collection_id = ? "
                "ORDER BY clips.title COLLATE NOCASE, "
                "CASE WHEN reading_highlights.start_offset IS NULL THEN 1 ELSE 0 END, "
                "reading_highlights.start_offset, reading_highlights.id",
                (normalized_id,),
            ).fetchall()
            return [self._highlight_dict(row) for row in rows]

    def delete_highlight(self, clip_id: int | str, highlight_id: int | str) -> None:
        normalized_clip_id = self._normalize_id(clip_id)
        normalized_highlight_id = self._normalize_id(highlight_id)
        with self._lock, self._connection:
            self._require_clip(normalized_clip_id)
            cursor = self._connection.execute(
                "DELETE FROM reading_highlights WHERE id = ? AND clip_id = ?",
                (normalized_highlight_id, normalized_clip_id),
            )
            if not cursor.rowcount:
                raise LookupError("找不到这条高亮")
            self._connection.execute(
                "UPDATE clips SET updated_at = ? WHERE id = ?",
                (self._now(), normalized_clip_id),
            )

    def create_collection(self, name: str) -> dict[str, object]:
        normalized_name = self._normalize_name(name)
        now = self._now()
        with self.transaction():
            try:
                cursor = self._connection.execute(
                    "INSERT INTO collections (name, created_at, updated_at) VALUES (?, ?, ?)",
                    (normalized_name, now, now),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("已存在同名收藏集") from error
            return self._get_collection(cursor.lastrowid)

    def list_collections(self) -> list[dict[str, object]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT collections.*, COUNT(clip_collections.clip_id) AS clip_count "
                "FROM collections LEFT JOIN clip_collections "
                "ON clip_collections.collection_id = collections.id "
                "GROUP BY collections.id ORDER BY updated_at DESC, id DESC"
            ).fetchall()
            return [self._collection_dict(row) for row in rows]

    def get_collection(self, collection_id: int | str) -> dict[str, object]:
        """Return a collection and its clips in the saved reading order."""
        normalized_id = self._normalize_id(collection_id)
        with self._lock:
            collection = self._get_collection(normalized_id)
            clips = self.list_clips(collection_id=normalized_id)
            collection["clips"] = clips
            collection["clip_count"] = len(clips)
            return collection

    def rename_collection(self, collection_id: int | str, name: str) -> dict[str, object]:
        normalized_id = self._normalize_id(collection_id)
        normalized_name = self._normalize_name(name)
        with self._lock, self._connection:
            self._require_collection(normalized_id)
            try:
                self._connection.execute(
                    "UPDATE collections SET name = ?, updated_at = ? WHERE id = ?",
                    (normalized_name, self._now(), normalized_id),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("已存在同名收藏集") from error
            return self._get_collection(normalized_id)

    def delete_collection(self, collection_id: int | str) -> None:
        normalized_id = self._normalize_id(collection_id)
        with self._lock, self._connection:
            self._require_collection(normalized_id)
            self._connection.execute("DELETE FROM collections WHERE id = ?", (normalized_id,))

    def create_saved_search(
        self, name: str, filters: dict[str, object]
    ) -> dict[str, object]:
        if not isinstance(name, str):
            raise ValueError("保存的搜索名称必须是字符串")
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("保存的搜索名称不能为空")
        if not isinstance(filters, dict):
            raise ValueError("搜索条件必须是对象")
        try:
            serialized_filters = json.dumps(
                filters, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
        except (TypeError, ValueError) as error:
            raise ValueError("搜索条件必须是 JSON 可序列化对象") from error

        created_at = self._now()
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "INSERT INTO saved_searches (name, filters, created_at) VALUES (?, ?, ?)",
                (normalized_name, serialized_filters, created_at),
            )
            return self._get_saved_search(cursor.lastrowid)

    def list_saved_searches(self) -> list[dict[str, object]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM saved_searches ORDER BY created_at DESC, id DESC"
            ).fetchall()
            return [self._saved_search_dict(row) for row in rows]

    def get_saved_search(self, saved_search_id: int) -> dict[str, object] | None:
        normalized_id = self._normalize_id(saved_search_id)
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM saved_searches WHERE id = ?", (normalized_id,)
            ).fetchone()
            return self._saved_search_dict(row) if row is not None else None

    def add_clip(self, collection_id: int | str, clip_id: int | str) -> dict[str, object]:
        normalized_collection_id = self._normalize_id(collection_id)
        normalized_clip_id = self._normalize_id(clip_id)
        with self._lock, self._connection:
            self._require_collection(normalized_collection_id)
            self._require_clip(normalized_clip_id)
            cursor = self._connection.execute(
                "INSERT OR IGNORE INTO clip_collections "
                "(collection_id, clip_id, position) VALUES (?, ?, ?)",
                (
                    normalized_collection_id,
                    normalized_clip_id,
                    self._next_collection_position(normalized_collection_id),
                ),
            )
            if cursor.rowcount:
                self._connection.execute(
                    "UPDATE collections SET updated_at = ? WHERE id = ?",
                    (self._now(), normalized_collection_id),
                )
            return self._get_collection(normalized_collection_id)

    def reorder_collection_clips(
        self,
        collection_id: int | str,
        clip_ids: list[int | str] | tuple[int | str, ...],
    ) -> dict[str, object]:
        """Set the complete reading order for the clips currently in a collection."""
        normalized_collection_id = self._normalize_id(collection_id)
        if not isinstance(clip_ids, (list, tuple)):
            raise ValueError("剪藏顺序必须是编号列表")
        normalized_clip_ids = [self._normalize_id(clip_id) for clip_id in clip_ids]
        if len(set(normalized_clip_ids)) != len(normalized_clip_ids):
            raise ValueError("剪藏顺序不能包含重复编号")

        with self._lock, self._connection:
            self._require_collection(normalized_collection_id)
            rows = self._connection.execute(
                "SELECT clip_id FROM clip_collections WHERE collection_id = ?",
                (normalized_collection_id,),
            ).fetchall()
            existing_clip_ids = {row["clip_id"] for row in rows}
            if set(normalized_clip_ids) != existing_clip_ids:
                raise ValueError("剪藏顺序必须包含收藏集中的全部内容")
            self._connection.executemany(
                "UPDATE clip_collections SET position = ? "
                "WHERE collection_id = ? AND clip_id = ?",
                (
                    (position, normalized_collection_id, clip_id)
                    for position, clip_id in enumerate(normalized_clip_ids)
                ),
            )
            self._connection.execute(
                "UPDATE collections SET updated_at = ? WHERE id = ?",
                (self._now(), normalized_collection_id),
            )
            return self._get_collection(normalized_collection_id)

    def remove_clip(self, collection_id: int | str, clip_id: int | str) -> dict[str, object]:
        normalized_collection_id = self._normalize_id(collection_id)
        normalized_clip_id = self._normalize_id(clip_id)
        with self._lock, self._connection:
            self._require_collection(normalized_collection_id)
            self._require_clip(normalized_clip_id)
            cursor = self._connection.execute(
                "DELETE FROM clip_collections WHERE collection_id = ? AND clip_id = ?",
                (normalized_collection_id, normalized_clip_id),
            )
            if cursor.rowcount:
                self._connection.execute(
                    "UPDATE collections SET updated_at = ? WHERE id = ?",
                    (self._now(), normalized_collection_id),
                )
            return self._get_collection(normalized_collection_id)

    def create_shared_collection(
        self,
        title: str,
        description: str,
        collection_id: int | str,
        clip_ids: list[int | str] | tuple[int | str, ...],
    ) -> dict[str, object]:
        normalized = self._normalize_shared_collection(
            title, description, collection_id, clip_ids
        )
        now = self._now()
        with self._lock, self._connection:
            self._require_collection(normalized[2])
            self._require_collection_clips(normalized[2], normalized[3])
            share_id = secrets.token_urlsafe(12)
            cursor = self._connection.execute(
                "INSERT INTO shared_collections "
                "(collection_id, title, description, share_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (normalized[2], normalized[0], normalized[1], share_id, now, now),
            )
            page_id = cursor.lastrowid
            self._write_shared_collection_clips(page_id, normalized[3])
            return self._get_shared_collection(page_id)

    def list_shared_collections(
        self, collection_id: int | str | None = None
    ) -> list[dict[str, object]]:
        parameters: tuple[object, ...] = ()
        where = ""
        if collection_id is not None:
            normalized_id = self._normalize_id(collection_id)
            with self._lock:
                self._require_collection(normalized_id)
            where = "WHERE shared_collections.collection_id = ?"
            parameters = (normalized_id,)
        with self._lock:
            rows = self._connection.execute(
                "SELECT shared_collections.*, COUNT(shared_collection_clips.clip_id) AS clip_count "
                "FROM shared_collections LEFT JOIN shared_collection_clips "
                "ON shared_collection_clips.shared_collection_id = shared_collections.id "
                f"{where} GROUP BY shared_collections.id ORDER BY updated_at DESC, id DESC",
                parameters,
            ).fetchall()
            return [
                {
                    "id": row["id"],
                    "title": row["title"],
                    "description": row["description"],
                    "collection_id": row["collection_id"],
                    "share_id": row["share_id"],
                    "share_url": f"/read/{row['share_id']}",
                    "clip_count": row["clip_count"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
                for row in rows
            ]

    def get_shared_collection(self, page_id: int | str) -> dict[str, object]:
        normalized_id = self._normalize_id(page_id)
        with self._lock:
            return self._get_shared_collection(normalized_id)

    def get_shared_collection_by_share_id(self, share_id: str) -> dict[str, object]:
        if not isinstance(share_id, str) or not share_id.strip():
            raise LookupError("找不到主题阅读页")
        with self._lock:
            row = self._connection.execute(
                "SELECT id FROM shared_collections WHERE share_id = ?", (share_id,)
            ).fetchone()
            if row is None:
                raise LookupError("找不到主题阅读页")
            return self._get_shared_collection(row["id"])

    def update_shared_collection(
        self,
        page_id: int | str,
        title: str,
        description: str,
        collection_id: int | str,
        clip_ids: list[int | str] | tuple[int | str, ...],
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(page_id)
        normalized = self._normalize_shared_collection(
            title, description, collection_id, clip_ids
        )
        with self._lock, self._connection:
            self._require_shared_collection(normalized_id)
            self._require_collection(normalized[2])
            self._require_collection_clips(normalized[2], normalized[3])
            now = self._now()
            self._connection.execute(
                "UPDATE shared_collections SET collection_id = ?, title = ?, "
                "description = ?, updated_at = ? WHERE id = ?",
                (normalized[2], normalized[0], normalized[1], now, normalized_id),
            )
            self._connection.execute(
                "DELETE FROM shared_collection_clips WHERE shared_collection_id = ?",
                (normalized_id,),
            )
            self._write_shared_collection_clips(normalized_id, normalized[3])
            return self._get_shared_collection(normalized_id)

    def delete_shared_collection(self, page_id: int | str) -> None:
        normalized_id = self._normalize_id(page_id)
        with self._lock, self._connection:
            self._require_shared_collection(normalized_id)
            self._connection.execute(
                "DELETE FROM shared_collections WHERE id = ?", (normalized_id,)
            )

    @staticmethod
    def _normalize_shared_collection(
        title: str,
        description: str,
        collection_id: int | str,
        clip_ids: list[int | str] | tuple[int | str, ...],
    ) -> tuple[str, str, int, list[int]]:
        if not isinstance(title, str) or not title.strip():
            raise ValueError("主题页面标题不能为空")
        if not isinstance(description, str):
            raise ValueError("主题说明必须是字符串")
        if len(title) > 120:
            raise ValueError("主题页面标题不能超过 120 个字符")
        if len(description) > 2000:
            raise ValueError("主题说明不能超过 2000 个字符")
        if not isinstance(clip_ids, (list, tuple)):
            raise ValueError("剪藏顺序必须是编号列表")
        if not clip_ids:
            raise ValueError("主题页面至少需要一条剪藏")
        normalized_clip_ids = [CollectionStore._normalize_id(item) for item in clip_ids]
        if len(set(normalized_clip_ids)) != len(normalized_clip_ids):
            raise ValueError("主题页面中的剪藏不能重复")
        return title.strip(), description.strip(), CollectionStore._normalize_id(collection_id), normalized_clip_ids

    def _require_collection_clips(self, collection_id: int, clip_ids: list[int]) -> None:
        if not clip_ids:
            return
        placeholders = ",".join("?" for _ in clip_ids)
        rows = self._connection.execute(
            "SELECT clip_id FROM clip_collections WHERE collection_id = ? "
            f"AND clip_id IN ({placeholders})",
            (collection_id, *clip_ids),
        ).fetchall()
        if len(rows) != len(clip_ids):
            raise ValueError("主题页面只能使用所选收藏集中的剪藏")

    def _write_shared_collection_clips(self, page_id: int, clip_ids: list[int]) -> None:
        self._connection.executemany(
            "INSERT INTO shared_collection_clips (shared_collection_id, clip_id, position) "
            "VALUES (?, ?, ?)",
            ((page_id, clip_id, position) for position, clip_id in enumerate(clip_ids)),
        )

    def _require_shared_collection(self, page_id: int) -> None:
        if self._connection.execute(
            "SELECT 1 FROM shared_collections WHERE id = ?", (page_id,)
        ).fetchone() is None:
            raise LookupError("找不到主题阅读页")

    def _get_shared_collection(self, page_id: int) -> dict[str, object]:
        row = self._connection.execute(
            "SELECT shared_collections.*, collections.name AS collection_name "
            "FROM shared_collections JOIN collections "
            "ON collections.id = shared_collections.collection_id "
            "WHERE shared_collections.id = ?",
            (page_id,),
        ).fetchone()
        if row is None:
            raise LookupError("找不到主题阅读页")
        clip_rows = self._connection.execute(
            "SELECT clips.*, shared_collection_clips.position "
            "FROM shared_collection_clips JOIN clips "
            "ON clips.id = shared_collection_clips.clip_id "
            "WHERE shared_collection_clips.shared_collection_id = ? "
            "ORDER BY shared_collection_clips.position",
            (page_id,),
        ).fetchall()
        clips = []
        for clip_row in clip_rows:
            clip = self._clip_dict(clip_row)
            clip["position"] = clip_row["position"]
            clips.append(clip)
        return {
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "collection_id": row["collection_id"],
            "collection_name": row["collection_name"],
            "share_id": row["share_id"],
            "share_url": f"/read/{row['share_id']}",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "clips": clips,
            "clip_count": len(clips),
        }

    def _create_schema(self) -> None:
        with self._lock, self._connection:
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS clips (
                    id INTEGER PRIMARY KEY,
                    url TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    source_domain TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    language TEXT,
                    source_type TEXT NOT NULL DEFAULT 'web',
                    notes TEXT NOT NULL DEFAULT '',
                    raw_ocr_text TEXT NOT NULL DEFAULT '',
                    corrected_ocr_text TEXT NOT NULL DEFAULT '',
                    updated_at TEXT,
                    in_inbox INTEGER NOT NULL DEFAULT 0,
                    completed_at TEXT,
                    archived INTEGER NOT NULL DEFAULT 0,
                    favorite INTEGER NOT NULL DEFAULT 0,
                    bundle_id TEXT
                );
                CREATE INDEX IF NOT EXISTS clips_created_at_idx ON clips(created_at DESC);
                CREATE INDEX IF NOT EXISTS clips_source_domain_idx ON clips(source_domain);

                CREATE TABLE IF NOT EXISTS clip_versions (
                    id INTEGER PRIMARY KEY,
                    clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    language TEXT,
                    notes TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS clip_versions_clip_created_idx
                    ON clip_versions(clip_id, id DESC);

                CREATE TABLE IF NOT EXISTS clip_images (
                    clip_id INTEGER PRIMARY KEY REFERENCES clips(id) ON DELETE CASCADE,
                    image_data BLOB NOT NULL,
                    mime_type TEXT NOT NULL,
                    filename TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS clip_tags (
                    clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
                    tag TEXT NOT NULL COLLATE NOCASE,
                    PRIMARY KEY (clip_id, tag)
                );
                CREATE INDEX IF NOT EXISTS clip_tags_tag_idx ON clip_tags(tag COLLATE NOCASE);

                CREATE TABLE IF NOT EXISTS collections (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS saved_searches (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    filters TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS saved_searches_created_at_idx
                    ON saved_searches(created_at DESC, id DESC);

                CREATE TABLE IF NOT EXISTS clip_collections (
                    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
                    clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (collection_id, clip_id)
                );
                CREATE INDEX IF NOT EXISTS clip_collections_clip_idx ON clip_collections(clip_id);

                CREATE TABLE IF NOT EXISTS shared_collections (
                    id INTEGER PRIMARY KEY,
                    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    share_id TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shared_collection_clips (
                    shared_collection_id INTEGER NOT NULL REFERENCES shared_collections(id) ON DELETE CASCADE,
                    clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL,
                    PRIMARY KEY (shared_collection_id, clip_id),
                    UNIQUE (shared_collection_id, position)
                );
                CREATE INDEX IF NOT EXISTS shared_collection_clips_clip_idx
                    ON shared_collection_clips(clip_id);

                CREATE TABLE IF NOT EXISTS reading_highlights (
                    id INTEGER PRIMARY KEY,
                    clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
                    selected_text TEXT NOT NULL,
                    annotation TEXT NOT NULL DEFAULT '',
                    start_offset INTEGER,
                    end_offset INTEGER,
                    prefix TEXT NOT NULL DEFAULT '',
                    suffix TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    CHECK ((start_offset IS NULL AND end_offset IS NULL) OR
                           (start_offset IS NOT NULL AND end_offset IS NOT NULL AND
                            start_offset >= 0 AND end_offset > start_offset))
                );
                CREATE INDEX IF NOT EXISTS reading_highlights_clip_position_idx
                    ON reading_highlights(clip_id, start_offset, id);
                """
            )
            columns = {
                row["name"]
                for row in self._connection.execute("PRAGMA table_info(clips)").fetchall()
            }
            migrations = {
                "content": "TEXT NOT NULL DEFAULT ''",
                "language": "TEXT",
                "source_type": "TEXT NOT NULL DEFAULT 'web'",
                "notes": "TEXT NOT NULL DEFAULT ''",
                "raw_ocr_text": "TEXT NOT NULL DEFAULT ''",
                "corrected_ocr_text": "TEXT NOT NULL DEFAULT ''",
                "updated_at": "TEXT",
                "in_inbox": "INTEGER NOT NULL DEFAULT 0",
                "completed_at": "TEXT",
                "archived": "INTEGER NOT NULL DEFAULT 0",
                "favorite": "INTEGER NOT NULL DEFAULT 0",
                "bundle_id": "TEXT",
            }
            for name, definition in migrations.items():
                if name not in columns:
                    self._connection.execute(
                        f"ALTER TABLE clips ADD COLUMN {name} {definition}"
                    )
            for row in self._connection.execute(
                "SELECT id FROM clips WHERE bundle_id IS NULL OR bundle_id = ''"
            ).fetchall():
                self._connection.execute(
                    "UPDATE clips SET bundle_id = ? WHERE id = ?",
                    (str(uuid.uuid4()), row["id"]),
                )
            self._connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS clips_bundle_id_idx ON clips(bundle_id)"
            )
            self._connection.execute(
                "UPDATE clips SET updated_at = created_at WHERE updated_at IS NULL"
            )
            collection_columns = {
                row["name"]
                for row in self._connection.execute("PRAGMA table_info(clip_collections)").fetchall()
            }
            if "position" not in collection_columns:
                self._connection.execute(
                    "ALTER TABLE clip_collections ADD COLUMN position INTEGER NOT NULL DEFAULT 0"
                )
                collection_rows = self._connection.execute(
                    "SELECT clip_collections.collection_id, clip_collections.clip_id "
                    "FROM clip_collections JOIN clips ON clips.id = clip_collections.clip_id "
                    "ORDER BY clip_collections.collection_id, clips.created_at DESC, clips.id DESC"
                ).fetchall()
                positions: dict[int, int] = {}
                for row in collection_rows:
                    collection_id = row["collection_id"]
                    position = positions.get(collection_id, 0)
                    self._connection.execute(
                        "UPDATE clip_collections SET position = ? "
                        "WHERE collection_id = ? AND clip_id = ?",
                        (position, collection_id, row["clip_id"]),
                    )
                    positions[collection_id] = position + 1
            self._connection.execute(
                "CREATE INDEX IF NOT EXISTS clip_collections_order_idx "
                "ON clip_collections(collection_id, position, clip_id)"
            )

    def _get_clip(self, clip_id: int) -> dict[str, object]:
        row = self._connection.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
        if row is None:
            raise LookupError("找不到剪藏")
        return self._clip_dict(row)

    def _get_highlight(self, highlight_id: int) -> dict[str, object]:
        row = self._connection.execute(
            "SELECT * FROM reading_highlights WHERE id = ?", (highlight_id,)
        ).fetchone()
        if row is None:
            raise LookupError("找不到这条高亮")
        return self._highlight_dict(row)

    def _get_saved_search(self, saved_search_id: int) -> dict[str, object]:
        row = self._connection.execute(
            "SELECT * FROM saved_searches WHERE id = ?", (saved_search_id,)
        ).fetchone()
        if row is None:
            raise LookupError("找不到保存的搜索")
        return self._saved_search_dict(row)

    @staticmethod
    def _highlight_dict(row: sqlite3.Row) -> dict[str, object]:
        highlight = {
            "id": row["id"],
            "clip_id": row["clip_id"],
            "text": row["selected_text"],
            "annotation": row["annotation"],
            "start_offset": row["start_offset"],
            "end_offset": row["end_offset"],
            "prefix": row["prefix"],
            "suffix": row["suffix"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if "clip_title" in row.keys():
            highlight["clip_title"] = row["clip_title"]
        if "clip_url" in row.keys():
            highlight["clip_url"] = row["clip_url"]
        return highlight

    def _clip_dict(self, row: sqlite3.Row) -> dict[str, object]:
        tags = self._connection.execute(
            "SELECT tag FROM clip_tags WHERE clip_id = ? ORDER BY lower(tag), tag",
            (row["id"],),
        ).fetchall()
        collection_ids = self._connection.execute(
            "SELECT collection_id FROM clip_collections WHERE clip_id = ? ORDER BY collection_id",
            (row["id"],),
        ).fetchall()
        collection_ids = [collection_row["collection_id"] for collection_row in collection_ids]
        return {
            "id": row["id"],
            "bundle_id": row["bundle_id"],
            "url": row["url"],
            "title": row["title"],
            "source_domain": row["source_domain"],
            "created_at": row["created_at"],
            "content": row["content"],
            "language": row["language"],
            "source_type": row["source_type"],
            "notes": row["notes"],
            "raw_ocr_text": row["raw_ocr_text"],
            "corrected_ocr_text": row["corrected_ocr_text"],
            "updated_at": row["updated_at"],
            "in_inbox": bool(row["in_inbox"]),
            "inbox": bool(row["in_inbox"]),
            "completed_at": row["completed_at"],
            "archived": bool(row["archived"]),
            "favorited": bool(row["favorite"]),
            "collection_id": collection_ids[0] if collection_ids else None,
            "collection_ids": collection_ids,
            "tags": [tag_row["tag"] for tag_row in tags],
        }

    @staticmethod
    def _clip_version_dict(row: sqlite3.Row) -> dict[str, object]:
        return {
            "id": row["id"],
            "clip_id": row["clip_id"],
            "created_at": row["created_at"],
            "title": row["title"],
            "content": row["content"],
            "language": row["language"],
            "notes": row["notes"],
        }

    def _insert_clip_version(self, clip_id: int, clip: sqlite3.Row) -> int:
        cursor = self._connection.execute(
            "INSERT INTO clip_versions (clip_id, created_at, title, content, language, notes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                clip_id,
                self._now(),
                clip["title"],
                clip["content"],
                clip["language"],
                clip["notes"],
            ),
        )
        return int(cursor.lastrowid)

    def _get_collection(self, collection_id: int) -> dict[str, object]:
        row = self._connection.execute(
            "SELECT collections.*, COUNT(clip_collections.clip_id) AS clip_count "
            "FROM collections LEFT JOIN clip_collections "
            "ON clip_collections.collection_id = collections.id "
            "WHERE collections.id = ? GROUP BY collections.id",
            (collection_id,),
        ).fetchone()
        if row is None:
            raise LookupError("找不到收藏集")
        return self._collection_dict(row)

    @staticmethod
    def _collection_dict(row: sqlite3.Row) -> dict[str, object]:
        return {
            "id": row["id"],
            "name": row["name"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "clip_count": row["clip_count"],
        }

    @staticmethod
    def _saved_search_dict(row: sqlite3.Row) -> dict[str, object]:
        return {
            "id": row["id"],
            "name": row["name"],
            "filters": json.loads(row["filters"]),
            "created_at": row["created_at"],
        }

    def _require_collection(self, collection_id: int) -> None:
        if self._connection.execute(
            "SELECT 1 FROM collections WHERE id = ?", (collection_id,)
        ).fetchone() is None:
            raise LookupError("找不到收藏集")

    def _next_collection_position(self, collection_id: int) -> int:
        row = self._connection.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM clip_collections "
            "WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        return int(row[0])

    def _require_clip(self, clip_id: int) -> None:
        if self._connection.execute("SELECT 1 FROM clips WHERE id = ?", (clip_id,)).fetchone() is None:
            raise LookupError("找不到剪藏")

    @staticmethod
    def _normalize_url(url: str) -> tuple[str, str]:
        normalized_url = url.strip() if isinstance(url, str) else ""
        parsed = urlsplit(normalized_url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError("请输入有效的 http 或 https 链接")
        return normalized_url, parsed.hostname.lower()

    @staticmethod
    def _duplicate_url_key(
        url: str,
    ) -> tuple[str, str] | None:
        candidate = url if isinstance(url, str) else ""
        try:
            parsed = urlsplit(candidate)
            hostname = parsed.hostname
        except ValueError:
            return None
        if parsed.scheme.lower() not in {"http", "https"} or not hostname:
            return None
        return candidate, candidate

    @staticmethod
    def _normalize_source_filter(source: str) -> str:
        candidate = source.strip()
        parsed = urlsplit(candidate if "://" in candidate else f"https://{candidate}")
        return (parsed.hostname or candidate).lower()

    @staticmethod
    def _normalize_tags(tags: list[str] | tuple[str, ...] | None) -> list[str]:
        if tags is None:
            return []
        if isinstance(tags, str):
            raise ValueError("标签必须以字符串列表提供")
        result: list[str] = []
        seen: set[str] = set()
        for tag in tags:
            if not isinstance(tag, str):
                raise ValueError("标签必须是字符串")
            normalized_tag = tag.strip()
            if normalized_tag and normalized_tag.casefold() not in seen:
                result.append(normalized_tag)
                seen.add(normalized_tag.casefold())
        return result

    @staticmethod
    def _normalize_bundle_id(bundle_id: str) -> str:
        if not isinstance(bundle_id, str):
            raise ValueError("Bundle 标识无效")
        try:
            return str(uuid.UUID(bundle_id))
        except (ValueError, AttributeError) as error:
            raise ValueError("Bundle 标识必须是 UUID") from error

    @staticmethod
    def _is_code_source_type(source_type: str) -> bool:
        normalized = source_type.strip().lower().replace("-", "_").replace(" ", "_")
        return normalized in {"code", "code_snippet"}

    @staticmethod
    def _normalize_similarity_content(content: object) -> str:
        if not isinstance(content, str):
            return ""
        return content.replace("\r\n", "\n").replace("\r", "\n").strip()

    @staticmethod
    def _similarity_token_count(content: str) -> int:
        return len(
            re.findall(
                r"[A-Za-z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]|[^\W\d_]",
                content,
                flags=re.UNICODE,
            )
        )

    @staticmethod
    def _similarity_details(left: str, right: str) -> tuple[float, int, int]:
        matcher = SequenceMatcher(a=left, b=right, autojunk=False)
        blocks = matcher.get_matching_blocks()
        matched_length = sum(block.size for block in blocks)
        longest_match = max((block.size for block in blocks), default=0)
        return matcher.ratio(), matched_length, longest_match

    @classmethod
    def _is_meaningful_similarity(
        cls,
        left: str,
        right: str,
        similarity: float,
        matched_length: int,
        longest_match: int,
    ) -> bool:
        if similarity < 0.72:
            return False
        if min(len(left), len(right)) < 20:
            return False
        if min(cls._similarity_token_count(left), cls._similarity_token_count(right)) < 4:
            return False
        shorter_length = min(len(left), len(right))
        if matched_length < max(12, int(shorter_length * 0.45)):
            return False
        return longest_match >= max(8, int(shorter_length * 0.2))

    @staticmethod
    def _normalize_name(name: str) -> str:
        normalized_name = name.strip() if isinstance(name, str) else ""
        if not normalized_name:
            raise ValueError("收藏集名称不能为空")
        return normalized_name

    @staticmethod
    def _normalize_id(value: int | str) -> int:
        try:
            normalized_id = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError("编号必须是正整数") from error
        if normalized_id < 1:
            raise ValueError("编号必须是正整数")
        return normalized_id

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
