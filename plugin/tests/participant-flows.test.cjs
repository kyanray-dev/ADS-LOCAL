// Requires playwright-core and Chromium: CHROMIUM_PATH=/path/to/chrome node --test plugin/tests/participant-flows.test.cjs
const assert = require("node:assert/strict");
const { before, after, test } = require("node:test");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright-core");

const plugin = path.resolve(__dirname, "..");
let browser;
before(async () => {
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
});
after(async () => { await browser?.close(); });

for (const style of ["native-link", "card"]) {
  test(`${style} records one foreground, in-viewport impression for the tracked link`, async (t) => {
    const page = await browser.newPage();
    t.after(() => page.close());
    await page.addInitScript(() => {
      document.addEventListener("DOMContentLoaded", () => {
        document.body.style.paddingTop = "200vh";
      }, { once: true });
    });
    const fixture = pathToFileURL(path.join(__dirname, "native-insertion-fixture.html"));
    fixture.searchParams.set("style", style);
    await page.goto(fixture.href);
    const ad = page.locator(".ai-ad-inline");
    await ad.waitFor();
    const impressions = () => page.evaluate(() =>
      window.__fixtureMessages.filter(message => message.type === "AD_IMPRESSION"));
    await page.waitForTimeout(250);
    assert.deepEqual(await impressions(), []);

    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { value: true, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await ad.scrollIntoViewIfNeeded();
    await page.waitForTimeout(250);
    assert.deepEqual(await impressions(), []);
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.waitForFunction(() => window.__fixtureMessages.some(msg => msg.type === "AD_IMPRESSION"));
    await page.evaluate(() => window.scrollTo(0, 0));
    await ad.scrollIntoViewIfNeeded();
    await page.waitForTimeout(250);
    const link = style === "card" ? ad : ad.locator("a");
    assert.equal(await link.getAttribute("href"), await page.evaluate(() => window.__fixtureAd.link));
    assert.deepEqual(await impressions(), [{
      type: "AD_IMPRESSION", trackingId: await page.evaluate(() => window.__fixtureAd.tracking_id),
      nickname: "fixture-user", origin: "https://study.invalid",
    }]);
  });
}

test("a compact dark card keeps its SKU photo, keyboard focus, and reduced-motion hover", async (t) => {
  const page = await browser.newPage({ viewport: { width: 360, height: 720 }, colorScheme: "dark", reducedMotion: "reduce" });
  t.after(() => page.close());
  await page.addInitScript(() => {
    document.addEventListener("DOMContentLoaded", () => {
      const policy = document.createElement("meta");
      policy.httpEquiv = "Content-Security-Policy";
      policy.content = "img-src 'none'";
      document.head.appendChild(policy);
      document.documentElement.classList.add("dark");
    }, { once: true });
  });
  const fixture = pathToFileURL(path.join(__dirname, "native-insertion-fixture.html"));
  fixture.searchParams.set("style", "card");
  await page.goto(fixture.href);
  const card = page.locator("a.ai-ad-inline");
  const photo = card.locator(".ai-ad-photo canvas");
  await photo.waitFor();
  assert.deepEqual(await photo.evaluate(n => [n.width, n.height]), [16, 12]);
  assert.equal(await card.evaluate(n => getComputedStyle(n).colorScheme), "dark");
  assert.ok(await card.evaluate(n => n.getBoundingClientRect().right <= window.innerWidth));
  const idleBorder = await card.evaluate(n => getComputedStyle(n).borderColor);
  await card.hover();
  assert.notEqual(await card.evaluate(n => getComputedStyle(n).borderColor), idleBorder);
  assert.equal(await photo.evaluate(n => getComputedStyle(n).transform), "none");
  await page.keyboard.press("Tab");
  await card.focus();
  assert.equal(await card.evaluate(n => n.matches(":focus-visible") && getComputedStyle(n).outlineStyle), "solid");
});

test("sign-in preserves disabled ads and a failed settings write rolls back", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.addInitScript(() => {
    window.saved = { enabled: false, serverUrl: "https://old-server.invalid" };
    chrome.runtime = { getManifest: () => ({ name: "本地版", homepage_url: "http://127.0.0.1:8127/" }) };
    chrome.storage = { sync: {
      get: async (defaults) => ({ ...defaults, ...saved }),
      set: async (values) => {
        if (window.failWrite) throw new Error("storage unavailable");
        Object.assign(saved, values);
      },
      remove: async (keys) => keys.forEach(key => delete saved[key]),
    }};
  });
  const requests = [];
  await page.route("http://127.0.0.1:8127/api/*", async (route) => {
    const fields = route.request().postDataJSON();
    requests.push(fields);
    await route.fulfill({ json: { status: "ok", nickname: fields.nickname, ad_style: "card" } });
  });
  await page.goto(pathToFileURL(path.join(plugin, "popup.html")).href);
  await page.locator("#loginNick").fill(" reader ");
  await page.locator("#loginPwd").fill("fixture-value");
  await page.locator("#loginPwd").press("Enter");
  await page.locator("#settingsView").waitFor();
  assert.deepEqual(requests, [{ nickname: "reader", password: "fixture-value" }]);
  assert.equal(await page.locator("#enabled").isChecked(), false);
  assert.equal(await page.locator("#adStyleLabel").textContent(), "独立广告卡片");
  assert.equal(await page.locator("#loginPwd").inputValue(), "");

  await page.evaluate(() => { window.failWrite = true; });
  await page.locator(".switch-slider").click();
  await page.locator("#settingsMsg").waitFor();
  assert.equal(await page.locator("#enabled").isChecked(), false);
  await page.evaluate(() => { window.failWrite = false; });
  await page.locator(".switch-slider").click();
  await page.waitForFunction(() => saved.enabled === true);
  await page.locator("#logoutBtn").click();
  await page.locator("#toRegister").click();
  await page.locator("#regNick").fill("second");
  await page.locator("#regPwd").fill("fixture-value");
  await page.locator("#regGender").selectOption("不愿透露");
  await page.locator("#regAge").selectOption("18-24岁");
  await page.locator("#regEdu").selectOption("本科");
  await page.locator("#regBtn").click();
  assert.equal(requests.length, 1);
  await page.locator("#regOcc").selectOption("学生");
  await page.locator("#regBtn").click();
  await page.locator("#settingsView").waitFor();
  assert.equal(await page.locator("#enabled").isChecked(), true);
  assert.deepEqual(requests[1], {
    nickname: "second", password: "fixture-value", gender: "不愿透露",
    age_range: "18-24岁", education: "本科", occupation: "学生",
  });
});
