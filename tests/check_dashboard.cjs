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
        await page.waitForFunction(n =>
          document.querySelectorAll("#scatter circle.point").length === n &&
          document.querySelectorAll("#fails .stack").length === n &&
          document.querySelectorAll("#kpis .kpi").length === 4 &&
          [...document.querySelectorAll(".chart svg")].every(svg =>
            svg.width.baseVal.value === Math.max(260, svg.parentElement.clientWidth)), expected * 2);
        assert.equal(await page.locator("#slope line.slope").count(), expected);
        assert.equal(await page.locator("#dims .card").count(), expected * 2);
        assert.equal(await page.locator('#dims dd[data-dim="strict"]').count(), expected * 2);
        const overflow = await page.evaluate(() => Array.from(
          document.querySelectorAll("body,main,section,.kpi,.chart,.stack,table,th,td,.card,.tax button,.tools")
        ).filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.tagName + "." + el.className));
        assert.deepEqual(overflow, [], "overflow at " + width + "px: " + overflow);
        const clipped = await page.evaluate(() => Array.from(
          document.querySelectorAll("#scatter svg text, #slope svg text")
        ).filter(el => {
          const box = el.getBBox(), svg = el.ownerSVGElement.viewBox.baseVal;
          return box.x < -1 || box.x + box.width > svg.width + 1;
        }).map(el => el.textContent));
        assert.deepEqual(clipped, [], "clipped chart labels at " + width + "px");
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
      assert.ok(png.readUInt32BE(20) > 1000);
      return png;
    };
    assert.equal(await page.locator("#records tr").count(), 200);
    assert.match(await page.locator("#legend").textContent(), /IQ3_XXS.*DMix-Q2_K/);
    // Strict scores stay as published. Unknowns are labelled, never shown as zero.
    assert.deepEqual(await page.locator('#dims dd[data-dim="strict"]').evaluateAll(els => els.map(e => e.firstChild.textContent)),
      ["41/50", "42/50", "39/50", "32/50"]);
    assert.deepEqual(await page.locator('#dims dd[data-dim="semantic"]').evaluateAll(els => els.map(e => e.textContent)),
      ["45/50cobertura 50/50", "48/50cobertura 50/50", "40/49+1 s/d · cobertura 49/50", "32/48+2 s/d · cobertura 48/50"]);
    assert.match(await page.locator("#dims").textContent(), /MTP 3.*MTP off/);
    await page.click('#tax button[data-reason="format_wrapped"]');
    assert.equal(await page.locator("#records tr").count(), 3);
    assert.match(await page.locator("#records").textContent(), /Sem\. ✓ · Formato ✗/);
    await page.selectOption("#reason", "invalid_tool_name");
    assert.equal(await page.locator("#records tr").count(), 2);
    assert.match(await page.locator("#records").textContent(), /Sem\. s\/d/);
    await page.selectOption("#reason", "all");
    assert.equal(await page.locator("#records tr").count(), 200);
    assert.match(await page.locator("#insight").textContent(), /Qwen4 gana 1 tarea.*NemoChonk Nano pierde 7 tareas/);
    const combined = await capture();
    await page.selectOption("#model", "1");
    await page.click("#theme");
    assert.equal(await page.locator("#records tr").count(), 100);
    assert.doesNotMatch(await page.locator("#legend").textContent(), /IQ3_XXS/);
    assert.equal(await page.locator("#scatter circle.point").count(), 2);
    const single = await capture();
    // Four status rows instead of two make the combined report taller.
    assert.ok(combined.readUInt32BE(20) > single.readUInt32BE(20));
    await page.selectOption("#effort", "high");
    await page.selectOption("#family", "planning");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForSelector("#scatter svg", { state: "visible" });
    assert.equal(await page.locator("#slope line.slope").count(), 0);
    assert.match(await page.locator("#insight").textContent(), /un solo nivel/);
    assert.equal(await page.locator('#fams i[title="NemoChonk Nano high: 3/5"]').count(), 1);
    assert.equal(await page.locator("#records tr").count(), 5);
    assert.equal(await page.evaluate(() => document.body.scrollWidth), 390);
    await page.fill("#search", "plan-slices");
    assert.equal(await page.locator("#records tr").count(), 1);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})();
