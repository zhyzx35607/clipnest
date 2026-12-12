const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");

const [phase, baseUrl, screenshotPath, title, clipId, expectedMessage] = process.argv.slice(2);

async function openPage(browser, url) {
  const context = await browser.newContext();
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: url });
  const page = await context.newPage();
  page.setDefaultTimeout(180000);
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await page.locator("#imageFile").waitFor();
  return { context, page };
}

async function uploadAndRevise(browser) {
  const { context, page } = await openPage(browser, baseUrl);
  await page.locator("#imageFile").setInputFiles(screenshotPath);
  await page.locator("#imageTitle").fill(title);
  const uploadResponse = page.waitForResponse(response =>
    response.url().endsWith("/api/clips/images") && response.request().method() === "POST"
  );
  await page.getByRole("button", { name: "保存截图" }).click();
  const uploaded = await uploadResponse;
  assert.equal(uploaded.status(), 201);
  await page.locator("#detailDialog[open]").waitFor();
  await page.locator("#imagePreview").evaluate(image => image.decode());
  const imagePath = await page.locator("#imagePreview").getAttribute("src");
  const clipId = Number(imagePath.match(/\/api\/clips\/(\d+)\/image$/)[1]);

  const recognitionResponse = page.waitForResponse(response =>
    new RegExp(`/api/clips/${clipId}/recognize$`).test(response.url())
      && response.request().method() === "POST"
  );
  await page.locator("#recognizeImageText").click();
  const recognized = await recognitionResponse;
  assert.equal(recognized.status(), 200);
  const originalText = (await recognized.json()).raw_ocr_text;
  assert.match(originalText, /订单号/);
  assert.match(originalText, /A202612345/);
  assert.match(originalText, /REF-EN-4821/);

  const correctedText = "订单号 CN-FIX-2026\nReference REF-EN-4821\n手动校正文字";
  await page.locator("#correctedImageText").fill(correctedText);
  const saveResponse = page.waitForResponse(response =>
    new RegExp(`/api/clips/${clipId}/image-text$`).test(response.url())
      && response.request().method() === "PUT"
  );
  await page.locator("#saveImageText").click();
  const saved = await saveResponse;
  assert.equal(saved.status(), 200);
  const savedText = await saved.json();
  assert.equal(savedText.raw_ocr_text, originalText);
  assert.equal(savedText.corrected_ocr_text, correctedText);

  await page.locator("#copyImageText").click();
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), correctedText);
  console.log(JSON.stringify({
    phase: "upload-recognize-revise-copy",
    clip_id: clipId,
    recognized_chinese: "订单号",
    recognized_english: "REF-EN-4821",
    corrected_text: correctedText,
    copied_text_matches: true
  }));
  await context.close();
  return clipId;
}

async function searchAfterRestart(browser) {
  const { context, page } = await openPage(browser, baseUrl);
  await page.locator("#queryFilter").fill("CN-FIX-2026");
  await page.locator("#filterForm").evaluate(form => form.requestSubmit());
  const result = page.locator("article.clip-card").filter({ hasText: title });
  await result.waitFor();
  assert.equal(await page.locator("article.clip-card").count(), 1);
  const summary = result.locator(".image-summary");
  assert.match(await summary.innerText(), /截图命中/);
  assert.equal(await summary.locator("mark").innerText(), "CN-FIX-2026");

  const preview = result.locator("img.image-result-preview");
  await preview.evaluate(image => image.decode());
  assert.ok(await preview.evaluate(image => image.naturalWidth > 0 && image.naturalHeight > 0));
  const previewBytes = await page.evaluate(async image => {
    const response = await fetch(image.currentSrc);
    return { status: response.status, bytes: Array.from(new Uint8Array(await response.arrayBuffer())) };
  }, await preview.elementHandle());
  assert.equal(previewBytes.status, 200);
  assert.deepEqual(Buffer.from(previewBytes.bytes), fs.readFileSync(screenshotPath));

  await result.locator("button.image-result-open").click();
  await page.locator("#detailDialog[open]").waitFor();
  assert.match(await page.locator("#rawImageText").inputValue(), /A202612345/);
  assert.equal(await page.locator("#correctedImageText").inputValue(),
    "订单号 CN-FIX-2026\nReference REF-EN-4821\n手动校正文字");
  await page.locator("#imagePreview").evaluate(image => image.decode());
  const original = await page.locator("#imagePreview").evaluate(async image => ({
    width: image.naturalWidth,
    height: image.naturalHeight,
    status: (await fetch(image.currentSrc)).status
  }));
  assert.ok(original.width > 0 && original.height > 0);
  assert.equal(original.status, 200);
  console.log(JSON.stringify({
    phase: "restart-search-highlight-original-image",
    clip_id: Number(clipId),
    matched_text: await summary.locator("mark").innerText(),
    original_image_status: original.status,
    original_image_dimensions: `${original.width}x${original.height}`
  }));
  await context.close();
}

async function checkDependencyMessage(browser) {
  const { context, page } = await openPage(browser, baseUrl);
  await page.locator("#queryFilter").fill(title);
  await page.locator("#filterForm").evaluate(form => form.requestSubmit());
  const result = page.locator("article.clip-card").filter({ hasText: title });
  await result.waitFor();
  await result.locator("button.image-result-open").click();
  await page.locator("#detailDialog[open]").waitFor();
  const status = page.locator("#imageTextStatus");
  await page.locator("#recognizeImageText").click();
  await status.getByText(expectedMessage, { exact: false }).waitFor();
  assert.match(await status.innerText(), new RegExp(expectedMessage));
  console.log(JSON.stringify({ phase: "ocr-installation-guidance", message: await status.innerText() }));
  await context.close();
}

(async () => {
  const browser = await chromium.launch({ headless: true, args: ["--no-sandbox", "--disable-dev-shm-usage"] });
  try {
    if (phase === "upload") await uploadAndRevise(browser);
    else if (phase === "restart-search") await searchAfterRestart(browser);
    else if (phase === "dependency-message") await checkDependencyMessage(browser);
    else throw new Error(`Unknown browser phase ${phase}`);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
