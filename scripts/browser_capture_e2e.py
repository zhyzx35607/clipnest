#!/usr/bin/env python3
"""通过真实 ClipNest 页面和书签脚本检查浏览器网页剪藏流程。"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
CLIP_TITLE = "本地浏览器剪藏验证样例"
CLIP_CONTENT = (
    "这是一篇用于浏览器剪藏端到端验证的本地文章。正文包含唯一检索词 "
    "CLIPNEST-CAPTURE-7429，以及第二句内容。"
)
_BROWSER_SCRIPT = r"""
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const [baseUrl, articleUrl, expectedTitle, expectedContent, searchTerm] = process.argv.slice(1);

(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"]
  });
  const context = await browser.newContext();
  const browserErrors = [];
  const watchErrors = page => {
    page.on("console", message => {
      if (message.type() === "error") browserErrors.push(`console: ${message.text()}`);
    });
    page.on("pageerror", error => browserErrors.push(`pageerror: ${error.message}`));
    page.on("response", response => {
      if (response.status() >= 500) browserErrors.push(`HTTP ${response.status()}: ${response.url()}`);
    });
  };
  try {
    const settingsPage = await context.newPage();
    watchErrors(settingsPage);
    await settingsPage.goto(`${baseUrl}/?settings=1`, { waitUntil: "domcontentloaded" });
    const bookmarklet = await settingsPage.locator("#bookmarkletCode").inputValue();
    assert.ok(bookmarklet.startsWith("javascript:"), "设置页没有生成书签脚本");

    const articlePage = await context.newPage();
    watchErrors(articlePage);
    await articlePage.goto(articleUrl, { waitUntil: "domcontentloaded" });
    assert.equal(await articlePage.title(), expectedTitle);
    assert.equal(await articlePage.evaluate(() => String(window.getSelection()).trim()), "");
    await articlePage.evaluate(code => {
      const launcher = document.createElement("button");
      launcher.id = "bookmarkletLauncher";
      launcher.type = "button";
      launcher.textContent = "Run ClipNest bookmarklet";
      launcher.addEventListener("mousedown", event => event.preventDefault());
      launcher.addEventListener("click", () => (0, eval)(code.slice("javascript:".length)));
      document.body.append(launcher);
    }, bookmarklet);

    const capturePagePromise = context.waitForEvent("page");
    await articlePage.locator("#bookmarkletLauncher").click();
    const capturePage = await capturePagePromise;
    await capturePage.waitForURL(url => url.pathname === "/quick-capture", { waitUntil: "domcontentloaded" });
    assert.equal(await capturePage.locator("#captureTitle").inputValue(), expectedTitle);
    assert.equal(await capturePage.locator("#captureUrl").inputValue(), articleUrl);
    assert.equal(await capturePage.locator("#captureContent").inputValue(), expectedContent);

    const saveResponsePromise = capturePage.waitForResponse(response =>
      response.url().endsWith("/api/clips") && response.request().method() === "POST"
    );
    await capturePage.getByRole("button", { name: "保存剪藏" }).click();
    const saveResponse = await saveResponsePromise;
    assert.equal(saveResponse.status(), 201);
    const saved = await saveResponse.json();
    const clipId = saved.id;
    assert.ok(Number.isInteger(clipId), "保存接口没有返回剪藏编号");

    const appPage = await context.newPage();
    watchErrors(appPage);
    await appPage.goto(baseUrl, { waitUntil: "domcontentloaded" });
    const clipCard = appPage.locator("#clipList article.clip-card").filter({ hasText: expectedTitle });
    await clipCard.waitFor();
    assert.equal(await appPage.locator("#clipList article.clip-card").count(), 1);
    assert.equal(await clipCard.locator('button[data-action="open-clip"]').innerText(), expectedTitle);
    assert.equal(await clipCard.locator(".clip-summary").innerText(), expectedContent);
    assert.equal(await clipCard.locator(".clip-source-link").getAttribute("href"), articleUrl);

    await clipCard.locator('button[data-action="open-clip"]').click();
    await appPage.locator("#detailDialog[open]").waitFor();
    const detail = appPage.locator("#detailBody");
    await detail.getByText(expectedContent, { exact: true }).waitFor();
    const detailUrl = detail.locator("a.detail-url");
    assert.equal(await detailUrl.getAttribute("href"), articleUrl);

    await appPage.locator("#closeDialog").click();
    await appPage.locator("#queryFilter").fill(searchTerm);
    await appPage.locator("#filterForm").evaluate(form => form.requestSubmit());
    const searchResult = appPage.locator("#clipList article.clip-card").filter({ hasText: expectedTitle });
    await searchResult.waitFor();
    assert.equal(await appPage.locator("#clipList article.clip-card").count(), 1);
    assert.equal(await searchResult.locator('button[data-action="open-clip"]').getAttribute("data-id"), String(clipId));
    assert.deepEqual(browserErrors, [], `浏览器运行期间出现错误：${browserErrors.join("; ")}`);

    console.log(JSON.stringify({
      clip_id: clipId,
      title: expectedTitle,
      url: articleUrl,
      captured_content: expectedContent,
      visible_in_list: true,
      visible_in_detail: true,
      searchable_by_body: searchTerm
    }, null, 2));
    await context.close();
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def start_clipnest(database_path: Path, log_path: Path):
    port = reserve_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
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
        stdout=subprocess.DEVNULL,
        stderr=log,
        text=True,
    )

    for _ in range(300):
        if server.poll() is not None:
            log.close()
            raise RuntimeError(f"ClipNest 服务未能启动：\n{log_path.read_text(encoding='utf-8')}")
        try:
            with urlopen(base_url, timeout=1):
                return server, base_url, log
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)

    stop_clipnest(server, log)
    raise RuntimeError(f"ClipNest 服务启动超时：\n{log_path.read_text(encoding='utf-8')}")


def stop_clipnest(server: subprocess.Popen[str], log) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    log.close()


def start_fixture_server() -> tuple[ThreadingHTTPServer, str]:
    page = (
        "<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\">"
        f"<title>{CLIP_TITLE}</title><body><nav>导航与版权信息，不应被误认为文章正文。</nav><article id=\"articleText\">"
        f"{CLIP_CONTENT}</article></body></html>"
    ).encode("utf-8")

    class FixtureHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/article":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    return server, f"http://127.0.0.1:{port}/article"


def run_browser(base_url: str, article_url: str) -> None:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("浏览器剪藏端到端检查需要 Node.js")

    result = subprocess.run(
        [
            node,
            "-e",
            _BROWSER_SCRIPT,
            base_url,
            article_url,
            CLIP_TITLE,
            CLIP_CONTENT,
            "CLIPNEST-CAPTURE-7429",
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
        if "Cannot find module 'playwright'" in result.stderr:
            raise RuntimeError("缺少 Playwright 依赖，请先运行 npm ci")
        raise RuntimeError(f"Chromium 浏览器剪藏检查失败，退出码 {result.returncode}")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-browser-capture-e2e-") as temporary:
        directory = Path(temporary)
        database_path = directory / "clipnest.sqlite3"
        log_path = directory / "server.log"
        fixture_server, article_url = start_fixture_server()
        server = None
        log = None
        try:
            server, base_url, log = start_clipnest(database_path, log_path)
            run_browser(base_url, article_url)
        finally:
            if server is not None and log is not None:
                stop_clipnest(server, log)
            fixture_server.shutdown()
            fixture_server.server_close()


if __name__ == "__main__":
    main()
