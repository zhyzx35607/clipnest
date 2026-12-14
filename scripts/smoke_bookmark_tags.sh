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
const TITLE = "书签标签联合筛选记录";
const SAME_TAG_TITLE = "同标签但不匹配搜索词";
const SAME_QUERY_TITLE = "搜索词但没有目标标签";
const SEARCH_PHRASE = "cedar-quartz-automation";
const UPDATED_PHRASE = "winter-orchid-persistence";
const TAGS = ["自动化回归", "多标签验证"];
const UPDATED_TAGS = ["已读记录", "持久化验证"];
const INITIAL_CONTENT = `联合筛选匹配词 ${SEARCH_PHRASE} 初始正文。`;
const UPDATED_CONTENT = `修改后的正文保留检索词 ${UPDATED_PHRASE}，用于验证保存与重启。`;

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
    if (!candidate || tried.has(candidate)) continue;
    tried.add(candidate);

    try {
      const tempBase = fs.realpathSync(candidate);
      if (!fs.statSync(tempBase).isDirectory() || isWithin(ROOT, tempBase)) {
        continue;
      }
      fs.accessSync(tempBase, fs.constants.W_OK | fs.constants.X_OK);

      const stateDir = fs.mkdtempSync(
        path.join(tempBase, "clipnest-bookmark-tags-"),
      );
      fs.chmodSync(stateDir, 0o700);
      return fs.realpathSync(stateDir);
    } catch {}
  }

  throw new Error(
    "Could not create private smoke-test state outside the repository. " +
      "Check TMPDIR, TEMP, TMP, and /tmp permissions.",
  );
}

function removePrivateStateDirectory(stateDir) {
  if (!fs.existsSync(stateDir)) return;

  const metadata = fs.lstatSync(stateDir);
  const resolved = fs.realpathSync(stateDir);
  if (
    !metadata.isDirectory() ||
    metadata.isSymbolicLink() ||
    !path.basename(stateDir).startsWith("clipnest-bookmark-tags-") ||
    resolved !== stateDir ||
    isWithin(ROOT, resolved)
  ) {
    throw new Error(`Refusing to remove unexpected smoke-test state path: ${stateDir}`);
  }
  fs.rmSync(stateDir, { recursive: true, force: true });
}

function childEnvironment(stateDir, databasePath) {
  const environment = { ...process.env };
  environment.PYTHONPATH = [path.join(ROOT, "src"), environment.PYTHONPATH]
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
  const child = spawn(
    process.env.PYTHON || "python3",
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
      if (response.ok) return { server, baseUrl };
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 100));
  }

  const details = await stopClipnestServer(server);
  throw new Error(`ClipNest did not become ready within 30 seconds:\n${details}`);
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

async function expectTags(page, selector, expected) {
  await page.waitForFunction(
    ({ selector: elementSelector, expectedTags }) => {
      const element = document.querySelector(elementSelector);
      if (!element) return false;
      const actual = element.value.split(",").map((tag) => tag.trim()).sort();
      return JSON.stringify(actual) === JSON.stringify([...expectedTags].sort());
    },
    { selector, expectedTags: expected },
  );
}

async function saveClip(page, { title, content, tags, expectedCount }) {
  await page.locator("#clipTitle").fill(title);
  await page.locator("#clipContent").fill(content);
  await page.locator("#clipTags").fill(tags.join(", "));
  await page.locator("#sendToInbox").uncheck();
  await page.locator('#clipForm button[type="submit"]').click();
  await expectValue(page, "#clipTitle", "");
  await expectText(page, "#resultCount", `找到 ${expectedCount} 条剪藏`);
  await expectVisible(page.locator("#successNotice"));
  await expectContainedText(page, "#successNotice", "剪藏已保存");
}

async function filter(page, query, tag, expectedCount) {
  await page.locator("#queryFilter").fill(query);
  await page.locator("#tagFilter").fill(tag);
  await page.locator('#filterForm button[type="submit"]').click();
  await expectText(page, "#resultCount", `找到 ${expectedCount} 条剪藏`);
  await page.waitForFunction(
    (count) => document.querySelectorAll("#clipList > .clip-card").length === count,
    expectedCount,
  );
}

async function openOnlyResult(page, title) {
  assert.equal(await page.locator('#clipList button[data-action="open-clip"]').count(), 1);
  await expectText(page, '#clipList button[data-action="open-clip"]', title);
  await page.locator('#clipList button[data-action="open-clip"]').click();
  await expectVisible(page.locator('#detailDialog[open]'));
}

async function runInitialBrowserCheck(browser, baseUrl, diagnostics) {
  const page = await browser.newPage();
  diagnostics.watch(page);
  await page.goto(baseUrl);

  await saveClip(page, {
    title: TITLE,
    content: INITIAL_CONTENT,
    tags: TAGS,
    expectedCount: 1,
  });
  await saveClip(page, {
    title: SAME_TAG_TITLE,
    content: "这个条目没有请求中的检索词。",
    tags: TAGS,
    expectedCount: 2,
  });
  await saveClip(page, {
    title: SAME_QUERY_TITLE,
    content: `另一条记录包含 ${SEARCH_PHRASE}。`,
    tags: ["其他标签"],
    expectedCount: 3,
  });

  await filter(page, SEARCH_PHRASE, TAGS[0], 1);
  await openOnlyResult(page, TITLE);
  await expectTags(page, "#detailTagsInput", TAGS);
  await expectValue(page, "#detailContentEditor", INITIAL_CONTENT);

  await page.locator("#detailContentEditor").fill(UPDATED_CONTENT);
  await page.locator("#saveClipContent").click();
  await expectText(page, "#detailContentStatus", "正文已保存。");
  await expectValue(page, "#detailContentEditor", UPDATED_CONTENT);

  await page.locator("#detailTagsInput").fill(UPDATED_TAGS.join(", "));
  await page.locator('#detailBody button[data-action="save-tags"]').click();
  await expectText(page, "#detailTagsStatus", "标签已保存。");
  await expectTags(page, "#detailTagsInput", UPDATED_TAGS);
  await page.locator("#closeDialog").click();

  await filter(page, TITLE, TAGS[0], 0);
  await filter(page, TITLE, UPDATED_TAGS[0], 1);
  await expectText(page, '#clipList button[data-action="open-clip"]', TITLE);
  await page.close();
  diagnostics.assertClean();
}

async function verifyAfterRestart(browser, baseUrl, diagnostics) {
  const page = await browser.newPage();
  diagnostics.watch(page);
  await page.goto(baseUrl);
  await filter(page, UPDATED_PHRASE, UPDATED_TAGS[0], 1);
  await openOnlyResult(page, TITLE);
  await expectTags(page, "#detailTagsInput", UPDATED_TAGS);
  await expectValue(page, "#detailContentEditor", UPDATED_CONTENT);
  await page.close();
  diagnostics.assertClean();
}

async function cleanupResources(browser, server, stateDir) {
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

async function main() {
  const stateDir = createPrivateStateDirectory();
  const databasePath = path.join(stateDir, "clipnest.sqlite3");
  const diagnostics = new BrowserDiagnostics();
  let server = null;
  let browser = null;
  let failure = null;

  try {
    const { chromium } = require("playwright");
    let running = await startClipnestServer(stateDir, databasePath);
    server = running.server;
    browser = await chromium.launch({
      headless: true,
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    });
    await runInitialBrowserCheck(browser, running.baseUrl, diagnostics);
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

  const cleanupErrors = await cleanupResources(browser, server, stateDir);
  if (failure && cleanupErrors.length > 0) {
    throw new AggregateError(
      [failure, ...cleanupErrors],
      "Bookmark-tags smoke check failed and cleanup was incomplete",
    );
  }
  if (failure) throw failure;
  if (cleanupErrors.length > 0) {
    throw new AggregateError(cleanupErrors, "Bookmark-tags cleanup was incomplete");
  }

  console.log("Bookmark-tags browser smoke check passed.");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
JS
