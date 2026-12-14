#!/usr/bin/env python3
"""Exercise recovery of searchable text from a real image through the UI."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLE_URL = "https://commons.wikimedia.org/wiki/Special:FilePath/Stop_sign.jpg"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 45
HTTP_TIMEOUT_SECONDS = 20
SERVER_START_TIMEOUT_SECONDS = 30
OCR_TIMEOUT_SECONDS = 120
IMAGE_FORMATS = {
    "BMP": (".bmp", "image/bmp"),
    "GIF": (".gif", "image/gif"),
    "JPEG": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
    "TIFF": (".tiff", "image/tiff"),
    "WEBP": (".webp", "image/webp"),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        default=os.environ.get("CLIPNEST_IMAGE_TEXT_OUTPUT_DIR"),
        help="parent directory for persistent run artifacts (default: TMPDIR)",
    )
    return parser.parse_args()


def create_output_dir(explicit_directory: str | None) -> Path:
    root = (
        Path(explicit_directory).expanduser()
        if explicit_directory
        else Path(os.environ.get("TMPDIR") or "/tmp") / "clipnest-image-text-recovery"
    )
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="run-", dir=root))


def command_output(command: list[str], timeout: int = 5) -> dict[str, Any]:
    executable = shutil.which(command[0])
    if executable is None:
        return {"available": False, "command": command[0]}
    try:
        result = subprocess.run(
            [executable, *command[1:]],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"available": True, "command": command[0], "timed_out": True}
    return {
        "available": result.returncode == 0,
        "command": command[0],
        "returncode": result.returncode,
        "output": (result.stdout or result.stderr).strip(),
    }


def collect_runtime_conditions() -> dict[str, Any]:
    tesseract_languages = command_output(["tesseract", "--list-langs"])
    return {
        "python": sys.version.split()[0],
        "node": command_output(["node", "--version"]),
        "tesseract": command_output(["tesseract", "--version"]),
        "tesseract_languages": tesseract_languages,
        "required_tesseract_languages": ["chi_sim", "eng"],
        "bounds": {
            "sample_download_timeout_seconds": DOWNLOAD_TIMEOUT_SECONDS,
            "http_timeout_seconds": HTTP_TIMEOUT_SECONDS,
            "server_start_timeout_seconds": SERVER_START_TIMEOUT_SECONDS,
            "ocr_timeout_seconds": OCR_TIMEOUT_SECONDS,
            "browser_phase_timeout_seconds": 300,
            "max_image_bytes": MAX_IMAGE_BYTES,
            "browser_default_action_timeout_seconds": 60,
        },
    }


def save_validation(path: Path, validation: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(validation, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def download_sample(url: str, destination: Path) -> tuple[bytes, str, str]:
    request = Request(
        url,
        headers={
            "Accept": "image/*",
            "User-Agent": "ClipNest image-text recovery smoke/1.0",
        },
    )
    try:
        with urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            image_bytes = response.read(MAX_IMAGE_BYTES + 1)
            final_url = response.geturl()
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        raise RuntimeError(
            f"Could not download the real sample image from {url}: {error}. "
            "Check network access or set CLIPNEST_IMAGE_TEXT_SAMPLE_URL to another real image URL."
        ) from error

    if not image_bytes:
        raise RuntimeError(f"The sample image URL returned an empty response: {url}")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise RuntimeError("The sample image exceeds ClipNest's 20 MiB upload limit.")

    try:
        with Image.open(BytesIO(image_bytes)) as image:
            image.verify()
            image_format = image.format
    except Exception as error:
        raise RuntimeError(f"The sample URL did not return a valid image: {url}") from error

    if image_format not in IMAGE_FORMATS:
        raise RuntimeError(f"Unsupported downloaded image format: {image_format}")
    extension, mime_type = IMAGE_FORMATS[image_format]
    destination = destination.with_suffix(extension)
    destination.write_bytes(image_bytes)
    return image_bytes, final_url, mime_type


def choose_search_term(raw_text: str, excluded_text: str = "") -> str:
    candidates = list(
        re.finditer(r"[A-Za-z0-9]{4,}|[\u3400-\u9fff]{2,}", raw_text)
    )
    for match in candidates:
        candidate = match.group(0)
        if re.fullmatch(r"[\u3400-\u9fff]+", candidate):
            candidate = candidate[:4]
        if candidate.casefold() not in excluded_text.casefold():
            return candidate
    raise RuntimeError(
        "Tesseract returned no searchable word (four Latin/digit characters or "
        "two CJK characters) absent from the clip title. Choose a real sample image "
        "with clearer text."
    )


def choose_correction_search_term(raw_text: str, excluded_text: str = "") -> str:
    while True:
        candidate = f"clipnestfix{uuid.uuid4().hex}"
        if (
            candidate.casefold() not in raw_text.casefold()
            and candidate.casefold() not in excluded_text.casefold()
        ):
            return candidate


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def start_server(database_path: Path, log_path: Path):
    port = reserve_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["OMP_THREAD_LIMIT"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"

    log = log_path.open("w", encoding="utf-8")
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "clipnest.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
        text=True,
    )
    for _ in range(SERVER_START_TIMEOUT_SECONDS * 10):
        if server.poll() is not None:
            log.close()
            raise RuntimeError(
                f"ClipNest server failed to start; inspect {log_path}"
            )
        try:
            with urlopen(base_url, timeout=1):
                return server, base_url, log
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    stop_server(server, log)
    raise RuntimeError(f"ClipNest server startup timed out; inspect {log_path}")


def stop_server(server: subprocess.Popen[str], log) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    if not log.closed:
        log.close()


def request_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> Any:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None
    request = Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            content = response.read()
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned {error.code}: {details}") from error
    return json.loads(content) if content else None


def run_browser(
    phase: str,
    base_url: str,
    image_path: Path,
    screenshot_path: Path,
    title: str,
    clip_id: int | None,
    ocr_json_path: Path,
    search_term: str | None,
    correction_search_term: str | None,
    output_dir: Path,
) -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("Node.js is required for the Chromium recovery smoke.")
    arguments = [
        node,
        str(ROOT / "scripts" / "image_text_recovery_browser.cjs"),
        phase,
        base_url,
        str(image_path),
        str(screenshot_path),
        title,
        str(clip_id or ""),
        str(ocr_json_path),
        search_term or "",
        correction_search_term or "",
    ]
    result = subprocess.run(
        arguments,
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=300,
    )
    (output_dir / f"browser-{phase}.stdout.log").write_text(
        result.stdout, encoding="utf-8"
    )
    (output_dir / f"browser-{phase}.stderr.log").write_text(
        result.stderr, encoding="utf-8"
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(
            f"Chromium phase {phase} failed with exit code {result.returncode}: {detail}"
        )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError(f"Chromium phase {phase} returned no validation JSON.")
    try:
        return json.loads(lines[-1])
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"Chromium phase {phase} returned invalid JSON; inspect its saved log."
        ) from error


def main() -> int:
    arguments = parse_args()
    output_dir = create_output_dir(arguments.output_dir)
    validation_path = output_dir / "validation.json"
    database_path = output_dir / "clipnest.sqlite3"
    source_path = output_dir / "source-image"
    ocr_json_path = output_dir / "ocr.json"
    screenshot_path = output_dir / "search-detail.png"
    sample_url = os.environ.get("CLIPNEST_IMAGE_TEXT_SAMPLE_URL", DEFAULT_SAMPLE_URL)
    validation: dict[str, Any] = {
        "status": "running",
        "sample_url": sample_url,
        "output_dir": str(output_dir),
        "database_path": str(database_path),
        "source_image_path": str(source_path),
        "screenshot_path": str(screenshot_path),
        "runtime_conditions": collect_runtime_conditions(),
        "phases": {},
    }
    stage = "download"
    save_validation(validation_path, validation)

    try:
        image_bytes, final_url, mime_type = download_sample(sample_url, source_path)
        source_path = next(output_dir.glob("source-image.*"))
        with Image.open(source_path) as image:
            image_dimensions = [image.width, image.height]
        validation.update(
            {
                "final_image_url": final_url,
                "source_image_path": str(source_path),
                "source_image_sha256": hashlib.sha256(image_bytes).hexdigest(),
                "source_image_bytes": len(image_bytes),
                "source_image_dimensions": image_dimensions,
                "mime_type": mime_type,
            }
        )
        save_validation(validation_path, validation)

        title = f"Image-text recovery smoke {int(time.time())}"
        stage = "upload-and-ocr"
        first_log = output_dir / "server-initial.log"
        server, base_url, server_log = start_server(database_path, first_log)
        try:
            uploaded = run_browser(
                "upload-ocr",
                base_url,
                source_path,
                screenshot_path,
                title,
                None,
                ocr_json_path,
                None,
                None,
                output_dir,
            )
            clip_id = int(uploaded["clip_id"])
            raw_text = str(uploaded["raw_ocr_text"])
            if not raw_text.strip():
                raise RuntimeError("Tesseract returned empty text for the downloaded image.")
            search_term = choose_search_term(raw_text, title)
            correction_search_term = choose_correction_search_term(raw_text, title)
            ocr_json_path.write_text(
                json.dumps(
                    {
                        "raw_ocr_text": raw_text,
                        "search_term": search_term,
                        "correction_search_term": correction_search_term,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            before_save = request_json(
                base_url,
                f"/api/clips?{urlencode({'q': search_term})}",
            )
            before_save_text = request_json(
                base_url, f"/api/clips/{clip_id}/image-text"
            )
            if before_save_text.get("raw_ocr_text") != raw_text:
                raise RuntimeError("Raw OCR text changed before correction was saved.")
            if before_save_text.get("corrected_ocr_text") != raw_text:
                raise RuntimeError(
                    "Corrected text did not initialize from OCR before manual correction."
                )
            if not any(int(clip["id"]) == clip_id for clip in before_save):
                raise RuntimeError("OCR-derived search failed before manual correction.")
            validation["phases"]["upload_and_ocr"] = uploaded
            validation["clip_id"] = clip_id
            validation["title"] = title
            validation["raw_ocr_text"] = raw_text
            validation["search_term_from_ocr"] = search_term
            validation["correction_search_term"] = correction_search_term
            validation["api_search_before_correction"] = {
                "query": search_term,
                "matching_clip_ids": [int(clip["id"]) for clip in before_save],
                "target_found": True,
            }
            save_validation(validation_path, validation)

            stage = "save-corrected-text"
            saved = run_browser(
                "save-and-search",
                base_url,
                source_path,
                screenshot_path,
                title,
                clip_id,
                ocr_json_path,
                search_term,
                correction_search_term,
                output_dir,
            )
            corrected_text = f"{raw_text}\n{correction_search_term}"
            saved_text = request_json(
                base_url, f"/api/clips/{clip_id}/image-text"
            )
            if saved_text.get("raw_ocr_text") != raw_text:
                raise RuntimeError("Saving corrected text changed the raw OCR text.")
            if saved_text.get("corrected_ocr_text") != corrected_text:
                raise RuntimeError("The edited corrected OCR text was not persisted.")
            saved_search = request_json(
                base_url,
                f"/api/clips?{urlencode({'q': correction_search_term})}",
            )
            if not any(int(clip["id"]) == clip_id for clip in saved_search):
                raise RuntimeError("Corrected-only search failed after saving.")
            validation["phases"]["save_and_search"] = saved
            validation["persisted_text_after_save"] = saved_text
            validation["api_search_after_correction"] = {
                "query": correction_search_term,
                "matching_clip_ids": [int(clip["id"]) for clip in saved_search],
                "target_found": True,
            }
            save_validation(validation_path, validation)
        finally:
            stop_server(server, server_log)

        stage = "restart-persistence"
        server, base_url, server_log = start_server(
            database_path, output_dir / "server-restart.log"
        )
        try:
            persisted_text = request_json(base_url, f"/api/clips/{clip_id}/image-text")
            if persisted_text.get("raw_ocr_text") != raw_text:
                raise RuntimeError("Raw OCR text did not persist after restarting ClipNest.")
            corrected_text = f"{raw_text}\n{correction_search_term}"
            if persisted_text.get("corrected_ocr_text") != corrected_text:
                raise RuntimeError(
                    "Corrected OCR text did not persist after restarting ClipNest."
                )
            after_restart = request_json(
                base_url,
                f"/api/clips?{urlencode({'q': correction_search_term})}",
            )
            if not any(int(clip["id"]) == clip_id for clip in after_restart):
                raise RuntimeError(
                    "Corrected-only search failed after restarting ClipNest."
                )
            reopened = run_browser(
                "restart-search-detail",
                base_url,
                source_path,
                screenshot_path,
                title,
                clip_id,
                ocr_json_path,
                search_term,
                correction_search_term,
                output_dir,
            )
            validation["phases"]["restart_search_detail"] = reopened
            validation["api_search_after_restart"] = {
                "query": correction_search_term,
                "matching_clip_ids": [int(clip["id"]) for clip in after_restart],
                "target_found": True,
            }
        finally:
            stop_server(server, server_log)

        validation["status"] = "passed"
        validation["artifacts"] = {
            "database": str(database_path),
            "source_image": str(source_path),
            "ocr_json": str(ocr_json_path),
            "screenshot": str(screenshot_path),
            "validation": str(validation_path),
            "server_logs": [
                str(output_dir / "server-initial.log"),
                str(output_dir / "server-restart.log"),
            ],
        }
        save_validation(validation_path, validation)
        print(json.dumps(validation, ensure_ascii=False, indent=2))
        print(f"Artifacts retained in: {output_dir}")
        return 0
    except Exception as error:
        validation["status"] = "failed"
        validation["failed_stage"] = stage
        validation["error"] = str(error)
        save_validation(validation_path, validation)
        print(f"Recovery smoke failed during {stage}: {error}", file=sys.stderr)
        print(f"Artifacts retained in: {output_dir}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
