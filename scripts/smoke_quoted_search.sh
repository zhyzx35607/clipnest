#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

exec node - <<'JS'
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const ROOT = fs.realpathSync(process.cwd());
const TARGET_TITLE = "读书札记：古籍修复记录";
const NEAR_MATCH_TITLE = "藏书整理：文献归档记录";
const METADATA_TITLE = "只有标题的纸鹤档案条目";
const TARGET_PHRASE = '青山竹影 "古籍档案标记"';
const METADATA_PHRASE = "纸鹤档案条目";
const TARGET_BODY =
  '田野笔记：夜间扫描结束后，请在青山竹影 "古籍档案标记"旁补充修复日期，' +
  "并把原始标签与这篇读书札记一同保存。";
const NEAR_MATCH_BODY =
  "田野笔记：青山藏书架上有一枚古籍档案标记，夜间扫描结束后再整理书目。";
const UPDATED_PHRASE = "琥珀星河馆藏编号";
const UPDATED_BODY =
  "修订笔记：这篇文章现在使用琥珀星河馆藏编号，馆藏记录已经复核并归档。";

function isWithin(directory, candidate) {
  const relative = path.relative(directory, candidate);
  return (
    relative === "" ||
    (relative !== ".." &&
      !relative.startsWith(`..${path.sep}`) &&
      !path.isAbsolute(relative))
  );
}

function createPrivateStateDirectory() {
  const candidates = [
    process.env.TMPDIR,
    process.env.TEMP,
    process.env.TMP,
    os.tmpdir(),
    "/tmp",
    "/var/tmp",
  ];
  const tried = new Set();

  for (const candidate of candidates) {
    if (!candidate || tried.has(candidate)) {
      continue;
    }
    tried.add(candidate);

    try {
      const tempBase = fs.realpathSync(candidate);
      if (
        !fs.statSync(tempBase).isDirectory() ||
        isWithin(ROOT, tempBase)
      ) {
        continue;
      }
      fs.accessSync(tempBase, fs.constants.W_OK | fs.constants.X_OK);

      const stateDir = fs.mkdtempSync(
        path.join(tempBase, "clipnest-quoted-search-"),
      );
      fs.chmodSync(stateDir, 0o700);
      return fs.realpathSync(stateDir);
    } catch {
      // An invalid or inaccessible TMPDIR should not prevent using /tmp.
    }
  }

  throw new Error(
    "Could not create private smoke-test state outside the repository. " +
      "Check TMPDIR, TEMP, TMP, and /tmp permissions.",
  );
}

function removePrivateStateDirectory(stateDir) {
  if (!fs.existsSync(stateDir)) {
    return;
  }

  const metadata = fs.lstatSync(stateDir);
  const resolved = fs.realpathSync(stateDir);
  if (
    !metadata.isDirectory() ||
    metadata.isSymbolicLink() ||
    !path.basename(stateDir).startsWith("clipnest-quoted-search-") ||
    resolved !== stateDir ||
    isWithin(ROOT, resolved)
  ) {
    throw new Error(`Refusing to remove unexpected smoke-test state path: ${stateDir}`);
  }
  fs.rmSync(stateDir, { recursive: true, force: true });
}

function escapeHtml(value) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function startArticleFixture() {
  const articles = new Map([
    ["/target", [TARGET_TITLE, TARGET_BODY]],
    ["/near-match", [NEAR_MATCH_TITLE, NEAR_MATCH_BODY]],
    ["/metadata-only", [METADATA_TITLE, ""]],
  ]);
  const server = http.createServer((request, response) => {
    const article = articles.get(request.url);
    if (!article) {
      response.writeHead(404);
      response.end("Not found");
      return;
    }

    const [title, content] = article;
    const document =
      '<!doctype html><html><head><meta charset="utf-8">' +
      `<title>${escapeHtml(title)}</title></head><body><main><article>` +
      `<h1>${escapeHtml(title)}</h1><p>${escapeHtml(content)}</p>` +
      "</article></main></body></html>";
    response.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    response.end(document);
  });

  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      server.removeListener("error", reject);
      const address = server.address();
      resolve({ server, url: `http://127.0.0.1:${address.port}` });
    });
  });
}

async function stopArticleFixture(server) {
  await new Promise((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()));
  });
  if (server.listening) {
    throw new Error("本地文章网页服务未能正常退出");
  }
}

async function cleanupResources(browser, server, fixture, stateDir) {
  const errors = [];
  let safeToRemoveState = true;

  if (browser) {
    try {
      await browser.close();
    } catch (error) {
      errors.push(new Error(`Could not close Chromium: ${error}`));
      safeToRemoveState = false;
    }
  }
  if (server) {
    try {
      await stopClipnestServer(server);
    } catch (error) {
      errors.push(new Error(`Could not stop ClipNest: ${error}`));
      safeToRemoveState = false;
    }
  }
  if (fixture) {
    try {
      await stopArticleFixture(fixture.server);
    } catch (error) {
      errors.push(new Error(`Could not stop the article fixture: ${error}`));
    }
  }
  if (safeToRemoveState) {
    try {
      removePrivateStateDirectory(stateDir);
    } catch (error) {
      errors.push(new Error(`Could not remove smoke-test state: ${error}`));
    }
  } else {
    errors.push(
      new Error(`Retained smoke-test state because a child process may still use it: ${stateDir}`),
    );
  }
  return errors;
}

class BrowserDiagnostics {
  constructor() {
    this.errors = [];
  }

  watch(page) {
    page.on("console", (message) => {
      if (message.type() === "error") {
        this.errors.push(`console.error: ${message.text()}`);
      }
    });
    page.on("pageerror", (error) => this.errors.push(`pageerror: ${error}`));
    page.on("response", (response) => {
      if (response.status() >= 500) {
        this.errors.push(`HTTP ${response.status()}: ${response.url()}`);
      }
    });
  }

  assertClean() {
    assert.equal(
      this.errors.length,
      0,
      `浏览器记录到错误：\n${this.errors.join("\n")}`,
    );
  }
}

function childEnvironment(stateDir, databasePath) {
  const environment = { ...process.env };
  const sourcePath = path.join(ROOT, "src");
  environment.PYTHONPATH = [sourcePath, environment.PYTHONPATH]
    .filter(Boolean)
    .join(path.delimiter);
  environment.CLIPNEST_DB_PATH = databasePath;
  environment.PYTHONDONTWRITEBYTECODE = "1";
  environment.XDG_DATA_HOME = path.join(stateDir, "data");
  environment.XDG_CONFIG_HOME = path.join(stateDir, "config");
  environment.XDG_CACHE_HOME = path.join(stateDir, "cache");
  for (const name of ["data", "config", "cache"]) {
    fs.mkdirSync(path.join(stateDir, name), { recursive: true });
  }
  return environment;
}

function waitForExit(child, timeoutMs) {
  if (child.exitCode !== null || child.signalCode !== null) {
    return Promise.resolve(true);
  }

  return new Promise((resolve) => {
    const onExit = () => {
      clearTimeout(timer);
      resolve(true);
    };
    const timer = setTimeout(() => {
      child.removeListener("exit", onExit);
      resolve(false);
    }, timeoutMs);
    child.once("exit", onExit);
  });
}

async function stopClipnestServer(server) {
  if (server.process.exitCode === null && server.process.signalCode === null) {
    server.process.kill("SIGTERM");
    if (!(await waitForExit(server.process, 5000))) {
      server.process.kill("SIGKILL");
      if (!(await waitForExit(server.process, 5000))) {
        throw new Error("ClipNest 服务进程在强制终止后仍未退出");
      }
    }
  }
  return server.stderr;
}

async function startClipnestServer(stateDir, databasePath) {
  const portProbe = http.createServer();
  await new Promise((resolve, reject) => {
    portProbe.once("error", reject);
    portProbe.listen(0, "127.0.0.1", () => {
      portProbe.removeListener("error", reject);
      resolve();
    });
  });
  const port = portProbe.address().port;
  await new Promise((resolve, reject) => {
    portProbe.close((error) => (error ? reject(error) : resolve()));
  });

  const baseUrl = `http://127.0.0.1:${port}`;
  const pythonExecutable = process.env.PYTHON || "python3";
  const child = spawn(
    pythonExecutable,
    [
      "-m",
      "uvicorn",
      "clipnest.app:app",
      "--host",
      "127.0.0.1",
      "--port",
      String(port),
      "--log-level",
      "warning",
    ],
    {
      cwd: ROOT,
      env: childEnvironment(stateDir, databasePath),
      stdio: ["ignore", "ignore", "pipe"],
    },
  );
  let stderr = "";
  child.stderr.setEncoding("utf8");
  child.stderr.on("data", (chunk) => {
    stderr += chunk;
  });
  child.on("error", (error) => {
    stderr += `\n${error}`;
  });
  const server = { process: child, get stderr() { return stderr; } };

  for (let attempt = 0; attempt < 300; attempt += 1) {
    if (child.exitCode !== null || child.signalCode !== null) {
      const details = await stopClipnestServer(server);
      throw new Error(`ClipNest failed to start:\n${details}`);
    }
    try {
      const response = await fetch(baseUrl, { signal: AbortSignal.timeout(2000) });
      if (response.ok) {
        return { server, baseUrl };
      }
    } catch {
      // The application can refuse connections while Uvicorn is starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }

  const details = await stopClipnestServer(server);
  throw new Error(`ClipNest did not become ready within 30 seconds:\n${details}`);
}

async function expectVisible(locator) {
  await locator.waitFor({ state: "visible" });
}

async function expectText(page, selector, expected) {
  await page.waitForFunction(
    ({ selector: elementSelector, expected: expectedText }) => {
      const element = document.querySelector(elementSelector);
      return element && element.innerText.trim() === expectedText;
    },
    { selector, expected },
  );
}

async function expectContainedText(page, selector, expected) {
  await page.waitForFunction(
    ({ selector: elementSelector, expected: expectedText }) => {
      const element = document.querySelector(elementSelector);
      return element && element.innerText.includes(expectedText);
    },
    { selector, expected },
  );
}

async function expectValue(page, selector, expected) {
  await page.waitForFunction(
    ({ selector: elementSelector, expected: expectedValue }) => {
      const element = document.querySelector(elementSelector);
      return element && element.value === expectedValue;
    },
    { selector, expected },
  );
}

async function articleContent(page, fixtureUrl, route) {
  await page.goto(`${fixtureUrl}${route}`);
  return {
    title: await page.locator("article h1").innerText(),
    content: await page.locator("article p").innerText(),
  };
}

async function saveClip(page, title, url, content, expectedCount) {
  await page.locator("#clipTitle").fill(title);
  await page.locator("#clipUrl").fill(url);
  await page.locator("#clipContent").fill(content);
  await page.locator("#sendToInbox").uncheck();
  await page.locator('#clipForm button[type="submit"]').click();
  await expectValue(page, "#clipTitle", "");
  await expectText(page, "#resultCount", `找到 ${expectedCount} 条剪藏`);
  await expectVisible(page.locator("#successNotice"));
  await expectContainedText(page, "#successNotice", "剪藏已保存");
}

async function search(page, query, expectedCount) {
  await page.locator("#queryFilter").fill(query);
  await page.locator('#filterForm button[type="submit"]').click();
  await expectText(page, "#resultCount", `找到 ${expectedCount} 条剪藏`);
  await page.waitForFunction(
    (count) => document.querySelectorAll("#clipList > .clip-card").length === count,
    expectedCount,
  );
}

async function runInitialBrowserCheck(browser, baseUrl, fixtureUrl, diagnostics) {
  const page = await browser.newPage();
  diagnostics.watch(page);
  const target = await articleContent(page, fixtureUrl, "/target");
  const nearMatch = await articleContent(page, fixtureUrl, "/near-match");
  const metadataOnly = await articleContent(page, fixtureUrl, "/metadata-only");
  await page.goto(baseUrl);
  await saveClip(page, target.title, `${fixtureUrl}/target`, target.content, 1);
  await saveClip(
    page,
    nearMatch.title,
    `${fixtureUrl}/near-match`,
    nearMatch.content,
    2,
  );
  await saveClip(
    page,
    metadataOnly.title,
    `${fixtureUrl}/metadata-only`,
    metadataOnly.content,
    3,
  );

  await search(page, `“${METADATA_PHRASE}”`, 1);
  assert.deepEqual(
    await page.locator(".clip-match-sources").allTextContents(),
    ["匹配来源：标题", "没有已保存的正文，无法定位原文。"],
  );
  await expectText(page, ".clip-match-action", "打开剪藏");

  await search(page, `“${TARGET_PHRASE}”`, 1);
  assert.equal(await page.locator("#clipList > .clip-card").count(), 1);
  await expectText(page, '#clipList button[data-action="open-clip"]', TARGET_TITLE);
  await expectText(page, ".clip-match-sources", "匹配来源：剪藏内容");
  await expectContainedText(
    page,
    ".clip-match-excerpt",
    `夜间扫描结束后，请在${TARGET_PHRASE}旁`,
  );
  await expectText(page, ".clip-match-excerpt mark", TARGET_PHRASE);
  await expectText(page, ".clip-match-action", "打开并定位");
  const clipId = await page.locator(".clip-match-action").getAttribute("data-id");
  assert.ok(clipId, "the match action should identify its saved clip");

  await page.locator(".clip-match-action").click();
  await expectVisible(page.locator('#detailDialog[open]'));
  await expectVisible(page.locator("#matchLocationStatus"));
  await expectText(
    page,
    "#matchLocationStatus",
    "已在剪藏内容中定位匹配原文。",
  );
  await expectText(page, "#detailBody mark", TARGET_PHRASE);

  const editor = page.locator("#detailContentEditor");
  await expectValue(page, "#detailContentEditor", TARGET_BODY);
  await editor.fill(UPDATED_BODY);
  await page.locator("#saveClipContent").click();
  await expectText(page, "#detailContentStatus", "正文已保存。");
  await expectValue(page, "#detailContentEditor", UPDATED_BODY);
  await page.locator("#closeDialog").click();

  await search(page, `“${TARGET_PHRASE}”`, 0);
  await expectVisible(page.locator("#clipList .empty"));
  await expectText(
    page,
    "#clipList .empty",
    "没有符合筛选条件的剪藏。请调整或清除筛选条件。",
  );
  await search(page, `“${UPDATED_PHRASE}”`, 1);
  assert.equal(await page.locator("#clipList > .clip-card").count(), 1);
  await expectText(page, ".clip-match-sources", "匹配来源：剪藏内容");
  await expectText(page, ".clip-match-excerpt mark", UPDATED_PHRASE);

  await page.close();
  diagnostics.assertClean();
}

async function verifyAfterRestart(browser, baseUrl, diagnostics) {
  const page = await browser.newPage();
  diagnostics.watch(page);
  await page.goto(baseUrl);
  await search(page, `“${UPDATED_PHRASE}”`, 1);
  assert.equal(await page.locator("#clipList > .clip-card").count(), 1);
  await expectText(page, '#clipList button[data-action="open-clip"]', TARGET_TITLE);
  await expectText(page, ".clip-match-excerpt mark", UPDATED_PHRASE);
  await page.locator(".clip-match-action").click();
  await expectVisible(page.locator('#detailDialog[open]'));
  await expectContainedText(page, "#detailBody", UPDATED_BODY);
  await expectText(page, "#detailBody mark", UPDATED_PHRASE);
  await page.close();
  diagnostics.assertClean();
}

async function main() {
  const stateDir = createPrivateStateDirectory();
  for (const name of ["TMPDIR", "TEMP", "TMP"]) {
    process.env[name] = stateDir;
  }

  const databasePath = path.join(stateDir, "clipnest.sqlite3");
  const diagnostics = new BrowserDiagnostics();
  let server = null;
  let browser = null;
  let fixture = null;
  let failure = null;

  try {
    const { chromium } = require("playwright");
    fixture = await startArticleFixture();
    let running = await startClipnestServer(stateDir, databasePath);
    server = running.server;
    browser = await chromium.launch({
      headless: true,
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    });
    await runInitialBrowserCheck(browser, running.baseUrl, fixture.url, diagnostics);
    await browser.close();
    browser = null;

    await stopClipnestServer(server);
    server = null;
    running = await startClipnestServer(stateDir, databasePath);
    server = running.server;
    browser = await chromium.launch({
      headless: true,
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    });
    await verifyAfterRestart(browser, running.baseUrl, diagnostics);
  } catch (error) {
    failure = error;
  }

  const cleanupErrors = await cleanupResources(
    browser,
    server,
    fixture,
    stateDir,
  );
  if (failure && cleanupErrors.length > 0) {
    throw new AggregateError(
      [failure, ...cleanupErrors],
      "Quoted-search smoke check failed and cleanup was incomplete",
    );
  }
  if (failure) {
    throw failure;
  }
  if (cleanupErrors.length > 0) {
    throw new AggregateError(cleanupErrors, "Quoted-search cleanup was incomplete");
  }

  console.log("Quoted-search browser smoke check passed.");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
JS
