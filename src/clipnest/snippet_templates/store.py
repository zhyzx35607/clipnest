"""Persistence and rendering for reusable fill-in text templates."""

from __future__ import annotations

import re
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path


_FIELD = re.compile(r"\{\{\s*(?=[^{}\s])([^{}]*?)\s*\}\}")


def extract_fields(body: str) -> list[str]:
    """Return distinct ``{{field}}`` names in the order they first appear."""
    if not isinstance(body, str):
        raise ValueError("模板正文必须是字符串")
    return list(dict.fromkeys(match.group(1).strip() for match in _FIELD.finditer(body)))


def missing_fields(body: str, values: dict[str, object]) -> list[str]:
    """Return fields without a non-whitespace string value in stable order."""
    fields = extract_fields(body)
    if not isinstance(values, dict):
        raise ValueError("模板字段必须是对象")
    return [
        field
        for field in fields
        if not isinstance(values.get(field), str) or not values[field].strip()
    ]


def fill_template(body: str, values: dict[str, object]) -> str:
    """Replace named fields with supplied text; missing values become empty."""
    if not isinstance(body, str):
        raise ValueError("模板正文必须是字符串")
    if not isinstance(values, dict):
        raise ValueError("模板字段必须是对象")

    def replace(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        value = values.get(name, "")
        return value if isinstance(value, str) else str(value)

    return _FIELD.sub(replace, body)


class SnippetTemplateStore:
    """Store templates alongside ClipNest's SQLite data."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:" and not self.database_path.startswith("file:"):
            self.database_path = str(Path(self.database_path).expanduser())
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            self.database_path,
            check_same_thread=False,
            uri=self.database_path.startswith("file:"),
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute(
            """CREATE TABLE IF NOT EXISTS snippet_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                body TEXT NOT NULL,
                source_clip_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_snippet_templates_updated "
            "ON snippet_templates(updated_at DESC, id DESC)"
        )
        self._connection.commit()

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def list_templates(self, query: str | None = None) -> list[dict[str, object]]:
        with self._lock:
            if query and query.strip():
                pattern = f"%{query.strip()}%"
                rows = self._connection.execute(
                    "SELECT * FROM snippet_templates WHERE name LIKE ? OR body LIKE ? "
                    "ORDER BY updated_at DESC, id DESC",
                    (pattern, pattern),
                ).fetchall()
            else:
                rows = self._connection.execute(
                    "SELECT * FROM snippet_templates ORDER BY updated_at DESC, id DESC"
                ).fetchall()
            return [self._template_dict(row) for row in rows]

    def get_template(self, template_id: int | str) -> dict[str, object]:
        normalized_id = self._normalize_id(template_id)
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM snippet_templates WHERE id = ?", (normalized_id,)
            ).fetchone()
            if row is None:
                raise LookupError("找不到这个模板")
            return self._template_dict(row)

    def save_template(
        self,
        name: str,
        body: str,
        template_id: int | str | None = None,
        source_clip_id: int | str | None = None,
    ) -> dict[str, object]:
        if not isinstance(name, str) or not isinstance(body, str):
            raise ValueError("模板名称和正文必须是字符串")
        normalized_name = name.strip()
        normalized_body = body
        if not normalized_name:
            raise ValueError("请填写模板名称")
        if not normalized_body.strip():
            raise ValueError("请填写模板正文")
        normalized_id = self._normalize_id(template_id) if template_id is not None else None
        normalized_clip_id = (
            self._normalize_id(source_clip_id) if source_clip_id is not None else None
        )
        now = datetime.now(UTC).isoformat(timespec="seconds")

        with self._lock, self._connection:
            if normalized_id is None:
                cursor = self._connection.execute(
                    "INSERT INTO snippet_templates "
                    "(name, body, source_clip_id, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (normalized_name, normalized_body, normalized_clip_id, now, now),
                )
                normalized_id = int(cursor.lastrowid)
            else:
                if self._connection.execute(
                    "SELECT 1 FROM snippet_templates WHERE id = ?", (normalized_id,)
                ).fetchone() is None:
                    raise LookupError("找不到这个模板")
                self._connection.execute(
                    "UPDATE snippet_templates SET name = ?, body = ?, "
                    "source_clip_id = COALESCE(?, source_clip_id), updated_at = ? WHERE id = ?",
                    (normalized_name, normalized_body, normalized_clip_id, now, normalized_id),
                )
            return self.get_template(normalized_id)

    def create_template(
        self,
        name: str,
        body: str,
        source_clip_id: int | str | None = None,
    ) -> dict[str, object]:
        return self.save_template(name, body, source_clip_id=source_clip_id)

    def update_template(
        self, template_id: int | str, name: str, body: str
    ) -> dict[str, object]:
        return self.save_template(name, body, template_id=template_id)

    def delete_template(self, template_id: int | str) -> None:
        normalized_id = self._normalize_id(template_id)
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "DELETE FROM snippet_templates WHERE id = ?", (normalized_id,)
            )
            if not cursor.rowcount:
                raise LookupError("找不到这个模板")

    @staticmethod
    def _normalize_id(value: int | str) -> int:
        try:
            normalized = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("编号必须是正整数") from exc
        if normalized < 1:
            raise ValueError("编号必须是正整数")
        return normalized

    @staticmethod
    def _template_dict(row: sqlite3.Row) -> dict[str, object]:
        body = str(row["body"])
        return {
            "id": row["id"],
            "name": row["name"],
            "body": body,
            "fields": extract_fields(body),
            "source_clip_id": row["source_clip_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
