#!/usr/bin/env python3
"""Exercise tagged snippet filtering and offline HTML gallery export."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TAG_A = "offlinegalleryalpha"
TAG_B = "offlinegallerybeta"
OTHER_TAG = "offlinegalleryother"
MISSING_TAG = "offlinegallerynomatch"
TARGET_TITLE = "Offline snippet gallery target"
TARGET_CONTENT = (
    "def offline_gallery_smoke():\n"
    '    return "OFFLINE_GALLERY_CODE_INCLUDED"\n'
)
A_ONLY_TITLE = "Offline snippet gallery alpha only"
B_ONLY_TITLE = "Offline snippet gallery beta only"
UNRELATED_TITLE = "Offline snippet gallery unrelated"
NON_CODE_TITLE = "Offline snippet gallery non-code match"


def run_html_export(
    database_path: Path, tags: list[str], output_path: Path
) -> subprocess.CompletedProcess[str]:
    """Run the real HTML-export CLI against the temporary database."""

    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part
        for part in (str(ROOT / "src"), environment.get("PYTHONPATH", ""))
        if part
    )
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "clipnest",
            "export-snippets-html",
            *tags,
            "--output",
            str(output_path),
            "--db-path",
            str(database_path),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


def seed_clips(database_path: Path) -> None:
    """Create matching and distractor clips in an isolated SQLite database."""

    from clipnest.collections import CollectionStore

    store = CollectionStore(database_path)
    try:
        store.create_clip(
            title=TARGET_TITLE,
            content=TARGET_CONTENT,
            source_type="code",
            language="python",
            tags=[TAG_A, TAG_B],
        )
        store.create_clip(
            title=A_ONLY_TITLE,
            content='print("ALPHA_ONLY_SHOULD_BE_EXCLUDED")\n',
            source_type="code",
            language="python",
            tags=[TAG_A],
        )
        store.create_clip(
            title=B_ONLY_TITLE,
            content='print("BETA_ONLY_SHOULD_BE_EXCLUDED")\n',
            source_type="code",
            language="python",
            tags=[TAG_B],
        )
        store.create_clip(
            title=UNRELATED_TITLE,
            content='print("UNRELATED_SHOULD_BE_EXCLUDED")\n',
            source_type="code",
            language="python",
            tags=[OTHER_TAG],
        )
        store.create_clip(
            title=NON_CODE_TITLE,
            content="NON_CODE_SHOULD_BE_EXCLUDED",
            source_type="text",
            tags=[TAG_A, TAG_B],
        )
    finally:
        store.close()


def run_smoke() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-offline-gallery-") as directory:
        directory_path = Path(directory)
        database_path = directory_path / "clipnest.sqlite3"
        seed_clips(database_path)

        gallery_path = directory_path / "matching-snippets.html"
        result = run_html_export(database_path, [TAG_A, TAG_B], gallery_path)
        assert result.returncode == 0, (
            f"HTML export exited {result.returncode}: {result.stderr}\n"
            f"stdout: {result.stdout}"
        )
        assert gallery_path.is_file(), f"CLI did not write {gallery_path}"
        gallery = gallery_path.read_text(encoding="utf-8")
        assert TARGET_TITLE in gallery, gallery
        assert "python" in gallery, gallery
        assert "OFFLINE_GALLERY_CODE_INCLUDED" in gallery, gallery
        for excluded in (
            A_ONLY_TITLE,
            B_ONLY_TITLE,
            UNRELATED_TITLE,
            NON_CODE_TITLE,
            "ALPHA_ONLY_SHOULD_BE_EXCLUDED",
            "BETA_ONLY_SHOULD_BE_EXCLUDED",
            "UNRELATED_SHOULD_BE_EXCLUDED",
            "NON_CODE_SHOULD_BE_EXCLUDED",
        ):
            assert excluded not in gallery, f"Unexpected {excluded!r} in gallery"

        empty_path = directory_path / "empty-snippets.html"
        empty_result = run_html_export(
            database_path, [TAG_A, MISSING_TAG], empty_path
        )
        assert empty_result.returncode == 0, (
            f"Empty HTML export exited {empty_result.returncode}: "
            f"{empty_result.stderr}\nstdout: {empty_result.stdout}"
        )
        assert empty_path.is_file(), f"CLI did not write {empty_path}"
        empty_gallery = empty_path.read_text(encoding="utf-8")
        assert "暂无代码片段" in empty_gallery, empty_gallery
        assert TARGET_TITLE not in empty_gallery, empty_gallery


def main() -> None:
    run_smoke()
    print("PASS: tagged offline snippet gallery HTML export")


if __name__ == "__main__":
    main()
