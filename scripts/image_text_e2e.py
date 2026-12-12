#!/usr/bin/env python3
"""用临时 SQLite、真实 Tesseract 和 Chromium 检查截图文字流程。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
FONT_CANDIDATES = (
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
)
CLIP_TITLE = "本地 OCR 端到端验证"


def choose_font() -> Path:
    override = os.environ.get("CLIPNEST_TEST_FONT")
    candidates = (Path(override),) if override else FONT_CANDIDATES
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError("需要 Noto CJK 测试字体，请安装 fonts-noto-cjk 或设置 CLIPNEST_TEST_FONT")


def create_screenshot(path: Path) -> bytes:
    image = Image.new("RGB", (760, 150), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(choose_font()), 48)
    draw.text((20, 12), "订单号 A202612345", font=font, fill="black")
    draw.text((20, 78), "Reference REF-EN-4821", font=font, fill="black")
    image.save(path, format="PNG")
    return path.read_bytes()


def start_server(database_path: Path, log_path: Path, path_override: str | None = None):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["OMP_THREAD_LIMIT"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    if path_override is not None:
        environment["PATH"] = path_override

    log = log_path.open("w", encoding="utf-8")
    try:
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "clipnest.app:app",
                "--host",
                "127.0.0.1",
                "--fd",
                str(listener.fileno()),
                "--log-level",
                "warning",
            ],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=log,
            text=True,
            pass_fds=(listener.fileno(),),
        )
    finally:
        listener.close()
    for _ in range(300):
        if server.poll() is not None:
            log.close()
            raise RuntimeError(f"ClipNest 服务未能启动：\n{log_path.read_text(encoding='utf-8')}")
        try:
            with urlopen(base_url, timeout=1):
                return server, base_url, log
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    stop_server(server, log)
    raise RuntimeError(f"ClipNest 服务启动超时：\n{log_path.read_text(encoding='utf-8')}")


def stop_server(server: subprocess.Popen[str], log) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    log.close()


def run_browser(phase: str, base_url: str, screenshot: Path, *arguments: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("截图文字端到端检查需要 Node.js")
    result = subprocess.run(
        [
            node,
            str(ROOT / "scripts" / "image_text_browser.cjs"),
            phase,
            base_url,
            str(screenshot),
            CLIP_TITLE,
            *arguments,
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=300,
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode:
        if result.stderr:
            print(result.stderr, file=sys.stderr, end="")
        raise RuntimeError(f"Chromium 阶段 {phase} 失败，退出码 {result.returncode}")
    output = result.stdout.strip().splitlines()
    if not output:
        raise RuntimeError(f"Chromium 阶段 {phase} 没有输出验证结果")
    return json.loads(output[-1])


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-image-text-e2e-") as temporary:
        directory = Path(temporary)
        database_path = directory / "clipnest.sqlite3"
        screenshot_path = directory / "mixed-language.png"
        image_bytes = create_screenshot(screenshot_path)
        log_path = directory / "server.log"

        server, base_url, log = start_server(database_path, log_path)
        try:
            uploaded = run_browser("upload", base_url, screenshot_path)
            clip_id = int(uploaded["clip_id"])
        finally:
            stop_server(server, log)

        server, base_url, log = start_server(database_path, log_path)
        try:
            reopened = run_browser("restart-search", base_url, screenshot_path, str(clip_id))
        finally:
            stop_server(server, log)

        missing_binary = run_browser_with_dependency(
            database_path,
            log_path,
            screenshot_path,
            clip_id,
            path_override="",
            expected_message="未找到 Tesseract OCR",
        )

        shim_directory = directory / "tesseract-eng-only"
        shim_directory.mkdir()
        shim_path = shim_directory / "tesseract"
        shim_path.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "--list-langs" ]; then\n'
            "  printf 'List of available languages (1):\\neng\\n'\n"
            "  exit 0\n"
            "fi\n"
            "exit 1\n",
            encoding="utf-8",
        )
        shim_path.chmod(0o755)
        missing_chinese = run_browser_with_dependency(
            database_path,
            log_path,
            screenshot_path,
            clip_id,
            path_override=str(shim_directory),
            expected_message="缺少语言包 chi_sim",
        )

        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        print(json.dumps({
            "commit": commit,
            "clip_id": clip_id,
            "screenshot_sha256": hashlib.sha256(image_bytes).hexdigest(),
            "upload_recognize_revise_copy": uploaded,
            "restart_search_image_highlight": reopened,
            "missing_tesseract_guidance": missing_binary,
            "missing_chinese_language_guidance": missing_chinese,
        }, ensure_ascii=False, indent=2))


def run_browser_with_dependency(
    database_path: Path,
    log_path: Path,
    screenshot: Path,
    clip_id: int,
    *,
    path_override: str,
    expected_message: str,
) -> dict:
    server, base_url, log = start_server(database_path, log_path, path_override)
    try:
        return run_browser(
            "dependency-message",
            base_url,
            screenshot,
            str(clip_id),
            expected_message,
        )
    finally:
        stop_server(server, log)


if __name__ == "__main__":
    main()
