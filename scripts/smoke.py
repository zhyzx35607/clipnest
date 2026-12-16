#!/usr/bin/env python3
"""通过真实 FastAPI 进程、浏览器与 SQLite 验证剪藏流程。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from xml.etree import ElementTree
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
BROWSER_SMOKE_TIMEOUT = 90
EXTENSION_SMOKE_TIMEOUT = 180
BUNDLE_SMOKE_IMAGE = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02"
    "0000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082"
)


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/article":
            self.send_error(404)
            return
        document = (
            "<!doctype html><html><head>"
            "<title>Clipnest 本地验证文章</title>"
            '<meta name="description" content="用于验证快速剪藏网页预览。">'
            "</head><body><nav>导航栏文字不应进入正文</nav>"
            "<main><article><h1>Clipnest 本地验证文章</h1>"
            "<p>这是一段用于验证离线正文快照的本地文章内容。它由本地 HTTP 测试网页提供，"
            "用来确认网页正文提取与保存流程正常运行。</p>"
            "<p>重启应用后仍应能读到这段保存的正文，并且详情页要继续展示标题和原始网页链接。</p>"
            "</article></main></body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(document)))
        self.end_headers()
        self.wfile.write(document)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def start_fixture_server() -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    fixture = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    host, port = fixture.server_address
    return fixture, thread, f"http://{host}:{port}/article"


def stop_fixture_server(
    fixture: ThreadingHTTPServer, thread: threading.Thread
) -> None:
    fixture.shutdown()
    fixture.server_close()
    thread.join(timeout=5)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def request(
    base_url: str,
    path: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> Any:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urlopen(req, timeout=15) as response:
        result = response.read()
        return json.loads(result) if result else None


def page(base_url: str, path: str) -> str:
    with urlopen(f"{base_url}{path}", timeout=15) as response:
        return response.read().decode("utf-8")


def post_form_page(base_url: str, path: str, fields: dict[str, str]) -> str:
    data = urlencode(fields).encode("utf-8")
    req = Request(
        f"{base_url}{path}",
        data=data,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(req, timeout=15) as response:
        return response.read().decode("utf-8")


def start_server(database_path: Path) -> tuple[subprocess.Popen[str], str]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["CLIPNEST_DB_PATH"] = str(database_path)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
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
        stderr=subprocess.PIPE,
        text=True,
    )

    for _ in range(300):
        if server.poll() is not None:
            details = stop_server(server)
            raise RuntimeError(f"FastAPI 服务启动失败：\n{details}")
        try:
            page(base_url, "/")
            return server, base_url
        except (URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    details = stop_server(server)
    raise RuntimeError(f"FastAPI 服务在 30 秒内未就绪：\n{details}")


def stop_server(server: subprocess.Popen[str]) -> str:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    details = server.stderr.read() if server.stderr else ""
    if server.stderr:
        server.stderr.close()
    return details


def next_clip_id(result: dict[str, Any]) -> int | None:
    next_clip = result["next"]
    if isinstance(next_clip, dict):
        return next_clip["id"]
    return next_clip


def with_virtual_display(command: list[str], purpose: str) -> list[str]:
    xvfb_run = shutil.which("xvfb-run")
    if xvfb_run is not None:
        return [xvfb_run, "-a", *command]
    if not os.environ.get("DISPLAY"):
        raise RuntimeError(f"{purpose}需要图形环境或 xvfb-run")
    return command


def run_browser_script(base_url: str, script: str, *arguments: str) -> None:
    """用真实 Chromium 执行页面流程。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("模板剪贴板冒烟检查需要 Node.js")
    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    available = subprocess.run(
        [node, "-e", "require.resolve(process.env.CLIPNEST_PLAYWRIGHT_MODULE)"],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=10,
    )
    if available.returncode != 0:
        raise RuntimeError("缺少 Playwright 浏览器测试依赖，请先运行 npm ci")

    command = [node, "-e", script, base_url, *arguments]
    if os.environ.get("CLIPNEST_HEADED_SMOKE") == "1":
        command = with_virtual_display(command, "系统剪贴板冒烟检查")
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("真实浏览器页面冒烟检查失败")


def snippet_template_browser_smoke(base_url: str, collection_name: str) -> None:
    """从真实文字剪藏转为模板，预览、复制、粘贴并保存生成结果。"""
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, collectionName] = process.argv.slice(1);
const sourceTitle = '待转换通知原文';
const sourceText = '各位好，王宁负责「ClipNest」，项目将于2026年12月20日发布。请王宁关注后续安排。';
const templateName = '项目发布通知';
const templateBody = '各位好，{{姓名}}负责「{{项目}}」，项目将于{{日期}}发布。请{{姓名}}关注后续安排。';
const expected = '各位好，林青负责「ClipNest 下一版」，项目将于2027年1月5日发布。请林青关注后续安排。';

(async () => {
  const browser = await chromium.launch({
    headless: process.env.CLIPNEST_HEADED_SMOKE !== '1',
    args: ['--no-sandbox', '--disable-dev-shm-usage']
  });
  try {
    const context = await browser.newContext();
    await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: baseUrl });
    const page = await context.newPage();
    await page.goto(baseUrl);
    await page.locator('#clipTitle').fill(sourceTitle);
    await page.locator('#clipContent').fill(sourceText);
    await page.locator('#sendToInbox').uncheck();
    await page.locator('#clipForm button[type="submit"]').click();
    await page.locator('#successNotice').waitFor({ state: 'visible' });
    assert.match(await page.locator('#successNotice').textContent(), /剪藏已保存/);

    await page.locator('#queryFilter').fill(sourceTitle);
    await page.locator('#filterForm button[type="submit"]').click();
    const sourceClip = page.locator('button[data-action="open-clip"]').filter({ hasText: sourceTitle });
    await sourceClip.waitFor();
    await sourceClip.click();
    await page.locator('#detailDialog[open]').waitFor();
    assert.equal(await page.locator('#detailBody').textContent().then(text => text.includes(sourceText)), true);
    await page.locator('#makeTemplateFromClip').click();
    await page.locator('#templateDialog[open]').waitFor();

    await page.locator('#templateName').fill(templateName);
    await page.locator('#templateBody').fill(templateBody);
    assert.equal(await page.locator('#templateFields input[data-template-field="姓名"]').count(), 1,
      '重复的姓名字段只应生成一个输入框');
    assert.equal(await page.locator('#templateFields input[data-template-field="项目"]').count(), 1);
    assert.equal(await page.locator('#templateFields input[data-template-field="日期"]').count(), 1);
    await page.locator('#templateFields input[data-template-field="姓名"]').fill('林青');
    await page.locator('#templateFields input[data-template-field="项目"]').fill('ClipNest 下一版');
    await page.locator('#templateFields input[data-template-field="日期"]').fill('2027年1月5日');
    assert.equal(await page.locator('#templatePreview').textContent(), expected,
      '编辑字段时预览应立即生成完整通知');

    await page.locator('#copyTemplateResult').click();
    await page.waitForFunction(() => document.querySelector('#successNotice')?.textContent.includes('已复制'));
    const editorPage = await context.newPage();
    await editorPage.goto(baseUrl);
    await editorPage.evaluate(() => {
      const element = document.createElement('textarea');
      element.id = 'clipboardEditor';
      element.setAttribute('aria-label', '剪贴板粘贴核对编辑器');
      document.body.append(element);
    });
    await editorPage.locator('#clipboardEditor').focus();
    await editorPage.keyboard.press('Control+V');
    await editorPage.waitForFunction(expectedText =>
      document.querySelector('#clipboardEditor')?.value === expectedText, expected);
    assert.equal(await editorPage.locator('#clipboardEditor').inputValue(), expected,
      '真实 Chromium 剪贴板粘贴到编辑器后的全文应与预览一致');

    await page.locator('#templateResultCollection').selectOption({ label: collectionName });
    await page.locator('#saveTemplateResult').click();
    await page.waitForFunction(() => document.querySelector('#successNotice')?.textContent.includes('已保存并加入收藏集'));
    console.log('模板转换、重复字段、实时预览、剪贴板粘贴与收藏检查通过');
    await context.close();
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    run_browser_script(base_url, browser_script, collection_name)


def snippet_template_reopen_browser_smoke(base_url: str, template_name: str) -> None:
    """应用重启后搜索已保存模板，重新填写并核对预览。"""
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, templateName] = process.argv.slice(1);
const expected = '各位好，林青负责「ClipNest 下一版」，项目将于2027年1月5日发布。请林青关注后续安排。';

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(`${baseUrl}/?templates=1`);
    await page.locator('#templateQuery').fill(templateName);
    await page.locator('#templateSearchForm').evaluate(form => form.requestSubmit());
    const openTemplate = page.locator('#templateList button[data-action="open-template"]');
    await openTemplate.waitFor();
    assert.equal(await page.locator('#templateList .template-card h3').textContent(), templateName);
    await openTemplate.click();
    await page.locator('#templateDialog[open]').waitFor();
    assert.equal(await page.locator('#templateName').inputValue(), templateName);
    assert.equal(await page.locator('#templateFields input[data-template-field="姓名"]').count(), 1);
    await page.locator('#templateFields input[data-template-field="姓名"]').fill('林青');
    await page.locator('#templateFields input[data-template-field="项目"]').fill('ClipNest 下一版');
    await page.locator('#templateFields input[data-template-field="日期"]').fill('2027年1月5日');
    assert.equal(await page.locator('#templatePreview').textContent(), expected);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    environment_args = [template_name]
    # The reopen step needs no clipboard permission and can run headless.
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("模板恢复冒烟检查需要 Node.js")
    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    command = [node, "-e", browser_script, base_url, *environment_args]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("重启后填空模板浏览器检查失败")


def text_compare_browser_smoke(base_url: str) -> None:
    """从剪藏列表打开文字对比，逐处查看差异并复制两侧原文。"""
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl] = process.argv.slice(1);
const leftTitle = '对比检查·原稿';
const rightTitle = '对比检查·修订稿';
const leftText = '主题：项目通知\n您好，王宁：\n请在 周五 前完成接口。\n状态：旧版仅支持单条收藏\n删除：旧方案\n保留：部署日期不变\n旧版专属：批量导出关闭\n结尾：谢谢';
const rightText = '主题：项目通知\n您好，林青：\n请在周五前完成接口。\n状态：现在支持并排比较\n保留：部署日期不变\n新增：可以比较收藏\n新增：复制任意一侧原文\n结尾：谢谢';

(async () => {
  const browser = await chromium.launch({
    headless: process.env.CLIPNEST_HEADED_SMOKE !== '1',
    args: ['--no-sandbox', '--disable-dev-shm-usage']
  });
  try {
    const context = await browser.newContext();
    await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: baseUrl });
    const page = await context.newPage();
    const failedRequests = [];
    page.on('requestfailed', request => failedRequests.push(`${request.method()} ${request.url()}: ${request.failure()?.errorText || 'failed'}`));
    page.on('response', response => {
      if (response.status() >= 400) failedRequests.push(`${response.status()} ${response.url()}`);
    });
    await page.goto(baseUrl);

    async function saveTextClip(title, content) {
      await page.locator('#clipTitle').fill(title);
      await page.locator('#clipContent').fill(content);
      await page.locator('#sendToInbox').uncheck();
      await page.locator('#clipForm button[type="submit"]').click();
      try {
        await page.waitForFunction(() =>
          document.querySelector('#successNotice')?.textContent.includes('剪藏已保存'));
      } catch (error) {
        const state = await page.evaluate(() => ({
          successNotice: document.querySelector('#successNotice')?.textContent,
          notice: document.querySelector('#notice')?.textContent,
          title: document.querySelector('#clipTitle')?.value,
          content: document.querySelector('#clipContent')?.value,
          savedTitles: [...document.querySelectorAll('#clipList .clip-card h3')].map(node => node.textContent)
        }));
        console.error('保存文字收藏失败：', JSON.stringify({ title, state, failedRequests }));
        throw error;
      }
    }
    await saveTextClip(leftTitle, leftText);
    await saveTextClip(rightTitle, rightText);

    await page.locator('#queryFilter').fill(leftTitle);
    await page.locator('#filterForm button[type="submit"]').click();
    const leftCard = page.locator('#clipList .clip-card').filter({ hasText: leftTitle });
    await leftCard.waitFor();
    await leftCard.locator('[data-action="compare-clip"]').click();
    await page.locator('#compareLeftClip').waitFor();
    const leftId = await page.locator('#compareLeftClip').inputValue();
    assert.ok(leftId, '从收藏列表打开的左侧应自动选中原稿');
    await page.locator('#compareRightClip').selectOption({ label: rightTitle });
    await page.locator('#runCompare').click();
    await page.locator('#comparisonResults .diff-row').first().waitFor();

    const diffRows = page.locator('#comparisonResults .diff-row');
    assert.ok(await diffRows.count() >= 5, '应展示行级新增、删除和改动');
    assert.ok(await page.locator('.diff-row[data-kind="insert"]').count() >= 1, '应突出新增行');
    assert.ok(await page.locator('.diff-row[data-kind="delete"]').count() >= 1, '应突出删除行');
    assert.ok(await page.locator('.diff-inline-added').count() >= 1, '应突出行内新增');
    assert.ok(await page.locator('.diff-inline-removed').count() >= 1, '应突出行内删除');
    assert.ok((await diffRows.allTextContents()).join('\n').includes('王宁'));
    assert.ok((await diffRows.allTextContents()).join('\n').includes('林青'));

    const changePosition = page.locator('#changePosition');
    await page.locator('#nextChange').click();
    const secondPosition = await changePosition.textContent();
    assert.match(secondPosition, /2\s*\//, '下一处应跳到第 2 处改动');
    const currentBeforePrevious = await page.locator('.diff-row.current').textContent();
    await page.locator('#previousChange').click();
    assert.match(await changePosition.textContent(), /1\s*\//, '上一处应返回第 1 处改动');
    assert.notEqual(await page.locator('.diff-row.current').textContent(), currentBeforePrevious,
      '跳转应更新当前改动行');

    const changedWithWhitespace = await page.locator('.diff-row.changed').count();
    await page.locator('#ignoreWhitespace').check();
    await page.waitForFunction(expected =>
      document.querySelectorAll('#comparisonResults .diff-row.changed').length < expected,
      changedWithWhitespace);
    const changedIgnoringWhitespace = await page.locator('.diff-row.changed').count();
    assert.ok(changedIgnoringWhitespace < changedWithWhitespace,
      '忽略空白后，只有空格不同的行应不再显示为改动');
    await page.locator('#ignoreWhitespace').uncheck();
    await page.waitForFunction(expected =>
      document.querySelectorAll('#comparisonResults .diff-row.changed').length === expected,
      changedWithWhitespace);

    await page.locator('#copyLeftText').click();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), leftText,
      '复制左侧应得到未带差异标记的完整原文');
    await page.locator('#copyRightText').click();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), rightText,
      '复制右侧应得到未带差异标记的完整原文');

    const saved = await page.evaluate(async ({ leftTitle, rightTitle }) => {
      const response = await fetch('/api/clips');
      const clips = await response.json();
      return clips.filter(clip => [leftTitle, rightTitle].includes(clip.title));
    }, { leftTitle, rightTitle });
    assert.equal(saved.find(clip => clip.title === leftTitle).content, leftText,
      '对比不能修改原收藏');
    assert.equal(saved.find(clip => clip.title === rightTitle).content, rightText,
      '对比不能修改原收藏');

    const pastedLeftText = '临时粘贴的提示词\n中文称呼：周岚\n仅用于本次对比';
    await page.locator('#compareLeftText').fill(pastedLeftText);
    await page.locator('#runCompare').click();
    await page.waitForFunction(expected =>
      [...document.querySelectorAll('#comparisonResults .diff-text')]
        .some(element => element.textContent.includes(expected)),
      '临时粘贴的提示词');
    assert.ok((await diffRows.allTextContents()).join('\n').includes('临时粘贴的提示词'),
      '左侧应支持临时粘贴内容进行对比');
    const savedAfterPaste = await page.evaluate(async ({ leftTitle, rightTitle }) => {
      const clips = await (await fetch('/api/clips')).json();
      return clips.filter(clip => [leftTitle, rightTitle].includes(clip.title));
    }, { leftTitle, rightTitle });
    assert.equal(savedAfterPaste.find(clip => clip.title === leftTitle).content, leftText,
      '临时粘贴不能覆盖左侧原收藏');
    assert.equal(savedAfterPaste.find(clip => clip.title === rightTitle).content, rightText,
      '临时粘贴不能覆盖右侧原收藏');

    await page.goto(baseUrl);
    await page.locator('#queryFilter').fill(leftTitle);
    await page.locator('#filterForm button[type="submit"]').click();
    await page.locator('#clipList button[data-action="open-clip"]').filter({ hasText: leftTitle }).click();
    await page.locator('#detailDialog[open]').waitFor();
    await page.locator('#compareClipFromDetail').click();
    await page.waitForURL(url => url.pathname === '/compare' && url.searchParams.get('left') === leftId);
    console.log('文字对比列表入口、中文行内与行级差异、改动跳转、空白切换、原文复制和临时粘贴检查通过');
    await context.close();
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    run_browser_script(base_url, browser_script)


def browser_smoke(base_url: str, collection_name: str) -> None:
    """Exercise the generated bookmarklet in Chromium using Playwright."""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("浏览器冒烟检查需要 Node.js 20 或更高版本")

    environment = os.environ.copy()
    playwright_module = environment.get("CLIPNEST_PLAYWRIGHT_MODULE", "playwright")
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = playwright_module
    available = subprocess.run(
        [node, "-e", "require.resolve(process.env.CLIPNEST_PLAYWRIGHT_MODULE)"],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=10,
    )
    if available.returncode != 0:
        raise RuntimeError("缺少 Playwright 浏览器测试依赖，请先运行 npm ci")

    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, collectionName] = process.argv.slice(1);
const title = '浏览器实际页面标题';
const pageContent = '浏览器实际文章正文，不依赖文字选区。';

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext();
    const settings = await context.newPage();
    await settings.goto(`${baseUrl}/?settings=1`);
    const bookmarklet = await settings.locator('#bookmarkletLink').getAttribute('href');
    assert.ok(bookmarklet && bookmarklet.startsWith('javascript:'), '设置页应提供可运行的书签脚本');

    const source = await context.newPage();
    await source.goto(`${baseUrl}/`);
    await source.evaluate(({ title, pageContent, bookmarklet }) => {
      document.title = title;
      const article = document.createElement('article');
      article.textContent = pageContent;
      document.body.replaceChildren(article);
      const run = document.createElement('a');
      run.id = 'runBookmarklet';
      run.href = bookmarklet;
      run.textContent = '运行书签按钮';
      document.body.append(run);
    }, { title, pageContent, bookmarklet });

    const popupPromise = source.waitForEvent('popup');
    await source.locator('#runBookmarklet').click();
    const capture = await popupPromise;
    await capture.locator('#captureUrl').waitFor();
    assert.equal(await capture.locator('#captureTitle').inputValue(), title);
    assert.equal(await capture.locator('#captureUrl').inputValue(), `${baseUrl}/`);
    assert.equal(await capture.locator('#captureContent').inputValue(), pageContent);

    await capture.locator('#captureTags').fill('浏览器, 自动保存');
    await capture.locator('#captureNotes').fill('由真实浏览器执行书签按钮保存。');
    await capture.locator('#captureCollection').selectOption({ label: collectionName });
    await capture.locator('#quickCaptureForm button[type="submit"]').click();
    await capture.locator('#successNotice').waitFor({ state: 'visible' });
    assert.match(await capture.locator('#successNotice').textContent(), /已保存到收件箱，并加入/);

    await capture.goto(`${baseUrl}/inbox`);
    await capture.locator('#reviewTitle').waitFor();
    assert.equal(await capture.locator('#reviewTitle').inputValue(), title);
    assert.equal(await capture.locator('#reviewContent').textContent(), pageContent);
    assert.equal(await capture.locator('#reviewCounter').textContent(), '1 条待整理');
    console.log('真实浏览器书签按钮检查通过');
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    result = subprocess.run(
        [node, "-e", browser_script, base_url, collection_name],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("真实浏览器冒烟检查失败")


def browser_extension_smoke(
    base_url: str,
    source_url: str,
    collection_name: str,
    profile_path: Path,
) -> None:
    """用已安装的 MV3 扩展保存网页，并从扩展入口回看剪藏。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("扩展冒烟检查需要 Node.js 20 或更高版本")
    extension_dir = ROOT / "src" / "clipnest" / "browser_extension"
    if not (extension_dir / "manifest.json").is_file():
        raise RuntimeError("找不到本地浏览器扩展")
    test_extension_dir = profile_path.parent / "browser-extension"
    shutil.copytree(extension_dir, test_extension_dir)
    manifest_path = test_extension_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["background"] = {"service_worker": "smoke-worker.js"}
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (test_extension_dir / "smoke-worker.js").write_text("", encoding="utf-8")

    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, sourceUrl, collectionName, extensionDir, profileDir] = process.argv.slice(1);
const title = '扩展真实浏览器页面标题';
const pageContent = '扩展读取并保存的真实网页正文。';
const initialTags = ['扩展初始标签', '快速收藏'];
const editedTag = '收件箱编辑标签';
const duplicateTitle = '相似提示原有收藏';
const duplicateSourceUrl = 'https://saved.example.test/original';
const duplicateContent = 'duplicate-warning-source-67291。原收藏正文包含完整的阅读室记录、细致笔记和逐项核对的资料，供相似内容提示检查来源与原文。';
const similarContent = `${duplicateContent}\n这是新剪藏中补充的一句后续说明。`;

(async () => {
  const context = await chromium.launchPersistentContext(profileDir, {
    headless: false,
    timeout: 120000,
    args: [
      '--no-sandbox',
      '--no-first-run',
      '--no-default-browser-check',
      '--window-size=1280,960',
      `--disable-extensions-except=${extensionDir}`,
      `--load-extension=${extensionDir}`,
    ],
  });
  const extensionWorkerPromise = Promise.resolve(
    context.serviceWorkers().find(worker =>
      worker.url().endsWith('/smoke-worker.js')),
  ).then(worker => worker || context.waitForEvent('serviceworker'));
  try {
    const source = await context.newPage();
    await source.goto(sourceUrl);
    await source.evaluate(({ title, pageContent }) => {
      document.title = title;
      const article = document.createElement('article');
      article.textContent = pageContent;
      document.body.replaceChildren(article);
    }, { title, pageContent });

    await source.bringToFront();
    const extensionWorker = await extensionWorkerPromise;
    assert.match(extensionWorker.url(), /^chrome-extension:\/\/.+\/smoke-worker\.js$/);
    const extensionId = new URL(extensionWorker.url()).host;
    const popup = await context.newPage();
    await source.bringToFront();
    await popup.goto(`chrome-extension://${extensionId}/popup.html`);
    assert.equal(popup.url(), `chrome-extension://${extensionId}/popup.html`);
    await popup.waitForFunction(expectedTitle =>
      document.querySelector('#pageTitle').textContent === expectedTitle, title);
    assert.equal(await popup.locator('#pageTitle').textContent(), title);
    assert.equal(await popup.locator('#pageUrl').textContent(), sourceUrl);
    assert.equal(await popup.locator('#pageContent').inputValue(), pageContent);

    await popup.locator('#serverUrl').fill(baseUrl);
    await popup.locator('#serverUrl').press('Tab');
    await popup.locator('#refreshCollections').click();
    await popup.locator('#collection option').filter({ hasText: collectionName }).waitFor({ state: 'attached' });
    await popup.locator('#collection').selectOption({ label: collectionName });
    const collectionId = Number(await popup.locator('#collection').inputValue());
    await popup.locator('#tags').fill(initialTags.join('，'));
    await popup.locator('#saveClip').click();
    await popup.locator('#openClip').waitFor({ state: 'visible' });
    await popup.waitForFunction(expectedStatus =>
      document.querySelector('#status').textContent.includes(expectedStatus),
    '已保存到收件箱并加入所选收藏集');
    assert.match(await popup.locator('#status').textContent(), /已保存到收件箱并加入所选收藏集/);

    const openClip = popup.locator('#openClip');
    const clipUrl = new URL(await openClip.getAttribute('href'));
    assert.equal(clipUrl.origin, new URL(baseUrl).origin);
    assert.match(clipUrl.searchParams.get('clip') || '', /^\d+$/);
    const detailPromise = context.waitForEvent('page');
    await openClip.click();
    const detail = await detailPromise;
    await detail.waitForURL(clipUrl.href);
    await detail.locator('#detailDialog[open]').waitFor();
    assert.equal(await detail.locator('#detailTitle').textContent(), title);
    const detailBody = await detail.locator('#detailBody').textContent();
    assert.ok(detailBody.includes(sourceUrl));
    assert.ok(detailBody.includes(pageContent));

    const clipId = Number(clipUrl.searchParams.get('clip'));
    const savedClip = await detail.evaluate(async id => {
      const response = await fetch(`/api/clips/${id}`);
      if (!response.ok) throw new Error(`读取剪藏失败：${response.status}`);
      return response.json();
    }, clipId);
    assert.equal(savedClip.title, title);
    assert.equal(savedClip.url, sourceUrl);
    assert.equal(savedClip.content, pageContent);
    assert.deepEqual([...savedClip.tags].sort(), [...initialTags].sort());
    assert.equal(savedClip.collection_id, collectionId);

    await detail.close();
    const library = await context.newPage();
    await library.goto(`${baseUrl}/`);
    await library.locator('#clipList .clip-title').first().waitFor();
    for (const query of [title, pageContent]) {
      await library.locator('#queryFilter').fill(query);
      await library.locator('#filterForm').evaluate(form => form.requestSubmit());
      await library.locator('#clipList .clip-title').filter({ hasText: title }).waitFor();
      assert.equal(await library.locator('#clipList .clip-card').count(), 1);
    }

    await library.goto(`${baseUrl}/inbox`);
    await library.locator('#reviewTitle').waitFor();
    assert.equal(await library.locator('#reviewTitle').inputValue(), title);
    assert.equal(await library.locator('#reviewContent').textContent(), pageContent);
    assert.deepEqual(
      (await library.locator('#reviewTags').inputValue()).split('，').sort(),
      [...initialTags].sort(),
    );
    await library.locator('#reviewTags').fill(editedTag);
    await library.locator('#saveReview').click();
    await library.waitForFunction(async ({ id, tag }) => {
      const clip = await fetch(`/api/clips/${id}`).then(response => response.json());
      return clip.tags.length === 1 && clip.tags[0] === tag;
    }, { id: clipId, tag: editedTag });

    await library.goto(`${baseUrl}/`);
    await library.locator('#queryFilter').fill(editedTag);
    await library.locator('#filterForm').evaluate(form => form.requestSubmit());
    await library.locator('#clipList .clip-title').filter({ hasText: title }).waitFor();
    assert.equal(await library.locator('#clipList .clip-card').count(), 1);
    assert.deepEqual(
      await library.locator('#clipList .clip-card .tag').allTextContents(),
      [editedTag],
    );

    const originalResponse = await source.request.post(`${baseUrl}/api/clips`, {
      data: {
        source_type: 'web',
        title: duplicateTitle,
        url: duplicateSourceUrl,
        content: duplicateContent,
      },
    });
    assert.equal(originalResponse.status(), 201);
    const originalClip = await originalResponse.json();
    await popup.locator('#pageContent').fill(similarContent);
    await popup.locator('#saveClip').click();

    const warning = popup.locator('section[aria-live="polite"]')
      .filter({ hasText: '发现可能相似的剪藏' });
    await warning.waitFor({ state: 'visible' });
    await warning.getByText(duplicateTitle, { exact: true }).waitFor();
    await warning.getByText(`来源：网页 · ${duplicateSourceUrl}`, { exact: true }).waitFor();
    await warning.getByText(duplicateContent, { exact: false }).waitFor();
    assert.equal(await popup.locator('#savedResult').isVisible(), false);
    const originalLink = warning.getByRole('link', { name: '在收藏库中查看' });
    const originalUrl = new URL(await originalLink.getAttribute('href'));
    assert.equal(originalUrl.searchParams.get('clip'), String(originalClip.id));

    const countBeforeConfirm = await source.request
      .get(`${baseUrl}/api/clips?q=${encodeURIComponent('相似内容待保存')}`)
      .then(response => response.json());
    assert.equal(countBeforeConfirm.length, 0);
    const originalBeforeConfirm = await source.request
      .get(`${baseUrl}/api/clips/${originalClip.id}`)
      .then(response => response.json());
    assert.equal(originalBeforeConfirm.title, duplicateTitle);
    assert.equal(originalBeforeConfirm.content, duplicateContent);
    assert.equal(originalBeforeConfirm.url, duplicateSourceUrl);

    const originalDetailPromise = context.waitForEvent('page');
    await originalLink.click();
    const originalDetail = await originalDetailPromise;
    await originalDetail.waitForURL(originalUrl.href);
    await originalDetail.locator('#detailDialog[open]').waitFor();
    assert.equal(await originalDetail.locator('#detailTitle').textContent(), duplicateTitle);
    assert.ok((await originalDetail.locator('#detailBody').textContent()).includes(duplicateContent));
    await originalDetail.close();

    await warning.getByRole('button', { name: '仍要保存新剪藏' }).click();
    await popup.locator('#savedResult').waitFor({ state: 'visible' });
    await popup.waitForFunction(() =>
      document.querySelector('#status').textContent.includes('已保存到收件箱'),
    );
    const confirmedUrl = new URL(await popup.locator('#openClip').getAttribute('href'));
    const confirmedId = Number(confirmedUrl.searchParams.get('clip'));
    assert.ok(Number.isInteger(confirmedId) && confirmedId !== originalClip.id);
    const confirmedClip = await source.request
      .get(`${baseUrl}/api/clips/${confirmedId}`)
      .then(response => response.json());
    assert.equal(confirmedClip.title, title);
    assert.equal(confirmedClip.content, similarContent);
    const originalAfterConfirm = await source.request
      .get(`${baseUrl}/api/clips/${originalClip.id}`)
      .then(response => response.json());
    assert.equal(originalAfterConfirm.title, duplicateTitle);
    assert.equal(originalAfterConfirm.content, duplicateContent);
    assert.equal(originalAfterConfirm.url, duplicateSourceUrl);

    console.log('真实 Chromium 扩展保存与回看检查通过');
  } finally {
    await context.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    command = [
        node,
        "-e",
        browser_script,
        base_url,
        source_url,
        collection_name,
        str(test_extension_dir),
        str(profile_path),
    ]
    command = with_virtual_display(command, "加载本地扩展")

    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=EXTENSION_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("真实 Chromium 扩展冒烟检查失败")


def offline_snapshot_capture_browser_smoke(
    base_url: str, source_url: str, clip_title: str
) -> int:
    """通过首页保存表单抓取本地文章正文，并检查用户可见的结果。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("离线快照冒烟检查需要 Node.js 20 或更高版本")
    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, sourceUrl, clipTitle] = process.argv.slice(1);
const pageTitle = 'Clipnest 本地验证文章';
const firstParagraph = '这是一段用于验证离线正文快照的本地文章内容。';
const secondParagraph = '重启应用后仍应能读到这段保存的正文';

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(baseUrl);
    await page.locator('#clipUrl').fill(sourceUrl);
    await page.locator('#clipTitle').fill(clipTitle);
    await page.locator('#saveSnapshotOnCreate').check();
    await page.locator('#sendToInbox').uncheck();
    await page.locator('#clipForm button[type="submit"]').click();
    await page.locator('#successNotice').waitFor({ state: 'visible' });
    const result = await page.locator('#successNotice').textContent();
    assert.match(result, /正文快照/);
    assert.ok(result.includes(pageTitle), '保存结果应显示提取到的网页标题');

    const clips = await page.evaluate(async title => {
      const response = await fetch(`/api/clips?q=${encodeURIComponent(title)}`);
      return response.json();
    }, clipTitle);
    assert.equal(clips.length, 1, '首页表单应创建一条剪藏');
    const response = await page.request.get(`${baseUrl}/api/clips/${clips[0].id}/snapshot`);
    assert.equal(response.status(), 200);
    const snapshot = await response.json();
    assert.equal(snapshot.clip_id, clips[0].id);
    assert.equal(snapshot.title, pageTitle);
    assert.equal(snapshot.source_url, sourceUrl);
    assert.ok(snapshot.content.includes(firstParagraph));
    assert.ok(snapshot.content.includes(secondParagraph));
    assert.ok(!snapshot.content.includes('导航栏文字不应进入正文'));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", browser_script, base_url, source_url, clip_title],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("离线快照创建浏览器冒烟检查失败")
    saved = request(base_url, f"/api/clips?{urlencode({'q': clip_title})}")
    if len(saved) != 1:
        raise AssertionError("离线快照浏览器流程应只创建一条剪藏")
    return saved[0]["id"]


def offline_highlights_create_browser_smoke(
    base_url: str, clip_id: int
) -> list[dict[str, object]]:
    """在真实离线阅读页选中两段正文并保存带批注的摘录。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("离线摘录冒烟检查需要 Node.js 20 或更高版本")
    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, clipId] = process.argv.slice(1);
const selections = [
  {
    text: '这是一段用于验证离线正文快照的本地文章内容。',
    annotation: '保留文章正文的首段重点。'
  },
  {
    text: '详情页要继续展示标题和原始网页链接。',
    annotation: '记录后续回顾时要检查的内容。'
  }
];

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(`${baseUrl}/clips/${clipId}/read`);
    await page.locator('#articleText').waitFor();
    await page.waitForFunction(() => {
      return document.querySelector('#status')?.textContent.includes('选中正文中的文字');
    });

    for (const [index, item] of selections.entries()) {
      const selected = await page.evaluate(text => {
        const article = document.querySelector('#articleText');
        const walker = document.createTreeWalker(article, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
          const start = node.nodeValue.indexOf(text);
          if (start < 0) continue;
          const range = document.createRange();
          range.setStart(node, start);
          range.setEnd(node, start + text.length);
          const selection = window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
          return selection.toString();
        }
        return null;
      }, item.text);
      assert.equal(selected, item.text, '浏览器应能选中离线正文中的指定文字');
      await page.locator('#selectionToolbar').waitFor({ state: 'visible' });
      await page.locator('#startHighlight').click();
      await page.locator('#composer').waitFor({ state: 'visible' });
      assert.equal(await page.locator('#selectedText').textContent(), item.text);
      await page.locator('#annotation').fill(item.annotation);
      const responsePromise = page.waitForResponse(response => {
        return response.url().endsWith(`/api/clips/${clipId}/highlights`)
          && response.request().method() === 'POST';
      });
      await page.locator('#saveHighlight').click();
      const response = await responsePromise;
      assert.equal(response.status(), 201, '离线阅读页应成功保存高亮');
      const saved = await response.json();
      assert.equal(saved.text, item.text);
      assert.equal(saved.annotation, item.annotation);
      await page.locator('#highlightList .highlight-item').nth(index).waitFor();
    }

    const highlights = await page.request.get(`${baseUrl}/api/clips/${clipId}/highlights`);
    assert.equal(highlights.status(), 200);
    const saved = await highlights.json();
    assert.equal(saved.length, 2);
    assert.deepEqual(saved.map(item => item.text), selections.map(item => item.text));
    assert.deepEqual(saved.map(item => item.annotation), selections.map(item => item.annotation));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", browser_script, base_url, str(clip_id)],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("离线正文高亮创建浏览器冒烟检查失败")
    highlights = request(base_url, f"/api/clips/{clip_id}/highlights")
    if len(highlights) != 2:
        raise AssertionError("离线阅读流程应保存两条摘录")
    return highlights


def quick_capture_snapshot_browser_smoke(
    base_url: str, source_url: str, clip_title: str
) -> int:
    """在快速剪藏页勾选快照选项，并检查抓取结果与保存数据。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("离线快照冒烟检查需要 Node.js 20 或更高版本")
    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, sourceUrl, clipTitle] = process.argv.slice(1);
const pageTitle = 'Clipnest 本地验证文章';
const expectedContent = '重启应用后仍应能读到这段保存的正文';

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(`${baseUrl}/quick-capture`);
    await page.locator('#entry').fill(sourceUrl);
    await page.waitForFunction(() => {
      return document.querySelector('#previewTitle')?.textContent
        === 'Clipnest 本地验证文章';
    });
    await page.locator('#title').fill(clipTitle);
    await page.locator('#saveSnapshot').check();
    const saveResponsePromise = page.waitForResponse(response => {
      return response.url() === `${baseUrl}/api/quick-capture`
        && response.request().method() === 'POST';
    });
    await page.locator('#saveButton').click();
    const saveResponse = await saveResponsePromise;
    assert.equal(saveResponse.status(), 201, '快速剪藏接口应成功保存网页');
    const saved = await saveResponse.json();
    assert.ok(saved.snapshot, '快速剪藏接口应返回保存的正文快照');
    await page.waitForFunction(() => {
      return document.querySelector('#status')?.textContent.includes('正文快照');
    });
    const result = await page.locator('#status').textContent();
    assert.match(result, /正文快照/);
    assert.ok(result.includes(pageTitle), '快速剪藏结果应显示提取到的网页标题');

    const response = await page.request.get(`${baseUrl}/api/clips/${saved.clip.id}/snapshot`);
    assert.equal(response.status(), 200);
    const snapshot = await response.json();
    assert.equal(snapshot.clip_id, saved.clip.id);
    assert.equal(snapshot.title, pageTitle);
    assert.equal(snapshot.source_url, sourceUrl);
    assert.ok(snapshot.content.includes(expectedContent));
    assert.ok(!snapshot.content.includes('导航栏文字不应进入正文'));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", browser_script, base_url, source_url, clip_title],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("快速剪藏正文快照浏览器冒烟检查失败")
    saved = request(base_url, f"/api/clips?{urlencode({'q': clip_title})}")
    if len(saved) != 1:
        raise AssertionError("快速剪藏快照流程应只创建一条剪藏")
    return saved[0]["id"]


def offline_snapshot_reader_browser_smoke(
    base_url: str,
    clip_id: int,
    collection_id: int,
    clip_title: str,
    page_title: str,
    source_url: str,
    content: str,
    highlights: list[dict[str, object]],
) -> None:
    """重启后重开离线阅读页，检查正文、高亮、批注和摘录跳转。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("离线快照冒烟检查需要 Node.js 20 或更高版本")
    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, clipId, collectionId, clipTitle, pageTitle, sourceUrl, expectedContent, highlightsJson] = process.argv.slice(1);
const highlights = JSON.parse(highlightsJson);
const selections = [
  {
    text: '这是一段用于验证离线正文快照的本地文章内容。',
    annotation: '保留文章正文的首段重点。'
  },
  {
    text: '详情页要继续展示标题和原始网页链接。',
    annotation: '记录后续回顾时要检查的内容。'
  }
];

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(baseUrl);
    await page.goto(`${baseUrl}/clips/${clipId}/read`);
    await page.waitForFunction(expectedTitle => {
      return document.querySelector('#title')?.textContent === expectedTitle;
    }, pageTitle);
    assert.equal(await page.locator('#status').textContent(), '选中正文中的文字即可添加摘录和批注。');
    const sourceLink = page.locator('#meta a');
    assert.equal(await sourceLink.getAttribute('href'), sourceUrl);
    assert.equal(await sourceLink.textContent(), sourceUrl);
    const savedContent = await page.locator('#articleText').textContent();
    assert.ok(savedContent.includes(expectedContent));
    assert.ok(!savedContent.includes('导航栏文字不应进入正文'));

    const items = page.locator('#highlightList .highlight-item');
    await page.waitForFunction(() => {
      return document.querySelectorAll('#highlightList .highlight-item').length === 2;
    });
    assert.equal(await page.locator('#highlightCount').textContent(), '（2）');
    for (const [index, item] of selections.entries()) {
      assert.equal(await items.nth(index).locator('.excerpt-link').textContent(), `“${item.text}”`);
      assert.equal(await items.nth(index).locator('.annotation').textContent(), item.annotation);
      const mark = page.locator('#articleText mark').filter({ hasText: item.text });
      assert.equal(await mark.count(), 1, '重启后正文应恢复对应的高亮标记');
      assert.equal(await mark.textContent(), item.text);
    }

    await items.nth(1).locator('.excerpt-link').click();
    await page.locator('#articleText mark.flash').waitFor({ state: 'visible' });
    assert.ok((await page.locator('#articleText mark.flash').textContent()).includes(selections[1].text));

    await page.goto(baseUrl);
    await page.locator(`#collectionList button[data-action="select-collection"][data-id="${collectionId}"]`).click();
    await page.locator('#collectionHighlightsSection').waitFor({ state: 'visible' });
    await page.waitForFunction(() => document.querySelector('#collectionHighlightCount')?.textContent === '2 条');
    const collectionHighlights = page.locator('#collectionHighlights .highlight-card');
    assert.equal(await collectionHighlights.count(), highlights.length);
    for (const [index, highlight] of highlights.entries()) {
      const card = collectionHighlights.nth(index);
      assert.equal(await card.locator('.highlight-quote').textContent(), highlight.text);
      assert.equal(await card.locator('.highlight-note').textContent(), highlight.annotation);
      assert.equal(await card.locator('a.highlight-jump').getAttribute('href'),
        `/clips/${clipId}/read?highlight=${highlight.id}`);
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [
            node,
            "-e",
            browser_script,
            base_url,
            str(clip_id),
            str(collection_id),
            clip_title,
            page_title,
            source_url,
            content,
            json.dumps(highlights, ensure_ascii=False),
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("离线快照阅读浏览器冒烟检查失败")


def topics_browser_smoke(
    base_url: str,
    collection_name: str,
    first_title: str,
    second_title: str,
    image_title: str,
    first_url: str,
    second_url: str,
    download_path: Path,
) -> None:
    """在真实管理页创建主题、调整顺序，并打开分享页与独立 HTML。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("浏览器冒烟检查需要 Node.js 20 或更高版本")

    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    download_path.parent.mkdir(parents=True, exist_ok=True)
    browser_script = r"""
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, collectionName, firstTitle, secondTitle, imageTitle, firstUrl, secondUrl, downloadPath, imageHex] = process.argv.slice(1);
const title = '浏览器创建的主题阅读';
const description = '先读浏览器剪藏，再读 SQLite 指南。';

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ acceptDownloads: true });
    const manage = await context.newPage();
    await manage.goto(`${baseUrl}/topics`);
    await manage.locator('#pageTitle').fill(title);
    await manage.locator('#description').fill(description);
    await manage.locator('#collection').selectOption({ label: collectionName });
    await manage.locator('.clip-option').filter({ hasText: firstTitle }).locator('input').check();
    await manage.locator('.clip-option').filter({ hasText: secondTitle }).locator('input').check();
    await manage.locator('.clip-option').filter({ hasText: imageTitle }).locator('input').check();

    const orderedTitles = manage.locator('#orderedClips .ordered-title');
    assert.deepEqual(await orderedTitles.allTextContents(), [firstTitle, secondTitle, imageTitle]);
    await manage.getByRole('button', { name: `上移${secondTitle}` }).click();
    const expectedTitles = [secondTitle, firstTitle, imageTitle];
    assert.deepEqual(await orderedTitles.allTextContents(), expectedTitles, '管理页应按上移后的顺序展示剪藏');

    await manage.locator('#savePage').click();
    await manage.locator('#shareBox').waitFor({ state: 'visible' });
    const shareUrl = await manage.locator('#shareUrl').inputValue();
    assert.ok(shareUrl.startsWith(`${baseUrl}/read/`), '管理页应生成可打开的本地分享链接');

    const reader = await context.newPage();
    await reader.goto(shareUrl);
    await reader.waitForFunction(expected => document.querySelector('#title')?.textContent === expected, title);
    assert.equal(await reader.locator('#description').textContent(), description);
    assert.deepEqual(await reader.locator('#readingList article h2').allTextContents(), expectedTitles);
    for (const sourceUrl of [secondUrl, firstUrl]) {
      assert.ok(await reader.locator(`a[href="${sourceUrl}"]`).count(), `分享页应提供原文链接：${sourceUrl}`);
    }
    const [download] = await Promise.all([
      reader.waitForEvent('download'),
      reader.locator('#exportCollectionHtml').click()
    ]);
    assert.equal(download.suggestedFilename(), `${title}.html`);
    await download.saveAs(downloadPath);

    const standalone = await context.newPage();
    await standalone.goto(pathToFileURL(downloadPath).href);
    assert.equal(await standalone.locator('h1').textContent(), title);
    assert.equal(await standalone.locator('.description').textContent(), description);
    const exportedArticles = standalone.locator('.reading-list article');
    assert.deepEqual(await exportedArticles.locator('h2').allTextContents(), expectedTitles);
    assert.ok((await exportedArticles.nth(0).textContent()).includes('浏览器实际文章正文'));
    assert.ok((await exportedArticles.nth(1).textContent()).includes('SQLite 持久化指南'));
    const exportedImage = exportedArticles.nth(2).locator('img.clip-image');
    assert.equal(await exportedImage.count(), 1, '独立 HTML 应包含图片剪藏');
    const imageSource = await exportedImage.getAttribute('src');
    assert.ok(imageSource.startsWith('data:image/png;base64,'), '图片应内嵌到独立 HTML');
    assert.deepEqual(Buffer.from(imageSource.slice(imageSource.indexOf(',') + 1), 'base64'), Buffer.from(imageHex, 'hex'));
    assert.equal(await exportedImage.evaluate(image => image.complete && image.naturalWidth === 1), true);
    console.log('真实浏览器主题页创建、排序、分享阅读与独立 HTML 下载打开检查通过');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [
            node,
            "-e",
            browser_script,
            base_url,
            collection_name,
            first_title,
            second_title,
            image_title,
            first_url,
            second_url,
            str(download_path),
            BUNDLE_SMOKE_IMAGE.hex(),
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("主题页管理与分享浏览器冒烟检查失败")


def collection_browser_smoke(base_url: str) -> None:
    """在首页通过真实浏览器创建收藏集、整理剪藏并调整顺序。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("浏览器冒烟检查需要 Node.js 20 或更高版本")

    collection_name = "浏览器合集整理流程"
    fixture_titles = [
        "可见列表加入的合集条目",
        "隐藏详情加入后移出的条目",
        "可见顺序调整验证条目",
    ]
    fixture_clips = [
        request(
            base_url,
            "/api/clips",
            "POST",
            {
                "title": title,
                "content": f"用于验证{title}的文字剪藏。",
                "source_type": "text",
            },
        )
        for title in fixture_titles
    ]

    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, collectionName, fixturesJson] = process.argv.slice(1);
const fixtures = JSON.parse(fixturesJson);
const titles = fixtures.map(clip => clip.title);
const ids = fixtures.map(clip => clip.id);

async function waitForCollectionTitles(page, expectedTitles) {
  await page.waitForFunction(expected => {
    const titles = [...document.querySelectorAll('#clipList .clip-card .clip-title')]
      .map(element => element.textContent);
    return JSON.stringify(titles) === JSON.stringify(expected);
  }, expectedTitles);
}

async function assertApiTitles(page, collectionId, expectedTitles) {
  const response = await page.request.get(`${baseUrl}/api/clips?collection=${collectionId}`);
  assert.equal(response.status(), 200);
  const clips = await response.json();
  assert.deepEqual(clips.map(clip => clip.title), expectedTitles);
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(baseUrl);
    await page.locator('#collectionName').fill(collectionName);
    await page.locator('#collectionForm button[type="submit"]').click();

    const collectionButton = page.locator('#collectionList button[data-action="select-collection"]')
      .filter({ hasText: collectionName });
    await collectionButton.waitFor();
    const collectionId = Number(await collectionButton.getAttribute('data-id'));
    await page.locator('#collectionList button[data-action="select-all"]').click();

    const firstCard = page.locator('#clipList .clip-card').filter({ hasText: titles[0] });
    await firstCard.locator(`select[data-clip="${ids[0]}"]`).selectOption(String(collectionId));
    await firstCard.locator('button[data-action="add-clip"]').click();
    await page.waitForFunction(async ({ collectionId, clipId }) => {
      const response = await fetch(`/api/clips?collection=${collectionId}`);
      const clips = await response.json();
      return clips.some(clip => clip.id === clipId);
    }, { collectionId, clipId: ids[0] });

    const secondCard = page.locator('#clipList .clip-card').filter({ hasText: titles[1] });
    await secondCard.locator('button[data-action="open-clip"]').click();
    await page.waitForFunction(
      expected => document.querySelector('#detailTitle')?.textContent === expected,
      titles[1],
    );
    await page.locator('#detailCollectionSelect').selectOption(String(collectionId));
    await page.locator('#addDetailClipToCollection').click();
    const removeDetailButton = page.locator(
      '#detailCollectionMemberships button[data-action="remove-detail-clip"]',
    );
    await removeDetailButton.waitFor();
    assert.equal(await removeDetailButton.getAttribute('data-id'), String(ids[1]));
    await removeDetailButton.click();
    await page.locator('#detailCollectionMemberships').getByText('尚未加入收藏集').waitFor();
    const clipsAfterRemoval = await page.request
      .get(`${baseUrl}/api/clips?collection=${collectionId}`)
      .then(response => response.json());
    assert.deepEqual(clipsAfterRemoval.map(clip => clip.id), [ids[0]]);

    const addedThird = await page.request.put(
      `${baseUrl}/api/collections/${collectionId}/clips/${ids[2]}`,
    );
    assert.equal(addedThird.status(), 200);
    await page.locator('#closeDialog').click();
    await collectionButton.click();
    await waitForCollectionTitles(page, [titles[0], titles[2]]);
    await assertApiTitles(page, collectionId, [titles[0], titles[2]]);

    const thirdCard = page.locator('#clipList .clip-card').filter({ hasText: titles[2] });
    await thirdCard.locator('button[data-action="move-clip-up"]').click();
    await waitForCollectionTitles(page, [titles[2], titles[0]]);
    await assertApiTitles(page, collectionId, [titles[2], titles[0]]);

    const movedThirdCard = page.locator('#clipList .clip-card').filter({ hasText: titles[2] });
    await movedThirdCard.locator('button[data-action="move-clip-down"]').click();
    await waitForCollectionTitles(page, [titles[0], titles[2]]);
    await assertApiTitles(page, collectionId, [titles[0], titles[2]]);

    const restoreHiddenClip = await page.request.put(
      `${baseUrl}/api/collections/${collectionId}/clips/${ids[1]}`,
    );
    assert.equal(restoreHiddenClip.status(), 200);
    const resetOrder = await page.request.put(
      `${baseUrl}/api/collections/${collectionId}/clips/order`,
      { data: { clip_ids: ids } },
    );
    assert.equal(resetOrder.status(), 200);
    await page.locator('#queryFilter').fill('可见');
    await page.locator('#filterForm button[type="submit"]').click();
    await waitForCollectionTitles(page, [titles[0], titles[2]]);

    const filteredThirdCard = page.locator('#clipList .clip-card').filter({ hasText: titles[2] });
    await filteredThirdCard.locator('button[data-action="move-clip-up"]').click();
    await waitForCollectionTitles(page, [titles[2], titles[0]]);
    await assertApiTitles(page, collectionId, [titles[2], titles[1], titles[0]]);
    console.log('收藏集创建、加入、移出与顺序调整浏览器检查通过');
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    result = subprocess.run(
        [
            node,
            "-e",
            browser_script,
            base_url,
            collection_name,
            json.dumps(fixture_clips, ensure_ascii=False),
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("收藏集整理浏览器冒烟检查失败")


def add_topic_image_fixture(base_url: str, collection_id: int) -> tuple[int, str]:
    """通过真实图片接口创建并收藏一条独立 HTML 验证用剪藏。"""
    upload = Request(
        f"{base_url}/api/clips/images",
        data=BUNDLE_SMOKE_IMAGE,
        method="POST",
        headers={
            "Content-Type": "image/png",
            "X-Filename": quote("主题图片.png"),
            "X-Title": quote("主题图片示例"),
        },
    )
    with urlopen(upload, timeout=15) as response:
        clip = json.loads(response.read())
    clip_title = "主题图片示例"
    request(
        base_url,
        f"/api/clips/{clip['id']}",
        "PATCH",
        {"title": clip_title, "notes": "验证独立 HTML 内嵌图片。"},
    )
    request(
        base_url,
        f"/api/collections/{collection_id}/clips/{clip['id']}",
        "PUT",
    )
    return clip["id"], clip_title


def reader_browser_smoke(
    base_url: str,
    share_url: str,
    title: str,
    description: str,
    ordered_titles: list[str],
    source_urls: list[str],
    expected_highlight: dict[str, object] | None = None,
) -> None:
    """Open the shared reading page in Chromium and verify its visible order."""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("浏览器冒烟检查需要 Node.js 20 或更高版本")

    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [url, title, description, titlesJson, urlsJson, highlightJson] = process.argv.slice(1);
const expectedTitles = JSON.parse(titlesJson);
const expectedUrls = JSON.parse(urlsJson);
const expectedHighlight = highlightJson ? JSON.parse(highlightJson) : null;

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(url);
    await page.waitForFunction((expected) => document.querySelector('#title')?.textContent === expected, title);
    const text = await page.locator('body').innerText();
    assert.ok(text.includes(title), '分享页应显示主题标题');
    assert.ok(text.includes(description), '分享页应显示主题说明');
    let previous = -1;
    for (const expected of expectedTitles) {
      const position = text.indexOf(expected);
      assert.ok(position > previous, `分享页文章顺序应包含：${expected}`);
      previous = position;
    }
    for (const sourceUrl of expectedUrls) {
      assert.ok(await page.locator(`a[href="${sourceUrl}"]`).count(), `应提供原文链接：${sourceUrl}`);
    }
    if (expectedHighlight) {
      const excerpt = page.locator('#readingList article')
        .filter({ hasText: expectedHighlight.clipTitle })
        .locator('.highlight-link');
      assert.equal(await excerpt.count(), 1, '主题页应汇总该剪藏的摘录');
      assert.equal(await excerpt.textContent(), `“${expectedHighlight.text}”`);
      const expectedPath = `/clips/${expectedHighlight.clipId}/read?highlight=${expectedHighlight.id}`;
      assert.equal(await excerpt.getAttribute('href'), expectedPath, '主题摘录链接应指向对应正文位置');
      await Promise.all([
        page.waitForURL(url => url.pathname === `/clips/${expectedHighlight.clipId}/read`
          && url.searchParams.get('highlight') === String(expectedHighlight.id)),
        excerpt.click()
      ]);
      await page.locator('#articleText mark.flash').waitFor({ state: 'visible' });
      assert.ok((await page.locator('#articleText mark.flash').textContent()).includes(expectedHighlight.text));
    }
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [
            node,
            "-e",
            browser_script,
            f"{base_url}{share_url}",
            title,
            description,
            json.dumps(ordered_titles, ensure_ascii=False),
            json.dumps(source_urls, ensure_ascii=False),
            json.dumps(expected_highlight, ensure_ascii=False) if expected_highlight else "",
        ],
        cwd=ROOT,
        env=environment,
        text=True,
        check=False,
        timeout=BROWSER_SMOKE_TIMEOUT,
    )
    if result.returncode != 0:
        raise RuntimeError("分享阅读页浏览器冒烟检查失败")


def epub_browser_smoke(
    base_url: str,
    collection_name: str,
    download_path: Path,
    clip: dict[str, Any],
    snapshot_text: str,
    empty_clip_id: int,
) -> None:
    """从真实收藏集页面下载 EPUB，并检查目录、章节与原文链接。"""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("EPUB 浏览器冒烟检查需要 Node.js 20 或更高版本")

    environment = os.environ.copy()
    environment["CLIPNEST_PLAYWRIGHT_MODULE"] = environment.get(
        "CLIPNEST_PLAYWRIGHT_MODULE", "playwright"
    )
    browser_script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, collectionName, downloadPath, clipId, emptyClipId, emptyCollectionId] = process.argv.slice(1);

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ acceptDownloads: true });
    async function downloadEpub(selector, target) {
      const downloadPromise = page.waitForEvent('download');
      await page.locator(selector).click();
      const download = await downloadPromise;
      assert.match(download.suggestedFilename(), /\.epub$/i);
      await download.saveAs(target);
    }
    await page.goto(baseUrl);
    const collection = page.locator('#collectionList button[data-action="select-collection"]')
      .filter({ hasText: collectionName });
    await collection.click();
    await page.waitForFunction(
      name => document.querySelector('#pageTitle')?.textContent === name,
      collectionName
    );
    await downloadEpub('#exportCollectionEpub', downloadPath);

    await page.goto(`${baseUrl}/?clip=${clipId}`);
    await page.locator('#detailDialog[open]').waitFor();
    await downloadEpub('#exportClipEpub', `${downloadPath}.clip.epub`);
    await page.goto(`${baseUrl}/?clip=${emptyClipId}`);
    await page.locator('#epubContentHint').waitFor({ state: 'visible' });
    assert.match(await page.locator('#epubContentHint').textContent(), /没有已保存的正文/);
    await downloadEpub('#exportClipEpub', `${downloadPath}.empty.epub`);

    await page.goto(baseUrl);
    await page.locator(`#collectionList button[data-action="select-collection"][data-id="${emptyCollectionId}"]`).click();
    await page.locator('#exportCollectionEpub').click();
    assert.match(await page.locator('#notice').textContent(), /没有可导出的剪藏/);
    const response = await page.request.get(`${baseUrl}/api/collections/${emptyCollectionId}/epub`);
    assert.equal(response.status(), 422);
    assert.match((await response.json()).detail, /没有可导出的剪藏/);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    empty_collection = request(
        base_url, "/api/collections", "POST", {"name": "空收藏集导出验证"}
    )
    try:
        result = subprocess.run(
            [
                node, "-e", browser_script, base_url, collection_name,
                str(download_path), str(clip["id"]), str(empty_clip_id),
                str(empty_collection["id"]),
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            check=False,
            timeout=BROWSER_SMOKE_TIMEOUT,
        )
    finally:
        request(base_url, f"/api/collections/{empty_collection['id']}", "DELETE")
    if result.returncode != 0:
        raise RuntimeError("真实收藏集 EPUB 下载浏览器冒烟检查失败")

    for suffix in ("", ".clip.epub", ".empty.epub"):
        with zipfile.ZipFile(f"{download_path}{suffix}") as epub:
            entries = epub.infolist()
            assert entries and entries[0].filename == "mimetype"
            assert entries[0].compress_type == zipfile.ZIP_STORED
            assert epub.read("mimetype") == b"application/epub+zip"
            assert epub.testzip() is None
            navigation = ElementTree.fromstring(epub.read("OEBPS/nav.xhtml"))
            namespace = "{http://www.w3.org/1999/xhtml}"
            toc_links = navigation.findall(f".//{namespace}nav//{namespace}a")
            chapter_paths = [f"OEBPS/{link.attrib['href']}" for link in toc_links]
            assert chapter_paths and all(path in epub.namelist() for path in chapter_paths)
            chapter_documents = [
                ElementTree.fromstring(epub.read(path)) for path in chapter_paths
            ]
            chapter_text = ["".join(document.itertext()) for document in chapter_documents]
            if suffix == ".empty.epub":
                assert any("暂无正文内容" in text for text in chapter_text)
                continue
            assert any(
                all(clip[field] in text for field in ("title", "notes", "content"))
                for text in chapter_text
            )
            source_links = {
                link.attrib.get("href")
                for document in chapter_documents
                for link in document.findall(f".//{namespace}a")
            }
            assert clip["url"] in source_links
            if not suffix:
                assert any(snapshot_text in text for text in chapter_text)
    print("真实收藏集与剪藏 EPUB 下载、目录、快照正文、来源链接和空内容提示检查通过")


def create_bundle_export_fixtures(base_url: str, source_url: str) -> tuple[list[int], int]:
    """通过真实接口保存文字、链接、原图与关联模板。"""
    text_clip = request(
        base_url,
        "/api/clips",
        "POST",
        {
            "title": "批量验证文字",
            "content": "确认全部重要资料已选中，再导出供离线阅读。",
            "url": source_url,
            "source_type": "text",
            "tags": ["导出实跑", "中文"],
        },
    )
    link_clip = request(
        base_url,
        "/api/clips",
        "POST",
        {
            "title": "批量验证链接",
            "url": "https://example.org/export-guide",
            "source_type": "link",
            "tags": ["导出实跑"],
        },
    )
    upload = Request(
        f"{base_url}/api/clips/images",
        data=BUNDLE_SMOKE_IMAGE,
        method="POST",
        headers={
            "Content-Type": "image/png",
            "X-Filename": quote("重要资料?.png"),
            "X-Title": quote("批量验证图片"),
        },
    )
    with urlopen(upload, timeout=15) as response:
        image_clip = json.loads(response.read())
    request(
        base_url,
        f"/api/clips/{image_clip['id']}",
        "PATCH",
        {"title": "批量验证图片", "tags": ["导出实跑"], "notes": "保留完整原图。"},
    )
    template = request(
        base_url,
        "/api/templates",
        "POST",
        {"name": "批量验证模板", "body": "{{主题}}的资料已整理。", "source_clip_id": text_clip["id"]},
    )
    return [text_clip["id"], link_clip["id"], image_clip["id"]], template["id"]


def bundle_export_browser_smoke(
    base_url: str, directory: Path, expected_titles: set[str]
) -> None:
    """在页面中筛选、累计选择并通过浏览器下载三种格式。"""
    directory.mkdir()
    browser_script = r"""
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { chromium } = require(process.env.CLIPNEST_PLAYWRIGHT_MODULE);
const [baseUrl, downloadDirectory, ...expectedTitles] = process.argv.slice(1);

(async () => {
  const browser = await chromium.launch({
    headless: process.env.CLIPNEST_HEADED_SMOKE !== '1',
    args: ['--no-sandbox', '--disable-dev-shm-usage']
  });
  try {
    const context = await browser.newContext({ acceptDownloads: true });
    const page = await context.newPage();
    await page.goto(baseUrl);
    const snapshotOriginalRecords = async () => {
      const listResponse = await page.request.get(`${baseUrl}/api/clips`);
      assert.equal(listResponse.ok(), true, '应能读取原始收藏列表');
      const clips = (await listResponse.json())
        .filter(clip => expectedTitles.includes(clip.title))
        .sort((left, right) => left.id - right.id);
      assert.deepEqual(
        clips.map(clip => clip.title).sort(),
        [...expectedTitles].sort(),
        '应快照全部待导出的原始收藏'
      );
      return Promise.all(clips.map(async clip => {
        const response = await page.request.get(`${baseUrl}/api/clips/${clip.id}`);
        assert.equal(response.ok(), true, `应能读取收藏 ${clip.id}`);
        return response.json();
      }));
    };
    const originalRecords = await snapshotOriginalRecords();
    const markdownText = value => String(value)
      .replace(/\r/g, ' ')
      .replace(/\n/g, ' ')
      .replace(/([\\`*_{}\[\]()#+\-.!|<>])/g, '\\$1');

    const filter = page.locator('#filterForm');
    await page.locator('#tagFilter').fill('中文');
    await filter.locator('button[type="submit"]').click();
    await page.waitForFunction(() => document.querySelector('#resultCount')?.textContent === '找到 1 条剪藏');
    assert.deepEqual(
      (await page.locator('#clipList button[data-action="open-clip"]').allTextContents()).map(title => title.trim()),
      ['批量验证文字'],
      '标签筛选应只显示带中文标签的真实剪藏'
    );
    await page.locator('#clipList input[data-clip-id]').check();
    assert.match(await page.locator('#bulkExportStatus').textContent(), /已选 1 条/);

    await page.locator('#tagFilter').fill('');
    await page.locator('#queryFilter').fill('批量验证图片');
    await filter.locator('button[type="submit"]').click();
    await page.waitForFunction(() => document.querySelector('#resultCount')?.textContent === '找到 1 条剪藏');
    assert.equal(await page.locator('#clipList input[data-clip-id]:checked').count(), 0);
    assert.match(await page.locator('#bulkExportStatus').textContent(), /已选 1 条/);
    await page.locator('#clipList input[data-clip-id]').check();
    assert.match(await page.locator('#bulkExportStatus').textContent(), /已选 2 条/);

    await page.locator('#queryFilter').fill('批量验证');
    await filter.locator('button[type="submit"]').click();
    await page.waitForFunction(() => document.querySelector('#resultCount')?.textContent === '找到 3 条剪藏');
    const visibleTitles = (await page.locator('#clipList button.clip-title[data-action="open-clip"]').allTextContents())
      .map(title => title.trim()).sort();
    assert.deepEqual(visibleTitles, [...expectedTitles].sort(), '搜索应显示三条真实剪藏');
    assert.equal(
      await page.locator('#clipList input[data-clip-id]:checked').count(),
      2,
      '更换筛选后应保留从不可见标签筛选中选择的剪藏'
    );
    await page.locator('#selectAllVisible').check();
    assert.match(await page.locator('#bulkExportStatus').textContent(), /已选 3 条/);
    await page.locator('#selectedClipOrder button[aria-label="将“批量验证图片”上移"]').click();
    await page.locator('#selectedClipOrder button[aria-label="将“批量验证链接”上移"]').click();
    const expectedExportOrder = ['批量验证图片', '批量验证链接', '批量验证文字'];
    assert.deepEqual(
      (await page.locator('#selectedClipOrder .selected-clip-title').allTextContents())
        .map(title => title.trim()),
      expectedExportOrder,
      '应按用户调整后的已选顺序导出'
    );

    for (const [index, format] of ['markdown', 'json', 'zip'].entries()) {
      if (index > 0) {
        // 成功下载会清空已选项并关闭预览；重新选择后才能预览下一种格式。
        await page.locator('#selectAllVisible').check();
        assert.match(await page.locator('#bulkExportStatus').textContent(), /已选 3 条/);
      }
      await page.locator('#previewBundleExport').click();
      await page.locator('#bundleExportDialog[open]').waitFor();
      await page.locator('#bundleExportFormat').selectOption(format);
      const orderingMessage = format === 'markdown'
        ? 'Markdown 将按已选清单顺序导出。'
        : '将按已选清单顺序导出。';
      const expectedCountMessage = `共选择 3 条剪藏。${orderingMessage}`;
      await page.waitForFunction(
        expected => document.querySelector('#bundleExportCount')?.textContent === expected,
        expectedCountMessage
      );
      assert.equal(await page.locator('#bundleExportCount').textContent(), expectedCountMessage);
      const previewTitles = (await page.locator('#bundleExportItems .export-preview-title').allTextContents())
        .map(title => title.trim());
      assert.deepEqual(previewTitles, expectedExportOrder, '预览应按已选清单顺序列出全部收藏');
      const expectedFilename = (await page.locator('#bundleExportFilename').textContent()).trim();
      const [download] = await Promise.all([
        page.waitForEvent('download'),
        page.locator('#downloadBundleExport').click()
      ]);
      assert.equal(download.suggestedFilename(), expectedFilename);
      const destination = path.join(downloadDirectory, expectedFilename);
      await download.saveAs(destination);
      if (format === 'markdown') {
        const markdown = fs.readFileSync(destination, 'utf8');
        const headings = [...markdown.matchAll(/^## (\d+)\. (.+)$/gm)];
        assert.deepEqual(
          headings.map(([, , title]) => title),
          previewTitles,
          '浏览器下载的 Markdown 顺序应与预览一致'
        );
        for (const [index, title] of previewTitles.entries()) {
          const start = headings[index].index;
          const end = headings[index + 1]?.index ?? markdown.length;
          const section = markdown.slice(start, end);
          const record = originalRecords.find(item => item.title === title);
          assert.ok(record, `应找到 ${title} 的原始收藏记录`);
          const kind = ({ image: '图片', text: '文字', web: '网页', link: '链接' })[record.source_type] || '收藏';
          const source = record.url || record.source_domain || '未记录来源';
          const sourceText = record.url
            ? `[${markdownText(record.url)}](<${record.url}>)`
            : markdownText(source);
          assert.ok(section.includes(`- 类型：${kind}`), `${title} 应保留原类型`);
          assert.ok(section.includes(`- 标签：${record.tags.map(markdownText).join('、') || '无'}`), `${title} 应保留原标签`);
          assert.ok(section.includes(`- 创建时间：${markdownText(record.created_at)}`), `${title} 应保留原创建时间`);
          assert.ok(section.includes(`- 来源：${sourceText}`), `${title} 应包含原文出处`);
          if (record.content) assert.ok(section.includes(record.content), `${title} 应保留已保存正文`);
          if (record.notes) assert.ok(section.includes(record.notes), `${title} 应保留备注`);
        }
      } else if (format === 'json') {
        const downloadedRecords = JSON.parse(fs.readFileSync(destination, 'utf8'))['收藏内容'];
        assert.deepEqual(
          downloadedRecords.map(record => record['标题']),
          previewTitles,
          'JSON 下载顺序应与预览一致'
        );
      }
      await page.locator('#bundleExportDialog[open]').waitFor({ state: 'hidden' });
    }
    assert.deepEqual(
      await snapshotOriginalRecords(),
      originalRecords,
      '下载批量导出文件不应改变原始收藏记录'
    );

    await page.goto(`${baseUrl}/?templates=1`);
    const templateSearch = page.locator('#templateSearchForm');
    await page.locator('#templateQuery').fill('批量验证模板');
    await templateSearch.locator('button[type="submit"]').click();
    await page.waitForFunction(() =>
      document.querySelector('#templateList h3')?.textContent === '批量验证模板'
    );
    assert.equal(await page.locator('#previewTemplateBundleExport').isDisabled(), true);
    await page.locator('#selectAllTemplates').check();
    assert.match(await page.locator('#templateExportStatus').textContent(), /已选 1 个模板/);
    await page.locator('#clearTemplateExportSelection').click();
    assert.equal(await page.locator('#templateList input[data-template-id]:checked').count(), 0);
    await page.locator('#templateList input[data-template-id]').check();
    await page.locator('#templateQuery').fill('没有匹配的批量导出模板');
    await templateSearch.locator('button[type="submit"]').click();
    await page.locator('#templateList .empty').waitFor();
    assert.equal(await page.locator('#selectAllTemplates').isDisabled(), true);
    assert.match(await page.locator('#templateExportStatus').textContent(), /已选 1 个模板/);
    await page.locator('#previewTemplateBundleExport').click();
    await page.locator('#bundleExportDialog[open]').waitFor();
    assert.match(await page.locator('#bundleExportCount').textContent(), /共选择 1 个模板/);
    assert.deepEqual(await page.locator('#bundleExportItems .export-preview-title').allTextContents(), ['批量验证模板']);
    await page.locator('#bundleExportFormat').selectOption('json');
    const [templateDownload] = await Promise.all([
      page.waitForEvent('download'),
      page.locator('#downloadBundleExport').click()
    ]);
    const templateDestination = path.join(downloadDirectory, '模板导出.json');
    await templateDownload.saveAs(templateDestination);
    const templateRecords = JSON.parse(fs.readFileSync(templateDestination, 'utf8'))['收藏内容'];
    assert.equal(templateRecords.length, 1);
    assert.equal(templateRecords[0]['标题'], '批量验证模板');
    assert.equal(templateRecords[0]['类型'], '模板');
    assert.equal(templateRecords[0]['正文'], '{{主题}}的资料已整理。');
    await page.locator('#bundleExportDialog[open]').waitFor({ state: 'hidden' });
    assert.match(await page.locator('#templateExportStatus').textContent(), /已选 0 个模板/);
    assert.equal(await page.locator('#previewTemplateBundleExport').isDisabled(), true);
    await context.close();
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    run_browser_script(base_url, browser_script, str(directory), *sorted(expected_titles))

    markdown_files = list(directory.glob("*.md"))
    json_files = list(directory.glob("收藏导出.json"))
    zip_files = list(directory.glob("*.zip"))
    assert len(markdown_files) == len(json_files) == len(zip_files) == 1
    markdown = markdown_files[0].read_text(encoding="utf-8")
    assert all(title in markdown for title in expected_titles)
    records = json.loads(json_files[0].read_text(encoding="utf-8"))["收藏内容"]
    assert {record["标题"] for record in records} == expected_titles
    with zipfile.ZipFile(zip_files[0]) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        assert "索引.md" in names and "索引.json" in names
        image_names = names - {"索引.md", "索引.json"}
        assert len(image_names) == 1
        image_name = next(iter(image_names))
        assert image_name.endswith("-重要资料_.png")
        assert archive.read(image_name) == BUNDLE_SMOKE_IMAGE
        index = archive.read("索引.md").decode("utf-8")
        assert all(title in index for title in expected_titles)
        assert index == markdown
        assert json.loads(archive.read("索引.json"))["收藏内容"] == records
        assert next(
            record["原图文件"] for record in records if record["类型"] == "图片"
        ) == image_name
    print(
        f"{directory.name} 浏览器标签“中文”命中 1 条，搜索“批量验证图片”命中 1 条，"
        "跨筛选累积选择后全选共 3 条"
    )
    for destination in (markdown_files[0], json_files[0], zip_files[0]):
        print(f"{directory.name} 下载 {destination.name}，{destination.stat().st_size} 字节，3 条收藏")
    print(
        f"{directory.name} ZIP 成员 {json.dumps(sorted(names), ensure_ascii=False)}，"
        "两份索引与独立下载一致，原图字节一致"
    )
    print(f"{directory.name} 模板全选、清空、跨搜索选择、预览及 JSON 内容检查通过")


def bundle_export_smoke(
    base_url: str, directory: Path, clip_ids: list[int], template_id: int
) -> set[str]:
    """筛选真实收藏并下载文件，解压后核对中文索引与原图字节。"""
    query = urlencode({"tag": "导出实跑", "q": "批量验证"})
    selected = request(base_url, f"/api/clips?{query}")
    assert {clip["id"] for clip in selected} == set(clip_ids)
    assert len(request(base_url, f"/api/clips?{urlencode({'tag': '中文', 'q': '批量验证'})}")) == 1
    expected_titles = {clip["title"] for clip in selected}
    print(
        f"{directory.name} 标签“导出实跑”与搜索“批量验证”命中 {len(selected)} 条，"
        f"收藏 ID {sorted(clip_ids)}，标题 {json.dumps(sorted(expected_titles), ensure_ascii=False)}"
    )
    payload = {"clip_ids": [clip["id"] for clip in selected], "template_ids": [template_id]}
    directory.mkdir()
    for export_format in ("markdown", "json", "zip"):
        payload["format"] = export_format
        preview = request(base_url, "/api/bundle-export/preview", "POST", payload)
        assert preview["count"] == 4
        assert {item["kind"] for item in preview["items"]} == {"文字", "图片", "链接", "模板"}
        download = Request(
            f"{base_url}/api/bundle-export/download",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urlopen(download, timeout=15) as response:
            filename = unquote(response.headers["Content-Disposition"].partition("filename*=UTF-8''")[2])
            assert filename == preview["filename"]
            destination = directory / filename
            destination.write_bytes(response.read())
        if export_format == "markdown":
            markdown = destination.read_text(encoding="utf-8")
            for value in ("批量验证文字", "批量验证图片", "批量验证链接", "批量验证模板", "确认全部重要资料已选中", "{{主题}}", "https://example.org/export-guide", "标签：", "创建时间：", "来源："):
                assert value in markdown
        elif export_format == "json":
            records = json.loads(destination.read_text(encoding="utf-8"))["收藏内容"]
            assert len(records) == 4
            assert {record["标题"] for record in records} == {item["title"] for item in preview["items"]}
        else:
            image_filename = next(item["archive_filename"] for item in preview["items"] if item["kind"] == "图片")
            assert image_filename.endswith("-重要资料_.png")
            with zipfile.ZipFile(destination) as archive:
                assert archive.testzip() is None
                names = set(archive.namelist())
                assert names == {"索引.md", "索引.json", image_filename}
                assert archive.read("索引.md").decode("utf-8") == markdown
                assert json.loads(archive.read("索引.json"))["收藏内容"] == records
                archive.extractall(directory / "解压")
            exported_image = (directory / "解压" / image_filename).read_bytes()
            assert exported_image == BUNDLE_SMOKE_IMAGE
            index = (directory / "解压" / "索引.md").read_text(encoding="utf-8")
            assert "批量验证模板" in index
            assert "https://example.org/export-guide" in index
            print(f"{directory.name} ZIP 成员 {json.dumps(sorted(names), ensure_ascii=False)}")
            print(
                f"{directory.name} 解压原图 {len(exported_image)} 字节，"
                f"SHA-256 {hashlib.sha256(exported_image).hexdigest()}，与保存原图一致"
            )
        print(
            f"{directory.name} 下载 {filename}，{destination.stat().st_size} 字节，"
            f"预览及内容均为 {preview['count']} 条"
        )
    return expected_titles


def bundle_export_restart_smoke() -> None:
    """用同一份 SQLite 收藏数据验证批量导出与应用重启后的复导出。"""
    with tempfile.TemporaryDirectory(prefix="clipnest-export-smoke-") as temporary_dir:
        database_path = Path(temporary_dir) / "export-smoke.sqlite3"
        fixture, fixture_thread, fixture_url = start_fixture_server()
        server: subprocess.Popen[str] | None = None
        try:
            server, base_url = start_server(database_path)
            clip_ids, template_id = create_bundle_export_fixtures(base_url, fixture_url)
            print("首次启动，通过真实应用接口保存 3 条收藏和 1 个关联模板")
            titles = bundle_export_smoke(
                base_url,
                Path(temporary_dir) / "首次导出",
                clip_ids,
                template_id,
            )
            bundle_export_browser_smoke(
                base_url, Path(temporary_dir) / "首次浏览器导出", titles
            )

            stop_server(server)
            server = None
            print("应用已停止，使用同一 SQLite 数据库重新启动")
            server, base_url = start_server(database_path)
            bundle_export_smoke(
                base_url,
                Path(temporary_dir) / "重启导出",
                clip_ids,
                template_id,
            )
            bundle_export_browser_smoke(
                base_url, Path(temporary_dir) / "重启浏览器导出", titles
            )
            for filename in ("收藏导出.md", "收藏导出.json"):
                assert (Path(temporary_dir) / "首次导出" / filename).read_bytes() == (
                    Path(temporary_dir) / "重启导出" / filename
                ).read_bytes()
            print("重启前后 Markdown 和 JSON 逐字节一致，收藏 ID 与原图均保留")
        finally:
            if server is not None:
                stop_server(server)
            stop_fixture_server(fixture, fixture_thread)
    print("批量导出筛选、三种格式、ZIP 原图及重启后复导出检查通过")


def browser_extension_end_to_end_smoke(
    database_path: Path, source_url: str, profile_path: Path
) -> None:
    """在独立数据库中验证扩展保存、搜索和收件箱编辑流程。"""
    server: subprocess.Popen[str] | None = None
    try:
        server, base_url = start_server(database_path)
        collection = request(
            base_url, "/api/collections", "POST", {"name": "快速收藏验证"}
        )
        browser_extension_smoke(
            base_url,
            source_url,
            collection["name"],
            profile_path,
        )
        stop_server(server)
        server = None
        server, base_url = start_server(database_path)
        saved_clips = request(
            base_url,
            f"/api/clips?{urlencode({'q': '真实网页正文'})}",
        )
        assert len(saved_clips) == 1
        clip = request(base_url, f"/api/clips/{saved_clips[0]['id']}")
        assert clip["title"] == "扩展真实浏览器页面标题"
        assert clip["url"] == source_url
        assert clip["content"] == "扩展读取并保存的真实网页正文。"
        assert clip["tags"] == ["收件箱编辑标签"]
        assert clip["collection_id"] == collection["id"]
        assert clip["in_inbox"] is True
        confirmed_matches = request(
            base_url, f"/api/clips?{urlencode({'q': '后续说明'})}"
        )
        assert len(confirmed_matches) == 1
        confirmed_clip = request(
            base_url, f"/api/clips/{confirmed_matches[0]['id']}"
        )
        assert confirmed_clip["id"] != clip["id"]
        assert confirmed_clip["title"] == clip["title"]
        assert confirmed_clip["url"] == source_url
        assert "这是新剪藏中补充的一句后续说明。" in confirmed_clip["content"]
        assert confirmed_clip["collection_id"] == collection["id"]
        assert confirmed_clip["in_inbox"] is True
        inbox_clip_ids = {
            item["id"] for item in request(base_url, "/api/inbox")["clips"]
        }
        assert {clip["id"], confirmed_clip["id"]} <= inbox_clip_ids
        assert [item["id"] for item in request(
            base_url, f"/api/clips?collection={collection['id']}"
        )] == [confirmed_clip["id"], clip["id"]]
        persisted_collection = next(
            item
            for item in request(base_url, "/api/collections")
            if item["id"] == collection["id"]
        )
        assert persisted_collection["clip_count"] == 2
        assert [item["id"] for item in request(
            base_url, f"/api/clips?{urlencode({'q': '真实网页正文'})}"
        )] == [clip["id"]]
        assert [item["id"] for item in request(
            base_url, f"/api/clips?{urlencode({'q': '收件箱编辑标签'})}"
        )] == [clip["id"]]
    finally:
        if server is not None:
            stop_server(server)


def browser_extension_only_smoke() -> None:
    """启动真实应用和本地示例页，单独验证浏览器扩展保存流程。"""
    with tempfile.TemporaryDirectory(
        prefix="clipnest-extension-smoke-"
    ) as temporary_dir:
        fixture, fixture_thread, fixture_url = start_fixture_server()
        try:
            browser_extension_end_to_end_smoke(
                Path(temporary_dir) / "extension-smoke.sqlite3",
                fixture_url,
                Path(temporary_dir) / "browser-profile",
            )
        finally:
            stop_fixture_server(fixture, fixture_thread)
    print("浏览器扩展快速收藏、列表搜索与收件箱编辑检查通过")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-smoke-") as temporary_dir:
        database_path = Path(temporary_dir) / "smoke.sqlite3"
        fixture, fixture_thread, fixture_url = start_fixture_server()
        fixture_stopped = False
        try:
            server, base_url = start_server(database_path)
            try:
                assert "ClipNest" in page(base_url, "/")
                assert "收件箱" in page(base_url, "/inbox")

                # GET keeps the local preview form; POST returns the bookmarklet-filled SPA.
                preview_page = page(base_url, "/quick-capture")
                assert 'id="captureForm"' in preview_page
                assert 'fetch("/api/quick-capture/preview"' in preview_page
                page_content = "浏览器实际文章正文，不依赖文字选区。"
                posted_fields = {
                    "url": "https://example.net/article?from=bookmarklet",
                    "title": "从浏览器一键剪藏",
                    "content": page_content,
                }
                prefilled_page = post_form_page(base_url, "/quick-capture", posted_fields)
                embedded_capture = json.dumps(posted_fields, ensure_ascii=False)
                assert f'<script id="quickCaptureData" type="application/json">{embedded_capture}</script>' in prefilled_page
                assert 'id="quickCaptureForm"' in prefilled_page

                settings_page = page(base_url, "/?settings=1")
                assert 'id="bookmarkletLink"' in settings_page
                assert 'f.method="post"' in settings_page
                assert "URLSearchParams({url:location.href" not in settings_page

                offline_clip_title = "离线快照实跑标题"
                offline_clip_id = offline_snapshot_capture_browser_smoke(
                    base_url, fixture_url, offline_clip_title
                )
                offline_expected_title = "Clipnest 本地验证文章"
                offline_expected_content = (
                    "这是一段用于验证离线正文快照的本地文章内容。"
                )
                offline_highlights = offline_highlights_create_browser_smoke(
                    base_url, offline_clip_id
                )

                collection = request(
                    base_url, "/api/collections", "POST", {"name": "整理后的资料"}
                )
                collection_id = collection["id"]
                request(
                    base_url,
                    f"/api/collections/{collection_id}/clips/{offline_clip_id}",
                    "PUT",
                )

                # The browser check starts with an empty inbox and verifies its first save.
                browser_smoke(base_url, collection["name"])
                collection_browser_smoke(base_url)
                captured_source_url = f"{base_url}/"

                # Exercise template conversion and clipboard use in a real page,
                # then restart FastAPI before searching and reusing the template.
                template_collection = request(
                    base_url, "/api/collections", "POST", {"name": "模板生成结果"}
                )
                snippet_template_browser_smoke(base_url, template_collection["name"])
                text_compare_browser_smoke(base_url)
                template_result_text = (
                    "各位好，林青负责「ClipNest 下一版」，项目将于2027年1月5日发布。"
                    "请林青关注后续安排。"
                )
                saved_template_results = request(
                    base_url,
                    f"/api/clips?{urlencode({'q': '项目发布通知'})}",
                )
                assert any(
                    clip["content"] == template_result_text
                    and clip["collection_id"] == template_collection["id"]
                    for clip in saved_template_results
                ), "生成文字应保存为可搜索且加入收藏集的剪藏"
                bundle_clip_ids, bundle_template_id = create_bundle_export_fixtures(
                    base_url, fixture_url
                )
                bundle_titles = bundle_export_smoke(
                    base_url,
                    Path(temporary_dir) / "首次导出",
                    bundle_clip_ids,
                    bundle_template_id,
                )
                bundle_export_browser_smoke(
                    base_url, Path(temporary_dir) / "首次浏览器导出", bundle_titles
                )
                stop_server(server)
                server, base_url = start_server(database_path)
                bundle_export_smoke(
                    base_url,
                    Path(temporary_dir) / "重启导出",
                    bundle_clip_ids,
                    bundle_template_id,
                )
                bundle_export_browser_smoke(
                    base_url, Path(temporary_dir) / "重启浏览器导出", bundle_titles
                )
                snippet_template_reopen_browser_smoke(base_url, "项目发布通知")

                browser_capture_results = request(
                    base_url,
                    f"/api/clips?{urlencode({'q': '浏览器实际页面标题'})}",
                )
                assert len(browser_capture_results) == 1
                captured_clip = request(
                    base_url, f"/api/clips/{browser_capture_results[0]['id']}"
                )
                assert captured_clip["content"] == page_content
                assert captured_clip["url"] == captured_source_url
                assert captured_clip["title"] == "浏览器实际页面标题"
                assert set(captured_clip["tags"]) == {"浏览器", "自动保存"}
                assert captured_clip["notes"] == "由真实浏览器执行书签按钮保存。"
                assert captured_clip["collection_id"] == collection_id
                assert captured_clip["id"] in {
                    clip["id"] for clip in request(base_url, "/api/inbox")["clips"]
                }

                outside_inbox = request(
                    base_url,
                    "/api/clips",
                    "POST",
                    {
                        "url": "https://example.org/finished",
                        "title": "直接保存",
                        "send_to_inbox": False,
                    },
                )
                epub_browser_smoke(
                    base_url,
                    collection["name"],
                    Path(temporary_dir) / "collection.epub",
                    captured_clip,
                    offline_expected_content,
                    outside_inbox["id"],
                )

                browser_extension_end_to_end_smoke(
                    Path(temporary_dir) / "extension-smoke.sqlite3",
                    fixture_url,
                    Path(temporary_dir) / "extension-browser-profile",
                )

                quick_capture_snapshot_title = "快速剪藏离线快照标题"
                quick_capture_snapshot_id = quick_capture_snapshot_browser_smoke(
                    base_url, fixture_url, quick_capture_snapshot_title
                )

                preview = request(
                    base_url, "/api/quick-capture/preview", "POST", {"url": fixture_url}
                )
                assert preview["fetched"] is True
                assert preview["title"] == "Clipnest 本地验证文章"
                assert preview["source_domain"] == "127.0.0.1"
                assert preview["description"] == "用于验证快速剪藏网页预览。"

                web_result = request(
                    base_url,
                    "/api/quick-capture",
                    "POST",
                    {
                        "url": fixture_url,
                        "title": preview["title"],
                        "description": preview["description"],
                        "notes": "稍后阅读并归档。",
                    },
                )
                first_clip = web_result["clip"]
                assert web_result["redirect"]
                assert first_clip["title"] == preview["title"]
                assert first_clip["source_domain"] == preview["source_domain"]
                assert first_clip["notes"] == "稍后阅读并归档。"
                assert first_clip["in_inbox"] is True

                text_result = request(
                    base_url,
                    "/api/quick-capture",
                    "POST",
                    {"text": "保留一段稍后要归档的文字。", "notes": "回头整理引用。"},
                )
                text_clip = text_result["clip"]
                assert text_result["redirect"]
                assert text_clip["content"] == "保留一段稍后要归档的文字。"
                assert text_clip["notes"] == "回头整理引用。"
                assert text_clip["source_type"] == "text"
                assert text_clip["in_inbox"] is True

                second_clip = request(
                    base_url,
                    "/api/clips",
                    "POST",
                    {
                        "url": "https://docs.python.org/3/library/sqlite3.html",
                        "title": "待整理的文档",
                        "tags": ["Python"],
                        "send_to_inbox": True,
                    },
                )

                inbox = request(base_url, "/api/inbox")
                api_clip_ids = {
                    first_clip["id"],
                    text_clip["id"],
                    second_clip["id"],
                    quick_capture_snapshot_id,
                }
                assert inbox["count"] == 5
                assert {clip["id"] for clip in inbox["clips"]} == api_clip_ids | {
                    captured_clip["id"]
                }

                # Complete the API-created clips, leaving the bookmarklet save in inbox.
                api_order = [
                    clip["id"] for clip in inbox["clips"] if clip["id"] in api_clip_ids
                ]
                completed_ids: set[int] = set()
                for clip_id in api_order:
                    is_first = clip_id == first_clip["id"]
                    updated_title = "SQLite 持久化指南" if is_first else f"已整理剪藏 {clip_id}"
                    request(
                        base_url,
                        f"/api/clips/{clip_id}",
                        "PATCH",
                        {
                            "title": updated_title,
                            "tags": ["数据库", "整理完成"],
                            "notes": "已核对内容并归入收藏集。",
                            "collection_id": collection_id if is_first else None,
                        },
                    )
                    if is_first:
                        first_clip["title"] = updated_title
                    completed = request(
                        base_url, f"/api/clips/{clip_id}/complete", "POST", {}
                    )
                    completed_ids.add(clip_id)
                    remaining_ids = [
                        clip["id"]
                        for clip in inbox["clips"]
                        if clip["id"] not in completed_ids
                    ]
                    assert completed["count"] == len(remaining_ids)
                    assert next_clip_id(completed) == (remaining_ids[0] if remaining_ids else None)

                remaining_inbox = request(base_url, "/api/inbox")
                assert remaining_inbox["count"] == 1
                assert remaining_inbox["clips"][0]["id"] == captured_clip["id"]
                assert outside_inbox["id"] not in {
                    clip["id"] for clip in remaining_inbox["clips"]
                }

                search_results = request(
                    base_url, f"/api/clips?{urlencode({'q': '持久化指南'})}"
                )
                assert [clip["id"] for clip in search_results] == [first_clip["id"]]
                collection_clips = request(
                    base_url, f"/api/clips?collection={collection_id}"
                )
                assert {clip["id"] for clip in collection_clips} == {
                    first_clip["id"],
                    captured_clip["id"],
                    offline_clip_id,
                }
                collection_list = request(base_url, "/api/collections")
                assert next(
                    item for item in collection_list if item["id"] == collection_id
                )["clip_count"] == 3

                try:
                    request(
                        base_url,
                        "/api/shared-collections",
                        "POST",
                        {
                            "title": "空主题页",
                            "description": "无剪藏不应创建主题页。",
                            "collection_id": collection_id,
                            "clip_ids": [],
                        },
                    )
                except HTTPError as error:
                    assert error.code == 422
                else:
                    raise AssertionError("没有剪藏的主题页应被拒绝")

                topic_image_id, topic_image_title = add_topic_image_fixture(
                    base_url, collection_id
                )
                topics_browser_smoke(
                    base_url,
                    collection["name"],
                    "SQLite 持久化指南",
                    captured_clip["title"],
                    topic_image_title,
                    fixture_url,
                    captured_source_url,
                    Path(temporary_dir) / "主题独立 HTML.html",
                )

                shared = request(
                    base_url,
                    "/api/shared-collections",
                    "POST",
                    {
                        "title": "研究资料主题阅读",
                        "description": "围绕 SQLite 与浏览器剪藏的阅读清单。",
                        "collection_id": collection_id,
                        "clip_ids": [first_clip["id"], captured_clip["id"]],
                    },
                )
                assert shared["collection_id"] == collection_id
                assert [clip["id"] for clip in shared["clips"]] == [
                    first_clip["id"],
                    captured_clip["id"],
                ]
                assert [clip["position"] for clip in shared["clips"]] == [0, 1]

                shared = request(
                    base_url,
                    f"/api/shared-collections/{shared['id']}",
                    "PUT",
                    {
                        "title": "研究资料主题阅读（已调整）",
                        "description": "调整说明：先读浏览器剪藏，再读 SQLite 指南。",
                        "collection_id": collection_id,
                        "clip_ids": [captured_clip["id"], first_clip["id"]],
                    },
                )
                assert shared["title"] == "研究资料主题阅读（已调整）"
                assert shared["description"] == "调整说明：先读浏览器剪藏，再读 SQLite 指南。"
                assert [clip["id"] for clip in shared["clips"]] == [
                    captured_clip["id"],
                    first_clip["id"],
                ]
                assert [clip["position"] for clip in shared["clips"]] == [0, 1]
                public_reader = request(
                    base_url, f"/api/shared/{shared['share_id']}"
                )
                assert set(public_reader) == {"title", "description", "clips"}
                assert [clip["title"] for clip in public_reader["clips"]] == [
                    captured_clip["title"],
                    first_clip["title"],
                ]
                assert public_reader["clips"][0]["content"] == page_content
                assert public_reader["clips"][0]["url"] == captured_source_url
                assert public_reader["clips"][0]["notes"] == "由真实浏览器执行书签按钮保存。"
                assert public_reader["clips"][1]["url"] == fixture_url
                assert public_reader["clips"][1]["notes"] == "已核对内容并归入收藏集。"
                management_fields = {
                    "tags",
                    "collection_id",
                    "collection_ids",
                    "in_inbox",
                }
                assert all(
                    not management_fields.intersection(clip)
                    for clip in public_reader["clips"]
                ), "分享接口不应暴露剪藏管理字段"
                shared_html = page(base_url, shared["share_url"])
                assert 'id="title"' in shared_html
                assert 'id="description"' in shared_html
                assert 'id="readingList"' in shared_html
                assert "fetch(`/api/shared/" in shared_html
                reader_browser_smoke(
                    base_url,
                    shared["share_url"],
                    shared["title"],
                    shared["description"],
                    [captured_clip["title"], first_clip["title"]],
                    [captured_source_url, fixture_url],
                )
            finally:
                stop_server(server)

            # 原网页下线后再启动应用，确认离线正文来自持久化快照。
            stop_fixture_server(fixture, fixture_thread)
            fixture_stopped = True
            server, base_url = start_server(database_path)
            try:
                assert "收件箱" in page(base_url, "/inbox")
                inbox = request(base_url, "/api/inbox")
                assert inbox["count"] == 1
                assert inbox["clips"][0]["id"] == captured_clip["id"]

                saved_clip = request(base_url, f"/api/clips/{first_clip['id']}")
                assert saved_clip["title"] == "SQLite 持久化指南"
                assert saved_clip["tags"] == ["数据库", "整理完成"]
                assert saved_clip["notes"] == "已核对内容并归入收藏集。"
                saved_text = request(base_url, f"/api/clips/{text_clip['id']}")
                assert saved_text["content"] == "保留一段稍后要归档的文字。"
                assert saved_text["in_inbox"] is False
                saved_second = request(base_url, f"/api/clips/{second_clip['id']}")
                assert saved_second["tags"] == ["数据库", "整理完成"]
                assert saved_second["in_inbox"] is False

                saved_collection_clips = request(
                    base_url, f"/api/clips?collection={collection_id}"
                )
                assert {clip["id"] for clip in saved_collection_clips} == {
                    first_clip["id"],
                    captured_clip["id"],
                    offline_clip_id,
                    topic_image_id,
                }
                saved_capture = request(base_url, f"/api/clips/{captured_clip['id']}")
                assert saved_capture["url"] == captured_source_url
                assert saved_capture["title"] == "浏览器实际页面标题"
                assert saved_capture["content"] == page_content
                assert set(saved_capture["tags"]) == {"浏览器", "自动保存"}
                assert saved_capture["notes"] == "由真实浏览器执行书签按钮保存。"
                saved_offline_clip = request(base_url, f"/api/clips/{offline_clip_id}")
                assert saved_offline_clip["title"] == offline_clip_title
                assert saved_offline_clip["url"] == fixture_url
                saved_snapshot = request(
                    base_url, f"/api/clips/{offline_clip_id}/snapshot"
                )
                assert saved_snapshot["clip_id"] == offline_clip_id
                assert saved_snapshot["title"] == offline_expected_title
                assert saved_snapshot["source_url"] == fixture_url
                assert offline_expected_content in saved_snapshot["content"]
                saved_quick_capture = request(
                    base_url, f"/api/clips/{quick_capture_snapshot_id}"
                )
                assert saved_quick_capture["title"] == (
                    f"已整理剪藏 {quick_capture_snapshot_id}"
                )
                assert saved_quick_capture["url"] == fixture_url
                quick_capture_snapshot = request(
                    base_url,
                    f"/api/clips/{quick_capture_snapshot_id}/snapshot",
                )
                assert quick_capture_snapshot["clip_id"] == quick_capture_snapshot_id
                assert quick_capture_snapshot["title"] == offline_expected_title
                assert quick_capture_snapshot["source_url"] == fixture_url
                assert offline_expected_content in quick_capture_snapshot["content"]
                offline_snapshot_reader_browser_smoke(
                    base_url,
                    offline_clip_id,
                    collection_id,
                    offline_clip_title,
                    offline_expected_title,
                    fixture_url,
                    offline_expected_content,
                    offline_highlights,
                )
                assert outside_inbox["id"] in {
                    clip["id"] for clip in request(base_url, "/api/clips")
                }
                persisted_shared = request(
                    base_url, f"/api/shared-collections/{shared['id']}"
                )
                assert persisted_shared["title"] == shared["title"]
                assert [
                    (clip["id"], clip["position"])
                    for clip in persisted_shared["clips"]
                ] == [
                    (captured_clip["id"], 0),
                    (first_clip["id"], 1),
                ]
                persisted_reader = request(
                    base_url, f"/api/shared/{shared['share_id']}"
                )
                assert persisted_reader["title"] == shared["title"]
                assert [clip["title"] for clip in persisted_reader["clips"]] == [
                    captured_clip["title"],
                    first_clip["title"],
                ]
                assert request(
                    base_url,
                    f"/api/shared-collections/{shared['id']}",
                    "DELETE",
                ) is None
                for removed_path in (
                    f"/api/shared/{shared['share_id']}",
                    shared["share_url"],
                ):
                    try:
                        if removed_path.startswith("/api/"):
                            request(base_url, removed_path)
                        else:
                            page(base_url, removed_path)
                    except HTTPError as error:
                        assert error.code == 404
                    else:
                        raise AssertionError(f"删除主题页后应返回 404：{removed_path}")
            finally:
                stop_server(server)
        finally:
            if not fixture_stopped:
                stop_fixture_server(fixture, fixture_thread)

    print("端到端冒烟检查通过")


if __name__ == "__main__":
    argument_parser = argparse.ArgumentParser(description="ClipNest 真实应用冒烟检查")
    smoke_modes = argument_parser.add_mutually_exclusive_group()
    smoke_modes.add_argument(
        "--bundle-export-only",
        action="store_true",
        help="仅运行批量导出、ZIP 内容与重启后复导出检查",
    )
    smoke_modes.add_argument(
        "--browser-extension-only",
        action="store_true",
        help="仅运行浏览器扩展真实页面收藏、搜索与编辑检查",
    )
    arguments = argument_parser.parse_args()
    if arguments.bundle_export_only:
        bundle_export_restart_smoke()
    elif arguments.browser_extension_only:
        browser_extension_only_smoke()
    else:
        main()
