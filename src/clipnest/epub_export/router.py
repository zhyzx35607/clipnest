"""Download saved clips and themed collections as EPUB books."""

from __future__ import annotations

from typing import Callable
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response

from clipnest.collections import CollectionStore
from clipnest.epub_export import build_epub
from clipnest.offline_snapshots import SnapshotStore


def create_router(
    get_store: Callable[..., CollectionStore],
    get_snapshot_store: Callable[..., SnapshotStore],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/clips/{clip_id}/epub")
    def export_clip(
        clip_id: int,
        store: CollectionStore = Depends(get_store),
        snapshots: SnapshotStore = Depends(get_snapshot_store),
    ) -> Response:
        clip = store.get_clip(clip_id)
        return _download(str(clip["title"]), [clip], snapshots)

    @router.get("/api/collections/{collection_id}/epub")
    def export_collection(
        collection_id: int,
        store: CollectionStore = Depends(get_store),
        snapshots: SnapshotStore = Depends(get_snapshot_store),
    ) -> Response:
        collection = next(
            (item for item in store.list_collections() if item["id"] == collection_id),
            None,
        )
        if collection is None:
            raise LookupError("找不到收藏集")
        return _download(
            str(collection["name"]),
            store.list_clips(collection_id=collection_id),
            snapshots,
        )

    @router.get("/api/shared/{share_id}/epub")
    def export_shared_collection(
        share_id: str,
        store: CollectionStore = Depends(get_store),
        snapshots: SnapshotStore = Depends(get_snapshot_store),
    ) -> Response:
        page = store.get_shared_collection_by_share_id(share_id)
        return _download(
            str(page["title"]),
            page["clips"],
            snapshots,
            description=str(page["description"]),
        )

    return router


def _download(
    title: str,
    clips: list[dict],
    snapshots: SnapshotStore,
    description: str = "",
) -> Response:
    items = []
    for clip in clips:
        item = dict(clip)
        snapshot = snapshots.load_snapshot(clip["id"])
        if snapshot:
            if snapshot["content"]:
                item["content"] = snapshot["content"]
            item["url"] = clip.get("url") or snapshot["source_url"]
        items.append(item)
    filename = quote((title.strip() or "ClipNest 剪藏") + ".epub", safe="")
    return Response(
        build_epub(title, items, description),
        media_type="application/epub+zip",
        headers={
            "Content-Disposition": (
                'attachment; filename="clipnest.epub"; '
                f"filename*=UTF-8''{filename}"
            )
        },
    )
