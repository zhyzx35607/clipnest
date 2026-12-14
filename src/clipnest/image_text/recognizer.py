"""通过本机 Tesseract 识别中文和英文图片文字。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

LANGUAGE_LIST_TIMEOUT_SECONDS = 10
RECOGNITION_TIMEOUT_SECONDS = 120


class ImageTextError(RuntimeError):
    """图片识别失败，或本机缺少 OCR 依赖。"""


def recognize_image(
    image: bytes | bytearray | memoryview | str | Path,
    *,
    lang: str = "chi_sim+eng",
    executable: str = "tesseract",
) -> str:
    """使用本机 Tesseract 识别图片，返回 UTF-8 文字结果。

    ``image`` 可以是图片字节，也可以是本地文件路径。识别不会调用网络服务。
    """
    command = shutil.which(executable)
    if command is None:
        raise ImageTextError(
            "未找到 Tesseract OCR。Ubuntu/Debian 请运行 "
            "sudo apt install tesseract-ocr tesseract-ocr-chi-sim；"
            "macOS 请运行 brew install tesseract。"
        )

    requested_languages = [language.strip() for language in lang.split("+")]
    if not requested_languages or any(not language for language in requested_languages):
        raise ValueError("OCR 语言参数无效")

    try:
        available = subprocess.run(
            [command, "--list-langs"],
            capture_output=True,
            check=True,
            timeout=LANGUAGE_LIST_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise ImageTextError("读取 Tesseract 语言包列表超时。") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip()
        raise ImageTextError(f"无法读取 Tesseract 语言包列表：{detail}") from exc

    language_output = available.stdout.decode("utf-8", errors="replace")
    installed_languages = set(language_output.splitlines()[1:])
    missing_languages = [
        language for language in requested_languages if language not in installed_languages
    ]
    if missing_languages:
        missing = ", ".join(missing_languages)
        packages = " ".join(f"tesseract-ocr-{language.replace('_', '-')}" for language in missing_languages)
        raise ImageTextError(
            f"Tesseract 缺少语言包 {missing}。Ubuntu/Debian 请运行 "
            f"sudo apt install {packages}。"
        )

    command_args = [command, "stdin", "stdout", "-l", lang]
    input_bytes: bytes | None = None
    if isinstance(image, (bytes, bytearray, memoryview)):
        input_bytes = bytes(image)
        if not input_bytes:
            raise ValueError("图片内容不能为空")
    else:
        image_path = Path(image)
        if not image_path.is_file():
            raise ValueError(f"图片文件不存在：{image_path}")
        command_args[1] = str(image_path)

    try:
        environment = os.environ.copy()
        environment.setdefault("OMP_THREAD_LIMIT", "1")
        result = subprocess.run(
            command_args,
            input=input_bytes,
            capture_output=True,
            check=True,
            env=environment,
            timeout=RECOGNITION_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise ImageTextError("Tesseract 识别超时，请尝试较小的图片。") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip()
        raise ImageTextError(f"Tesseract 识别失败：{detail}") from exc

    return result.stdout.decode("utf-8", errors="replace").strip()
