const assert = require("node:assert/strict");
const fs = require("node:fs");

const playwrightModule = process.env.CLIPNEST_PLAYWRIGHT_MODULE || "playwright";
let chromium;
try {
  ({ chromium } = require(playwrightModule));
} catch (error) {
  throw new Error(
    `Cannot load Playwright module '${playwrightModule}'. Install project dev dependencies or set CLIPNEST_PLAYWRIGHT_MODULE.`,
    { cause: error },
  );
}

const [phase, baseUrl, imagePath, screenshotPath, title, clipIdArg, ocrJsonPath, searchTerm] =
  process.argv.slice(2);
const clipId = clipIdArg ? Number(clipIdArg) : null;

async function openPage(browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  page.setDefaultTimeout(60000);
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#imageFile").waitFor();
  return { context, page };
}

async function uploadAndRecognize(browser) {
  const { context, page } = await openPage(browser);
  try {
    await page.locator("#imageFile").setInputFiles(imagePath);
    await page.locator("#imageTitle").fill(title);
    const uploadResponsePromise = page.waitForResponse((response) =>
      response.url().endsWith("/api/clips/images") &&
      response.request().method() === "POST",
    );
    await page.locator('#imageUploadForm button[type="submit"]').click();
    const uploadResponse = await uploadResponsePromise;
    assert.equal(uploadResponse.status(), 201, "image upload should succeed");
    const uploadedClip = await uploadResponse.json();
    const uploadedClipId = Number(uploadedClip.id);
    assert.ok(uploadedClipId > 0, "upload should return a clip id");

    await page.locator("#detailDialog[open]").waitFor();
    const preview = page.locator("#imagePreview");
    await preview.evaluate((image) => image.decode());
    const previewSource = await preview.getAttribute("src");
    assert.match(previewSource, new RegExp(`/api/clips/${uploadedClipId}/image$`));
    const libraryCard = page.locator(
      `article.clip-card button.clip-title[data-id="${uploadedClipId}"]`,
    ).locator("xpath=ancestor::article");
    await libraryCard.waitFor();
    const libraryPreview = libraryCard.locator("img.image-result-preview");
    await libraryPreview.evaluate((image) => image.decode());
    const originalImage = await page.request.get(`${baseUrl}${previewSource}`);
    assert.equal(originalImage.status(), 200, "uploaded image should be retrievable");
    assert.deepEqual(
      await originalImage.body(),
      fs.readFileSync(imagePath),
      "the server should preserve the downloaded source image bytes",
    );

    const recognitionResponsePromise = page.waitForResponse((response) =>
      response.url().endsWith(`/api/clips/${uploadedClipId}/recognize`) &&
      response.request().method() === "POST",
    );
    await page.locator("#recognizeImageText").click();
    const recognitionResponse = await recognitionResponsePromise;
    assert.equal(recognitionResponse.status(), 200, "local OCR should succeed");
    const recognized = await recognitionResponse.json();
    const rawText = String(recognized.raw_ocr_text || "");
    assert.ok(rawText.trim(), "the real image should yield OCR text");
    assert.equal(await page.locator("#rawImageText").inputValue(), rawText);
    assert.equal(
      await page.locator("#correctedImageText").inputValue(),
      "",
      "raw OCR should remain separate from corrected searchable text",
    );

    const imageTextResponse = await page.request.get(
      `${baseUrl}/api/clips/${uploadedClipId}/image-text`,
    );
    assert.equal(imageTextResponse.status(), 200);
    const imageText = await imageTextResponse.json();
    assert.equal(imageText.raw_ocr_text, rawText);
    assert.equal(imageText.corrected_ocr_text, "");
    return {
      phase: "upload-and-local-ocr",
      clip_id: uploadedClipId,
      title,
      mime_type: uploadedClip.mime_type,
      chromium_version: browser.version(),
      image_dimensions: await preview.evaluate(
        (image) => `${image.naturalWidth}x${image.naturalHeight}`,
      ),
      raw_ocr_text: rawText,
      corrected_text_empty_before_save: true,
      uploaded_image_bytes_preserved: true,
    };
  } finally {
    await context.close();
  }
}

async function saveTextAndSearch(browser) {
  assert.ok(clipId, "save phase requires a clip id");
  const { raw_ocr_text: rawText } = JSON.parse(fs.readFileSync(ocrJsonPath, "utf8"));
  assert.ok(rawText.trim(), "save phase requires non-empty OCR text");
  assert.ok(searchTerm, "save phase requires an OCR-derived search term");
  const { context, page } = await openPage(browser);
  try {
    const titleCard = page.locator(
      `article.clip-card button.clip-title[data-id="${clipId}"]`,
    );
    await titleCard.waitFor();
    await titleCard.click();
    await page.locator("#detailDialog[open]").waitFor();
    assert.equal(await page.locator("#rawImageText").inputValue(), rawText);
    assert.equal(await page.locator("#correctedImageText").inputValue(), "");

    await page.locator("#correctedImageText").fill(rawText);
    const saveResponsePromise = page.waitForResponse((response) =>
      response.url().endsWith(`/api/clips/${clipId}/image-text`) &&
      response.request().method() === "PUT",
    );
    await page.locator("#saveImageText").click();
    const saveResponse = await saveResponsePromise;
    assert.equal(saveResponse.status(), 200, "saving corrected OCR should succeed");
    const savedText = await saveResponse.json();
    assert.equal(savedText.raw_ocr_text, rawText);
    assert.equal(savedText.corrected_ocr_text, rawText);
    await page.locator("#imageTextStatus").getByText("修订文字已保存", { exact: false }).waitFor();

    await page.locator("#queryFilter").fill(searchTerm);
    await page.locator("#filterForm").evaluate((form) => form.requestSubmit());
    const result = page.locator("article.clip-card").filter({
      has: page.locator(`button[data-id="${clipId}"]`),
    });
    await result.waitFor();
    const match = result.locator(".image-summary mark");
    await match.waitFor();
    assert.equal(await match.innerText(), searchTerm);
    return {
      phase: "save-corrected-text-and-ui-search",
      clip_id: clipId,
      search_term: searchTerm,
      saved_corrected_text_equals_actual_ocr: true,
      image_text_search_hit: true,
    };
  } finally {
    await context.close();
  }
}

async function searchAfterRestart(browser) {
  assert.ok(clipId, "restart phase requires a clip id");
  assert.ok(searchTerm, "restart phase requires an OCR-derived search term");
  const { raw_ocr_text: rawText } = JSON.parse(fs.readFileSync(ocrJsonPath, "utf8"));
  const { context, page } = await openPage(browser);
  try {
    await page.locator("#queryFilter").fill(searchTerm);
    await page.locator("#filterForm").evaluate((form) => form.requestSubmit());
    const result = page.locator("article.clip-card").filter({
      has: page.locator(`button[data-id="${clipId}"]`),
    });
    await result.waitFor();
    assert.equal(await page.locator("article.clip-card").count(), 1);
    const match = result.locator(".image-summary mark");
    await match.waitFor();
    assert.equal(await match.innerText(), searchTerm);

    const resultPreview = result.locator("img.image-result-preview");
    await resultPreview.evaluate((image) => image.decode());
    assert.ok(
      await resultPreview.evaluate(
        (image) => image.naturalWidth > 0 && image.naturalHeight > 0,
      ),
    );

    await result.locator("button.image-result-open").click();
    await page.locator("#detailDialog[open]").waitFor();
    assert.equal(await page.locator("#rawImageText").inputValue(), rawText);
    assert.equal(await page.locator("#correctedImageText").inputValue(), rawText);
    const detailPreview = page.locator("#imagePreview");
    await detailPreview.evaluate((image) => image.decode());
    const imageStatus = await page.request.get(
      `${baseUrl}/api/clips/${clipId}/image`,
    );
    assert.equal(imageStatus.status(), 200);
    assert.deepEqual(
      await imageStatus.body(),
      fs.readFileSync(imagePath),
      "the original image should remain intact after server restart",
    );
    await page.screenshot({ path: screenshotPath, fullPage: true });
    return {
      phase: "restart-search-and-detail-persistence",
      clip_id: clipId,
      search_term: searchTerm,
      search_result_count: await page.locator("article.clip-card").count(),
      highlighted_search_term: await match.innerText(),
      chromium_version: browser.version(),
      raw_and_corrected_text_persisted: true,
      original_image_persisted: true,
      screenshot_path: screenshotPath,
    };
  } finally {
    await context.close();
  }
}

(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  try {
    let result;
    if (phase === "upload-ocr") result = await uploadAndRecognize(browser);
    else if (phase === "save-and-search") result = await saveTextAndSearch(browser);
    else if (phase === "restart-search-detail") result = await searchAfterRestart(browser);
    else throw new Error(`Unknown browser phase: ${phase}`);
    console.log(JSON.stringify(result));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
