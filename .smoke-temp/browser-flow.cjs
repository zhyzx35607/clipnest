const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

const origin = "http://127.0.0.1:18765";
const title = "订单截图冒烟验证";
const correctedOrder = "CN202612110838";

async function run() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext();
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin });
  const page = await context.newPage();
  page.setDefaultTimeout(720000);
  page.on("pageerror", error => console.error("页面异常：", error.message));

  await page.goto(origin, { waitUntil: "domcontentloaded" });
  await page.locator("#imageFile").waitFor();

  if (process.argv[2] === "upload") {
    await page.locator("#imageFile").setInputFiles(path.resolve(".smoke-temp/订单截图.png"));
    await page.locator("#imageTitle").fill(title);
    const uploadResponse = page.waitForResponse(response =>
      response.url().endsWith("/api/clips/images") && response.request().method() === "POST"
    );
    await page.getByRole("button", { name: "保存截图" }).click();
    const upload = await uploadResponse;
    assert.equal(upload.status(), 201, `截图上传状态 ${upload.status()}`);
    await page.locator("#detailDialog[open]").waitFor();
    await page.locator("#imagePreview").evaluate(image => image.decode());
    const recognizeResponse = page.waitForResponse(response =>
      /\/api\/clips\/\d+\/recognize$/.test(response.url()) && response.request().method() === "POST"
    );
    await page.locator("#recognizeImageText").click();
    const recognized = await recognizeResponse;
    assert.equal(recognized.status(), 200, `OCR 状态 ${recognized.status()}`);
    const recognizedText = await recognized.json();
    assert.match(recognizedText.raw_ocr_text, /订单(号|编号)/);
    assert.match(recognizedText.raw_ocr_text, /CN202612110837/);
    assert.match(recognizedText.raw_ocr_text, /杭州市西湖区文三路88号/);
    assert.match(recognizedText.raw_ocr_text, /备注/);

    const textField = page.locator("#correctedImageText");
    const editedText = recognizedText.raw_ocr_text
      .replace("CN202612110837", correctedOrder)
      .replace("isp FAD RRR", "请于周五下午送达");
    assert.notEqual(editedText, recognizedText.raw_ocr_text);
    await textField.fill(editedText);
    const saveResponse = page.waitForResponse(response =>
      /\/api\/clips\/\d+\/image-text$/.test(response.url()) && response.request().method() === "PUT"
    );
    await page.locator("#saveImageText").click();
    const saved = await saveResponse;
    assert.equal(saved.status(), 200, `修订保存状态 ${saved.status()}`);
    const persistedText = await saved.json();
    assert.match(persistedText.raw_ocr_text, /CN202612110837/);
    assert.match(persistedText.raw_ocr_text, /isp FAD RRR/);
    assert.match(persistedText.corrected_ocr_text, new RegExp(correctedOrder));
    assert.match(persistedText.corrected_ocr_text, /请于周五下午送达/);
    await page.screenshot({ path: ".smoke-temp/识别修订页面.png", fullPage: true });
    console.log(JSON.stringify({
      phase: "上传、识别、修订并保存",
      clip_id: (await upload.json()).id,
      raw_ocr_text: persistedText.raw_ocr_text,
      corrected_ocr_text: persistedText.corrected_ocr_text,
      source_image: await page.locator("#imagePreview").getAttribute("src"),
      screenshot: ".smoke-temp/识别修订页面.png"
    }, null, 2));
  } else {
    await page.locator("#queryFilter").fill(correctedOrder);
    await page.locator("#filterForm button[type=submit]").click();
    const result = page.locator("article.clip-card").filter({ hasText: title });
    await result.waitFor();
    assert.equal(await page.locator("article.clip-card").count(), 1);
    await result.locator("button.open-clip").click();
    await page.locator("#detailDialog[open]").waitFor();
    await page.locator("#imagePreview").evaluate(image => image.decode());
    assert.match(await page.locator("#rawImageText").inputValue(), /CN202612110837/);
    assert.match(await page.locator("#correctedImageText").inputValue(), new RegExp(correctedOrder));
    const source = await page.locator("#imagePreview").evaluate(async image => ({
      src: image.currentSrc,
      naturalWidth: image.naturalWidth,
      naturalHeight: image.naturalHeight,
      responseStatus: (await fetch(image.currentSrc)).status
    }));
    assert.ok(source.naturalWidth > 0 && source.naturalHeight > 0);
    assert.equal(source.responseStatus, 200);
    await page.locator("#copyImageText").click();
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    assert.equal(copied, await page.locator("#correctedImageText").inputValue());
    assert.match(copied, new RegExp(correctedOrder));
    await page.screenshot({ path: ".smoke-temp/搜索原图与复制页面.png", fullPage: true });
    console.log(JSON.stringify({
      phase: "重启后按修订文字搜索、打开原图并复制",
      matched_title: await result.locator("button.open-clip").innerText(),
      original_image: source,
      copied_text: copied,
      screenshot: ".smoke-temp/搜索原图与复制页面.png"
    }, null, 2));
  }
  await browser.close();
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
