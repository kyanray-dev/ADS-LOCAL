const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright-core");

const server = path.resolve(__dirname, "../../plugin-server");
const variants = [
  { variant: "local", zip: "plugin-local.zip", directory: "local-extension", origin: "http://127.0.0.1:8127" },
];

test("the local release preserves its extension ID, settings and attribution", async (t) => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "ads-extension-"));
  let context;
  t.after(async () => {
    try { await context?.close(); }
    finally { fs.rmSync(temp, { recursive: true, force: true }); }
  });
  for (const entry of variants) {
    const directory = path.join(temp, entry.directory);
    fs.mkdirSync(directory);
    fs.writeFileSync(path.join(directory, "obsolete.js"), "");
    const zip = path.join(temp, entry.zip);
    execFileSync("python3", [path.join(server, "build_plugin.py"), "--variant", entry.variant, "--output", zip]);
    assert.deepEqual(fs.readFileSync(zip), fs.readFileSync(path.join(server, "downloads", entry.zip)));
    assert.equal(fs.existsSync(path.join(directory, "obsolete.js")), false);
    fs.writeFileSync(path.join(directory, "previous-build.txt"), "previous build");
  }
  const dirs = variants.map(entry => path.join(temp, entry.directory)).join(",");
  context = await chromium.launchPersistentContext(path.join(temp, "profile"), {
    executablePath: process.env.CHROMIUM_PATH,
    channel: process.env.CHROMIUM_PATH ? undefined : "chromium",
    ignoreDefaultArgs: ["--disable-extensions"],
    args: [`--disable-extensions-except=${dirs}`, `--load-extension=${dirs}`],
  });
  const ids = new Set();
  for (const { directory, origin, variant, zip } of variants) {
    const manifest = JSON.parse(fs.readFileSync(path.join(temp, directory, "manifest.json")));
    const hash = createHash("sha256").update(Buffer.from(manifest.key, "base64")).digest("hex");
    const id = hash.slice(0, 32).replace(/./g, char => String.fromCharCode(97 + parseInt(char, 16)));
    ids.add(id);
    const page = await context.newPage();
    await page.goto(`chrome-extension://${id}/popup.html`);
    await page.getByRole("heading", { name: "登录" }).waitFor();
    assert.equal(await page.evaluate(async () => (await fetch("previous-build.txt")).text()), "previous build");
    assert.equal(await page.title(), manifest.name);
    assert.ok(manifest.name.includes(variant === "local" ? "本地版" : "线上版"));
    assert.ok(manifest.host_permissions.includes(`${new URL(origin).protocol}//${new URL(origin).hostname}/*`));
    assert.ok(manifest.host_permissions.includes("https://www.kimi.com/*"));
    assert.ok(!manifest.host_permissions.includes(variant === "local" ? "https://ad.kyan.uno/*" : "http://127.0.0.1/*"));
    const matchesWorker = worker => worker.url() === `chrome-extension://${id}/background.js`;
    const worker = context.serviceWorkers().find(matchesWorker) ||
      await context.waitForEvent("serviceworker", { predicate: matchesWorker });
    assert.equal(await worker.evaluate(() => DEFAULT_SERVER), origin);
    assert.deepEqual(await page.evaluate(() => chrome.storage.sync.get(null)), {});
    const trackingId = "bc145882-9151-46dc-aa20-e6fe5aaa52be";
    await worker.evaluate(async ({ variant, trackingId, origin }) => {
      await chrome.storage.sync.set({ nickname: variant, enabled: true, serverUrl: "https://obsolete.invalid" });
      self.requests = [];
      self.creative = {
        id: 29, title: "帆布托特包", tracking_id: trackingId,
        link: `/go/${trackingId}`,
        product_url: `${variant === "local" ? origin : "https://shop.kyan.uno"}/shop/products/29`,
      };
      self.fetch = async (url, init) => {
        self.requests.push(url);
        return Response.json(url.endsWith("/match-ad") ? self.creative : { status: "ok" });
      };
    }, { variant, trackingId, origin });
    const send = message => page.evaluate(msg => chrome.runtime.sendMessage(msg), message);
    const match = { type: "MATCH_AD", nickname: variant, userMessage: "帆布托特包" };
    assert.equal((await send(match)).link, `${origin}/go/${trackingId}`);
    const impression = { type: "AD_IMPRESSION", origin, nickname: variant, trackingId };
    assert.deepEqual(await send(impression), { status: "ok" });
    assert.equal(await send({ ...impression, origin: "https://obsolete.invalid" }), null);
    assert.deepEqual(await worker.evaluate(() => self.requests), [
      `${origin}/api/match-ad`, `${origin}/api/ad-events`,
    ]);
    for (const link of ["https://obsolete.invalid/product", "/shop/products/29", "/go/other"]) {
      await worker.evaluate(link => { self.creative.link = link; }, link);
      assert.equal(await send(match), null);
    }
    execFileSync("python3", [path.join(server, "build_plugin.py"), "--variant", variant,
      "--output", path.join(temp, zip)]);
    const stopped = worker.waitForEvent("close");
    const restarted = context.waitForEvent("serviceworker", { predicate: matchesWorker });
    await page.evaluate(() => setTimeout(() => chrome.runtime.reload(), 0));
    await Promise.all([stopped, restarted]);
    const updatedPage = await context.newPage();
    await updatedPage.goto(`chrome-extension://${id}/popup.html`);
    await updatedPage.getByText(variant, { exact: true }).waitFor();
    assert.equal(await updatedPage.evaluate(async () => {
      try { return (await fetch("previous-build.txt", { cache: "no-store" })).ok; }
      catch { return false; }
    }), false);
    await updatedPage.close();
  }
  assert.equal(ids.size, variants.length);
});
