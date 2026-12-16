#!/usr/bin/env python3
"""通过真实浏览器验证剪藏保存、搜索和 Markdown 导出。"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
SEARCH_TERM = "保存复核关键词"
TARGET_TITLE = "中文剪藏恢复验证"
TARGET_URL = "https://docs.example.test/articles/clipnest-recovery"
TARGET_CONTENT = "这是一段中文正文，包含可检索词：保存复核关键词。"
UNRELATED_TITLE = "无关的中文剪藏"


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        return super()._format_usage(usage, actions, groups, prefix or "用法：")


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def stop_server(server: subprocess.Popen[str]) -> None:
    if server.poll() is None:
        server.send_signal(signal.SIGINT)
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def start_server(
    database_path: Path, log_path: Path
) -> tuple[subprocess.Popen[str], str]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    with log_path.open("w", encoding="utf-8") as server_log:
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
            stdout=subprocess.DEVNULL,
            stderr=server_log,
            text=True,
            encoding="utf-8",
        )

    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                stop_server(server)
                details = log_path.read_text(encoding="utf-8")
                raise RuntimeError(f"ClipNest 服务在启动期间退出：\n{details}")
            try:
                with urlopen(f"{base_url}/", timeout=2) as response:
                    if response.status == 200:
                        return server, base_url
            except (HTTPError, URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(0.1)
        stop_server(server)
        details = log_path.read_text(encoding="utf-8")
        raise RuntimeError(
            f"ClipNest 服务在 30 秒内未就绪：\n{details}"
        )
    except BaseException:
        stop_server(server)
        raise


def locate_chromium(playwright: Any) -> Path:
    chromium = playwright.chromium
    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    if executable is None:
        executable = chromium.executable_path
    executable_path = Path(executable)
    browser_root = Path(
        os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"
        )
    )
    if not executable_path.is_file():
        candidates = sorted(
            (
                *browser_root.glob("chromium-*/chrome-linux/chrome"),
                *browser_root.glob("chromium-*/chrome-linux64/chrome"),
            ),
            key=lambda candidate: int(
                candidate.parent.parent.name.removeprefix("chromium-")
            ),
            reverse=True,
        )
        if candidates:
            executable_path = candidates[0]
        else:
            raise RuntimeError(
                "未找到缓存的 Chromium 可执行文件"
                f"（已检查 {executable_path} 和 {browser_root}）"
            )
    return executable_path


def save_clip(
    page: Any, base_url: str, title: str, url: str, content: str, tags: str = ""
) -> dict[str, Any]:
    page.locator("#clipUrl").fill(url)
    page.locator("#clipContent").fill(content)
    page.locator("#clipTitle").fill(title)
    page.locator("#clipTags").fill(tags)
    with page.expect_response(
        lambda response: response.url == f"{base_url}/api/clips"
        and response.request.method == "POST"
    ) as response_info:
        page.locator('#clipForm button[type="submit"]').click()
    response = response_info.value
    assert response.status == 201, (
        f"保存剪藏返回 HTTP {response.status}：{response.url}"
    )
    saved_clip = response.json()
    assert saved_clip.get("title") == title, saved_clip
    assert saved_clip.get("url") == url, saved_clip
    assert saved_clip.get("content") == content, saved_clip
    page.locator(
        f'#clipList input[data-clip-id="{saved_clip["id"]}"]'
    ).wait_for(state="visible")
    page.locator("#successNotice").wait_for(state="visible")
    return saved_clip


def assert_browser_flow(
    base_url: str, artifacts_dir: Path, download_path: Path
) -> tuple[int, int]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "浏览器界面冒烟测试需要安装 Python Playwright"
        ) from error

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=str(locate_chromium(playwright)),
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page()
            errors: list[str] = []
            save_statuses: list[int] = []
            page.on("pageerror", lambda error: errors.append(f"页面错误：{error}"))
            page.on(
                "console",
                lambda message: errors.append(f"控制台错误：{message.text}")
                if message.type == "error"
                else None,
            )
            page.on(
                "response",
                lambda response: errors.append(
                    f"HTTP {response.status}: {response.url}"
                )
                if response.status >= 500
                else None,
            )
            page.goto(base_url, wait_until="domcontentloaded")
            page.locator("#homeView").wait_for(state="visible")
            page.wait_for_function(
                "() => !document.querySelector('#clipList .loading')"
            )

            target_clip = save_clip(
                page,
                base_url,
                TARGET_TITLE,
                TARGET_URL,
                TARGET_CONTENT,
                "恢复验证, 中文",
            )
            save_statuses.append(201)
            save_clip(
                page,
                base_url,
                UNRELATED_TITLE,
                "https://docs.example.test/ci-recovery-unrelated",
                "这条剪藏不包含目标检索关键词。",
            )
            save_statuses.append(201)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(
                "expectedCount => "
                "document.querySelectorAll('#clipList .clip-card').length === expectedCount",
                arg=2,
            )

            page.locator("#queryFilter").fill(SEARCH_TERM)
            page.wait_for_function(
                "() => document.querySelectorAll('#clipList .clip-card').length === 1"
            )
            matching_card = page.locator("#clipList .clip-card").first
            assert TARGET_TITLE in matching_card.inner_text(), (
                f"搜索未找到已保存的目标剪藏：{matching_card.inner_text()}"
            )
            source_link = matching_card.locator(".clip-source-link")
            assert source_link.count() == 1, "匹配剪藏应显示一个原始来源链接"
            assert source_link.get_attribute("href") == TARGET_URL, (
                f"剪藏卡片来源链接不正确：{source_link.get_attribute('href')}"
            )
            assert UNRELATED_TITLE not in page.locator("#clipList").inner_text(), (
                "搜索结果包含无关剪藏"
            )
            screenshot_path = artifacts_dir / "clip-search.png"
            page.screenshot(path=str(screenshot_path), full_page=True)

            selection = page.locator("#clipList input[data-clip-id]")
            assert selection.count() == 1, "搜索后应恰有一条剪藏可供选择"
            selection.check()
            download_button = page.locator("#downloadSelectedMarkdown")
            download_button.wait_for(state="visible")
            assert download_button.is_enabled(), "选中剪藏后 Markdown 下载按钮应可用"
            with page.expect_response(
                lambda response: response.url.endswith(
                    "/api/bundle-export/download"
                )
                and response.request.method == "POST",
                timeout=15000,
            ) as export_response_info:
                with page.expect_download(timeout=15000) as download_info:
                    download_button.click()
            export_response = export_response_info.value
            assert export_response.status == 200, (
                f"Markdown 导出返回 HTTP {export_response.status}"
            )
            headers = export_response.headers
            content_type = headers.get("content-type", "")
            assert content_type.startswith("text/markdown"), headers
            content_disposition = headers.get("content-disposition", "")
            assert "attachment" in content_disposition, headers
            assert "filename*=UTF-8''" in content_disposition, headers
            response_body = export_response.body()
            assert response_body, "Markdown 导出的 HTTP 响应正文为空"
            download = download_info.value
            assert download.suggested_filename == "收藏导出.md", (
                f"Markdown 下载文件名不符合预期：{download.suggested_filename}"
            )
            download.save_as(str(download_path))

            downloaded_body = download_path.read_bytes()
            assert downloaded_body == response_body, (
                "浏览器下载文件与实际 HTTP 响应正文不同"
            )
            markdown = response_body.decode("utf-8")
            assert TARGET_TITLE in markdown, markdown
            expected_source = (
                "- 来源：[https://docs\\.example\\.test/articles/clipnest\\-recovery]"
                "(<https://docs.example.test/articles/clipnest-recovery>)"
            )
            assert expected_source in markdown, markdown
            assert TARGET_CONTENT in markdown, markdown
            assert UNRELATED_TITLE not in markdown, (
                "Markdown 导出包含已被搜索排除的剪藏"
            )
            assert target_clip["id"] > 0
            assert not errors, f"检测到浏览器错误：{'；'.join(errors)}"
            return len(save_statuses), export_response.status
        finally:
            browser.close()


def artifacts_directory(requested_path: Path | None) -> Path:
    temporary_root = Path(tempfile.gettempdir()).resolve()
    if requested_path is None:
        return Path(
            tempfile.mkdtemp(prefix="clipnest-ci-recovery-", dir=temporary_root)
        )

    directory = requested_path.expanduser().resolve()
    if not directory.is_relative_to(temporary_root):
        raise ValueError(f"冒烟测试产物目录必须位于 {temporary_root} 下")
    directory.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="run-", dir=directory))


def run_smoke(requested_artifacts_dir: Path | None = None) -> Path:
    output_directory = artifacts_directory(requested_artifacts_dir)
    download_path = output_directory / "收藏导出.md"
    screenshot_path = output_directory / "clip-search.png"
    log_path = output_directory / "uvicorn.log"
    with tempfile.TemporaryDirectory(
        prefix="runtime-", dir=output_directory
    ) as runtime_directory:
        database_path = Path(runtime_directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path, log_path)
        try:
            save_count, export_status = assert_browser_flow(
                base_url, output_directory, download_path
            )
        finally:
            stop_server(server)
    if not screenshot_path.is_file() or not download_path.is_file():
        raise AssertionError("冒烟测试未生成截图或 Markdown 下载文件")
    print("通过：中文剪藏保存、刷新检索与 Markdown 导出均已通过")
    print(f"HTTP: {save_count} 次保存均返回 201；Markdown 导出返回 {export_status}")
    print(f"证据目录：{output_directory}")
    print(f"浏览器截图：{screenshot_path}")
    print(f"下载文件：{download_path}（{download_path.stat().st_size} 字节）")
    print(f"服务日志：{log_path}")
    return output_directory


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="用真实浏览器验证中文剪藏保存与导出。",
        add_help=False,
        formatter_class=ChineseHelpFormatter,
    )
    options = parser.add_argument_group("选项")
    options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    options.add_argument(
        "--artifacts-dir",
        type=Path,
        metavar="临时产物目录",
        help="将截图、Markdown 下载和服务日志保存到指定临时目录。",
    )
    arguments = parser.parse_args()
    run_smoke(arguments.artifacts_dir)
