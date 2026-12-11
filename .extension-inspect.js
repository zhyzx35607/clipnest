const { chromium } = require('playwright');

(async () => {
  const extensionDir = `${process.cwd()}/src/clipnest/browser_extension`;
  const context = await chromium.launchPersistentContext(`${process.cwd()}/.extension-inspect-profile-2`, {
    timeout: 60000,
    headless: false,
    args: ['--no-sandbox', `--disable-extensions-except=${extensionDir}`, `--load-extension=${extensionDir}`],
  });
  try {
    const page = await context.newPage();
    await page.goto('http://127.0.0.1:8000/');
    await page.waitForTimeout(2000);
    console.log('pages', context.pages().map(p => p.url()));
    const { execFileSync } = require('node:child_process');
    console.log('windows', execFileSync('xdotool', ['search', '--onlyvisible', '--name', '']).toString());
    console.log('tree', execFileSync('xwininfo', ['-root', '-tree']).toString());
    execFileSync('ffmpeg', ['-y', '-f', 'x11grab', '-video_size', '1280x1024', '-i', process.env.DISPLAY, '-frames:v', '1', `${process.cwd()}/.extension-inspect.png`], {stdio:'ignore'});
    await page.waitForTimeout(30000);
  } finally {
    await context.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
