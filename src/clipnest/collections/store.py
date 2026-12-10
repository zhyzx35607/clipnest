"""Persistence for saved clips, tags, and user collections."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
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
        self._connection = sqlite3.connect(
            self.database_path,
            check_same_thread=False,
            uri=self.database_path.startswith("file:"),
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._create_schema()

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
    ) -> dict[str, object]:
        source_type = source_type.strip().lower() if isinstance(source_type, str) else ""
        if source_type not in {"web", "link", "text"}:
            raise ValueError("剪藏类型必须是 web、link 或 text")
        normalized_content = content.strip() if isinstance(content, str) else ""
        if content is not None and not isinstance(content, str):
            raise ValueError("剪藏内容必须是字符串")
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
        elif source_type == "text" and normalized_content:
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

        with self._lock, self._connection:
            if normalized_collection_id is not None:
                self._require_collection(normalized_collection_id)
            cursor = self._connection.execute(
                "INSERT INTO clips (url, title, source_domain, created_at, content, source_type, "
                "notes, updated_at, in_inbox) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    normalized_url,
                    display_title,
                    source_domain,
                    created_at,
                    normalized_content,
                    source_type,
                    normalized_notes,
                    created_at,
                    int(bool(send_to_inbox)),
                ),
            )
            clip_id = cursor.lastrowid
            self._connection.executemany(
                "INSERT INTO clip_tags (clip_id, tag) VALUES (?, ?)",
                ((clip_id, tag) for tag in normalized_tags),
            )
            if normalized_collection_id is not None:
                self._connection.execute(
                    "INSERT INTO clip_collections (collection_id, clip_id) VALUES (?, ?)",
                    (normalized_collection_id, clip_id),
                )
                self._connection.execute(
                    "UPDATE collections SET updated_at = ? WHERE id = ?",
                    (self._now(), normalized_collection_id),
                )
            return self._get_clip(clip_id)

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
        title: str,
        tags: list[str] | tuple[str, ...] | None,
        notes: str,
        collection_id: int | str | None = None,
    ) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        if not isinstance(title, str) or not isinstance(notes, str):
            raise ValueError("标题和备注必须是字符串")
        normalized_tags = self._normalize_tags(tags)
        normalized_title = title.strip()
        normalized_notes = notes.strip()
        normalized_collection_id = (
            self._normalize_id(collection_id) if collection_id is not None else None
        )
        with self._lock, self._connection:
            self._require_clip(normalized_id)
            if normalized_collection_id is not None:
                self._require_collection(normalized_collection_id)
            now = self._now()
            self._connection.execute(
                "UPDATE clips SET title = ?, notes = ?, updated_at = ? WHERE id = ?",
                (normalized_title, normalized_notes, now, normalized_id),
            )
            self._connection.execute("DELETE FROM clip_tags WHERE clip_id = ?", (normalized_id,))
            self._connection.executemany(
                "INSERT INTO clip_tags (clip_id, tag) VALUES (?, ?)",
                ((normalized_id, tag) for tag in normalized_tags),
            )
            if normalized_collection_id is not None:
                cursor = self._connection.execute(
                    "INSERT OR IGNORE INTO clip_collections (collection_id, clip_id) VALUES (?, ?)",
                    (normalized_collection_id, normalized_id),
                )
                if cursor.rowcount:
                    self._connection.execute(
                        "UPDATE collections SET updated_at = ? WHERE id = ?",
                        (now, normalized_collection_id),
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

    def list_clips(
        self,
        collection_id: int | str | None = None,
        tag: str | None = None,
        source: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, object]]:
        clauses: list[str] = []
        parameters: list[object] = []

        if collection_id is not None:
            collection_id = self._normalize_id(collection_id)
            with self._lock:
                self._require_collection(collection_id)
            clauses.append(
                "EXISTS (SELECT 1 FROM clip_collections cc "
                "WHERE cc.clip_id = clips.id AND cc.collection_id = ?)"
            )
            parameters.append(collection_id)

        if tag is not None and tag.strip():
            clauses.append(
                "EXISTS (SELECT 1 FROM clip_tags ct WHERE ct.clip_id = clips.id "
                "AND lower(ct.tag) = lower(?))"
            )
            parameters.append(tag.strip())

        if source is not None and source.strip():
            clauses.append("lower(source_domain) = lower(?)")
            parameters.append(self._normalize_source_filter(source))

        if query is not None and query.strip():
            search_pattern = f"%{query.strip()}%"
            clauses.append(
                "(title LIKE ? OR url LIKE ? OR content LIKE ? OR notes LIKE ? OR EXISTS ("
                "SELECT 1 FROM clip_tags ct WHERE ct.clip_id = clips.id AND ct.tag LIKE ?))"
            )
            parameters.extend([search_pattern] * 5)

        where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._connection.execute(
                f"SELECT clips.* FROM clips {where_clause} ORDER BY created_at DESC, id DESC",
                parameters,
            ).fetchall()
            return [self._clip_dict(row) for row in rows]

    def get_clip(self, clip_id: int | str) -> dict[str, object]:
        normalized_id = self._normalize_id(clip_id)
        with self._lock:
            return self._get_clip(normalized_id)

    def create_collection(self, name: str) -> dict[str, object]:
        normalized_name = self._normalize_name(name)
        now = self._now()
        with self._lock, self._connection:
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

    def add_clip(self, collection_id: int | str, clip_id: int | str) -> dict[str, object]:
        normalized_collection_id = self._normalize_id(collection_id)
        normalized_clip_id = self._normalize_id(clip_id)
        with self._lock, self._connection:
            self._require_collection(normalized_collection_id)
            self._require_clip(normalized_clip_id)
            cursor = self._connection.execute(
                "INSERT OR IGNORE INTO clip_collections (collection_id, clip_id) VALUES (?, ?)",
                (normalized_collection_id, normalized_clip_id),
            )
            if cursor.rowcount:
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
                    source_type TEXT NOT NULL DEFAULT 'web',
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT,
                    in_inbox INTEGER NOT NULL DEFAULT 0,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS clips_created_at_idx ON clips(created_at DESC);
                CREATE INDEX IF NOT EXISTS clips_source_domain_idx ON clips(source_domain);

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

                CREATE TABLE IF NOT EXISTS clip_collections (
                    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
                    clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
                    PRIMARY KEY (collection_id, clip_id)
                );
                CREATE INDEX IF NOT EXISTS clip_collections_clip_idx ON clip_collections(clip_id);
                """
            )
            columns = {
                row["name"]
                for row in self._connection.execute("PRAGMA table_info(clips)").fetchall()
            }
            migrations = {
                "content": "TEXT NOT NULL DEFAULT ''",
                "source_type": "TEXT NOT NULL DEFAULT 'web'",
                "notes": "TEXT NOT NULL DEFAULT ''",
                "updated_at": "TEXT",
                "in_inbox": "INTEGER NOT NULL DEFAULT 0",
                "completed_at": "TEXT",
            }
            for name, definition in migrations.items():
                if name not in columns:
                    self._connection.execute(
                        f"ALTER TABLE clips ADD COLUMN {name} {definition}"
                    )
            self._connection.execute(
                "UPDATE clips SET updated_at = created_at WHERE updated_at IS NULL"
            )

    def _get_clip(self, clip_id: int) -> dict[str, object]:
        row = self._connection.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
        if row is None:
            raise LookupError("找不到剪藏")
        return self._clip_dict(row)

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
            "url": row["url"],
            "title": row["title"],
            "source_domain": row["source_domain"],
            "created_at": row["created_at"],
            "content": row["content"],
            "source_type": row["source_type"],
            "notes": row["notes"],
            "updated_at": row["updated_at"],
            "in_inbox": bool(row["in_inbox"]),
            "inbox": bool(row["in_inbox"]),
            "completed_at": row["completed_at"],
            "collection_id": collection_ids[0] if collection_ids else None,
            "collection_ids": collection_ids,
            "tags": [tag_row["tag"] for tag_row in tags],
        }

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

    def _require_collection(self, collection_id: int) -> None:
        if self._connection.execute(
            "SELECT 1 FROM collections WHERE id = ?", (collection_id,)
        ).fetchone() is None:
            raise LookupError("找不到收藏集")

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
