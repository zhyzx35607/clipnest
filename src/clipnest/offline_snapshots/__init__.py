"""Fetch and persist readable copies of saved web pages."""

from .store import SnapshotStore, fetch_page

__all__ = ["SnapshotStore", "fetch_page"]
