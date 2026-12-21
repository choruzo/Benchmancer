// Exercise the generated file with a local browser. No inference or telemetry access.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch(process.env.CHROME
    ? { executablePath: process.env.CHROME } : { channel: "chrome" });
  try {
    const file = path.resolve(process.argv[2]);
    const page = await browser.newPage({ offline: true });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    async function checkLayout() {
      const expected = await page.locator("#model option").count() - 1;
      assert.ok(expected > 0);
      assert.equal(await page.locator("#records tr").count(), expected * 100);
      for (const width of [320, 390, 768, 1024, 1440]) {
        await page.setViewportSize({ width, height: 850 });
        await page.waitForFunction(() => {
          const columns = matchMedia("(max-width:760px)").matches ? 2 : 4;
          return document.querySelectorAll("#readable table").length ===
            Math.ceil((document.querySelector("#model").options.length - 1) * 2 / columns);
        });
        assert.equal(await page.locator("#readable .total td").count(), expected * 2);
        const overflow = await page.evaluate(() => Array.from(
          document.querySelectorAll("body,main,section,table,th,td,#readable")
        ).filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.tagName));
        assert.deepEqual(overflow, [], "overflow at " + width + "px: " + overflow);
      }
    }
    if (fs.statSync(file).isDirectory()) {
      const files = fs.readdirSync(file);
      assert.ok(files.includes("index.html"));
      for (const filename of files) {
        assert.match(filename, /^(index|grupo-\d+)\.html$/);
        await page.goto(pathToFileURL(path.join(file, filename)).href);
        await checkLayout();
        assert.equal(await page.locator("#batch option").count(), files.length);
        assert.equal(await page.locator("#batch").inputValue(), filename);
      }
      assert.deepEqual(errors, []);
      return;
    }
    await page.goto(pathToFileURL(file).href);
    await checkLayout();
    const capture = async () => {
      const ready = page.waitForEvent("download");
      await page.click("#download");
      const download = await ready;
      const dest = path.join(path.dirname(file), download.suggestedFilename());
      await download.saveAs(dest);
      const png = fs.readFileSync(dest);
      assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
      assert.ok(png.readUInt32BE(16) > 1000 && png.length > 20000);
      return png;
    };
    assert.equal(await page.locator("#records tr").count(), 200);
    assert.match(await page.locator("#readable").textContent(), /IQ3_XXS.*DMix-Q2_K/);
    const combined = await capture();
    await page.selectOption("#model", "1");
    await page.click("#theme");
    assert.equal(await page.locator("#records tr").count(), 100);
    assert.doesNotMatch(await page.locator("#readable").textContent(), /IQ3_XXS/);
    const single = await capture();
    assert.ok(combined.readUInt32BE(16) > single.readUInt32BE(16));
    await page.selectOption("#effort", "high");
    await page.selectOption("#family", "planning");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForSelector("#readable", { state: "visible" });
    assert.equal(await page.locator("#records tr").count(), 5);
    assert.equal(await page.evaluate(() => document.body.scrollWidth), 390);
    await page.fill("#search", "plan-slices");
    assert.equal(await page.locator("#records tr").count(), 1);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})();
