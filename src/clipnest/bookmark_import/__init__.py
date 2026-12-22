"""Import helpers for browser bookmark files."""

from .parser import (
    BookmarkRecord,
    parse_bookmark_entries,
    parse_bookmark_json_entries,
    parse_bookmarks,
)

__all__ = [
    "BookmarkRecord",
    "parse_bookmark_entries",
    "parse_bookmark_json_entries",
    "parse_bookmarks",
]
