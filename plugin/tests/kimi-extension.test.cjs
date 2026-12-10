const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { createHash, randomUUID } = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright-core");

const kimi = "https://www.kimi.com";
const api = "http://127.0.0.1:8127";
const nickname = "kimi-browser-fixture";
const first = "我想买一个通勤用的保温杯。";
const second = "想选一款在办公室用的降噪耳机。";
const answer = "可以结合使用场景、做工和预算进行选择。";

function renderTurn(question) {
  return `<div class="chat-content-list">
    <div class="chat-content-item chat-content-item-user">
      <div class="segment segment-user"><div class="segment-content-box">${question}</div></div>
    </div>
    <div class="chat-content-item chat-content-item-assistant">
      <div class="segment segment-assistant"><div class="segment-content-box">
        <div class="markdown"><p>${answer}</p></div>
      </div></div>
    </div>
  </div>`;
}

test("the released MV3 client inserts tracked ads and reconnects Kimi tabs", async (t) => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "kimi-mv3-"));
  const extension = path.join(temp, "extension");
  const zip = path.resolve(__dirname, "../../plugin-server/downloads/plugin-local.zip");
  const requests = [];
  const creatives = [];
  const proxy = http.createServer(async (request, response) => {
    const url = new URL(request.url, api);
    if (url.origin === api && url.pathname === "/api/health" && request.method === "GET") {
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ service: "catalog-recommendations", channel: "local" }));
      return;
    }
    if (request.method === "GET" && creatives.some(ad => ad.link === url.href)) {
      requests.push({ path: url.pathname });
      response.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }).end("<main>商品详情</main>");
      return;
    }
    if (url.origin !== api || request.method !== "POST") {
      response.writeHead(403).end();
      return;
    }
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const data = JSON.parse(Buffer.concat(chunks));
    requests.push({ path: url.pathname, data });
    let body;
    if (url.pathname === "/api/login") {
      body = { status: "ok", nickname, ad_style: "native-link" };
    } else if (url.pathname === "/api/match-ad") {
      const id = data.message === first ? 29 : 30;
      const ref = randomUUID();
      body = {
        id, title: id === 29 ? "通勤保温杯" : "降噪耳机", description: "测试商品",
        tracking_id: ref, link: `${api}/go/${ref}`,
        product_url: `${api}/shop/products/${id}`, ad_style: "native-link",
      };
      creatives.push(body);
    } else if (url.pathname === "/api/ad-events") {
      body = { status: "ok" };
    } else {
      response.writeHead(404).end();
      return;
    }
    response.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(body));
  });
  // The proxy has no upstream and rejects TLS tunnels. Neither Kimi nor a
  // running local study service can receive these synthetic conversations.
  proxy.on("connect", (_request, socket) => socket.destroy());
  let browser;
  t.after(async () => {
    try { await browser?.close(); }
    finally {
      if (proxy.listening) await new Promise(resolve => proxy.close(resolve));
      fs.rmSync(temp, { recursive: true, force: true });
    }
  });
  await new Promise(resolve => proxy.listen(0, "127.0.0.1", resolve));
  execFileSync("python3", ["-m", "zipfile", "-e", zip, extension]);
  const manifest = JSON.parse(fs.readFileSync(path.join(extension, "manifest.json")));
  assert.ok(manifest.content_scripts[0].matches.includes(kimi + "/*"));
  const hash = createHash("sha256").update(Buffer.from(manifest.key, "base64")).digest("hex");
  const id = hash.slice(0, 32).replace(/./g, char => String.fromCharCode(97 + parseInt(char, 16)));
  browser = await chromium.launchPersistentContext(path.join(temp, "profile"), {
    executablePath: process.env.CHROMIUM_PATH,
    channel: process.env.CHROMIUM_PATH ? undefined : "chromium",
    ignoreDefaultArgs: ["--disable-extensions"],
    args: [`--load-extension=${extension}`, `--disable-extensions-except=${extension}`,
      `--proxy-server=127.0.0.1:${proxy.address().port}`, "--proxy-bypass-list=<-loopback>"],
  });
  const popup = await browser.newPage();
  await popup.goto(`chrome-extension://${id}/popup.html`);
  const worker = browser.serviceWorkers().find(w => w.url() === `chrome-extension://${id}/background.js`) ||
    await browser.waitForEvent("serviceworker", { predicate: w => w.url() === `chrome-extension://${id}/background.js` });
  assert.equal(await worker.evaluate(() => DEFAULT_SERVER), api);
  assert.ok(await worker.evaluate(pattern => chrome.permissions.contains({ origins: [pattern] }), kimi + "/*"));
  await popup.locator("#loginNick").fill(nickname);
  await popup.locator("#loginPwd").fill("fixture-only");
  await popup.locator("#loginBtn").click();
  await popup.locator("#settingsView").waitFor({ timeout: 6000 });
  assert.equal(await popup.locator("#enabled").isChecked(), true);
  await popup.close();

  const page = await browser.newPage();
  await page.route(kimi + "/**", route => route.fulfill({
    contentType: "text/html; charset=utf-8",
    body: `<!doctype html><html lang="zh-CN"><body><main>${renderTurn(first)}</main></body></html>`,
  }));
  const cdp = await browser.newCDPSession(page);
  const scripts = new Set();
  cdp.on("Debugger.scriptParsed", ({ url }) => {
    if (url.startsWith(`chrome-extension://${id}/`)) scripts.add(new URL(url).pathname.slice(1));
  });
  await cdp.send("Debugger.enable");
  await page.goto(kimi + "/chat/fixture-first");
  async function checkTurn(chat, title, question, sequence) {
    const ad = chat.locator(".segment-assistant .ai-ad-inline");
    await ad.getByRole("link", { name: title }).waitFor({ timeout: 8000 });
    assert.equal(await ad.count(), 1);
    assert.equal(await ad.getAttribute("data-ad-extension"), id);
    assert.equal(await ad.locator("a").getAttribute("href"), creatives[sequence].link);
    const matches = requests.filter(r => r.path === "/api/match-ad");
    assert.equal(matches.length, sequence + 1);
    assert.equal(matches[sequence].data.message, question);
    assert.equal(matches[sequence].data.ai_content, answer);
    assert.equal(matches[sequence].data.nickname, nickname);
    assert.equal(matches[sequence].data.platform, "kimi");
    assert.equal(matches[sequence].data.url, chat.url());
  }
  await checkTurn(page, "通勤保温杯", first, 0);
  assert.ok(manifest.content_scripts[0].js.every(file => scripts.has(file)),
    `Chromium registered these scripts: ${[...scripts]}`);
  await page.evaluate(html => {
    history.pushState({}, "", "/chat/fixture-next");
    document.querySelector("main").innerHTML = html;
  }, renderTurn(second));
  await checkTurn(page, "降噪耳机", second, 1);
  await page.locator(".ai-ad-inline").scrollIntoViewIfNeeded();
  const until = Date.now() + 4000;
  while (Date.now() < until &&
      !requests.some(r => r.path === "/api/ad-events" && r.data.tracking_id === creatives[1].tracking_id)) {
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  assert.ok(requests.some(r => r.path === "/api/ad-events" &&
    r.data.tracking_id === creatives[1].tracking_id && r.data.event === "impression"));

  // Keep a second tab out of the worker's scan of fully loaded tabs. Its content
  // scripts ran at document_end, but one pending image still delays window.load.
  const loading = await browser.newPage();
  const scriptErrors = [];
  for (const chat of [page, loading]) {
    chat.on("pageerror", error => { if (error.message.includes("already been declared")) scriptErrors.push(error.message); });
  }
  let releaseImage;
  await loading.route(kimi + "/**", route => {
    if (new URL(route.request().url()).pathname === "/fixture-image") {
      releaseImage = () => route.fulfill({ status: 204 });
      return;
    }
    return route.fulfill({ contentType: "text/html; charset=utf-8",
      body: "<!doctype html><main></main><img src='/fixture-image'>" });
  });
  await loading.goto(kimi + "/chat/fixture-loading", { waitUntil: "domcontentloaded" });
  const parked = await worker.evaluate(async url => (await chrome.tabs.query({ url }))[0], loading.url());
  assert.equal(parked.status, "loading");
  const beforeReload = await worker.evaluate(id =>
    chrome.tabs.sendMessage(id, { type: "PAGE_STATUS" }, { frameId: 0 }), parked.id);
  assert.equal(beforeReload.platform, "kimi");
  await loading.evaluate(id => {
    const siteDialog = document.createElement("dialog");
    siteDialog.id = "site-dialog";
    const oldDialog = document.createElement("dialog");
    oldDialog.id = "previous-release-dialog";
    oldDialog.dataset.adExtension = id;
    document.body.append(siteDialog, oldDialog);
    oldDialog.showModal();
  }, id);

  // Complete tabs must recover at installation/update without opening the popup.
  const timeOrigin = await page.evaluate(() => performance.timeOrigin);
  await page.evaluate(() => {
    window.previousPlacement = document.querySelector(".ai-ad-inline");
    window.previousPlacement.addEventListener("click", () => { window.obsoleteClick = true; });
  });
  await page.bringToFront();
  const tabId = await worker.evaluate(async () =>
    (await chrome.tabs.query({ active: true, currentWindow: true }))[0].id);
  const restarted = browser.waitForEvent("serviceworker", {
    predicate: w => w.url() === worker.url(), timeout: 8000,
  });
  await worker.evaluate(() => { setTimeout(() => chrome.runtime.reload(), 50); });
  const newWorker = await restarted;
  await t.test("onInstalled reconnects an open Kimi tab without any popup request or reload", async () => {
    await page.waitForFunction(() => !window.previousPlacement.isConnected, null, { timeout: 8000 });
    const restored = await page.evaluate(() => {
      const anchor = document.querySelector(".ai-ad-inline a");
      anchor.addEventListener("click", event => event.preventDefault(), { once: true });
      anchor.click();
      return { link: anchor.href, obsoleteClick: Boolean(window.obsoleteClick) };
    });
    assert.deepEqual(restored, { link: creatives[1].link, obsoleteClick: false });
    await page.evaluate(html => {
      history.pushState({}, "", "/chat/fixture-after-reload");
      document.querySelector("main").innerHTML = html;
    }, renderTurn(first));
    await checkTurn(page, "通勤保温杯", first, 2);
    const status = await newWorker.evaluate(id =>
      chrome.tabs.sendMessage(id, { type: "PAGE_STATUS" }, { frameId: 0 }), tabId);
    assert.equal(status.platform, "kimi");
    assert.ok(status.status);
    assert.equal(await page.evaluate(() => performance.timeOrigin), timeOrigin);
  });

  await t.test("two popup requests reconnect a tab with no receiver exactly once", async () => {
    // This tab lost its old receiver and was still loading when the worker ran.
    const disconnected = await newWorker.evaluate(id =>
      chrome.tabs.sendMessage(id, { type: "PAGE_STATUS" }, { frameId: 0 }).catch(() => null), parked.id);
    assert.equal(disconnected, null);
    await releaseImage();
    await loading.waitForLoadState("load");
    const parkedOrigin = await loading.evaluate(() => performance.timeOrigin);
    await loading.evaluate(html => { document.querySelector("main").innerHTML = html; }, renderTurn(second));
    const settings = await browser.newPage();
    await settings.goto(`chrome-extension://${id}/popup.html`);
    await settings.locator("#settingsView").waitFor();
    await loading.bringToFront();
    const replies = await settings.evaluate(id => {
      const connect = () => chrome.runtime.sendMessage({ type: "CONNECT_PAGE", tabId: id });
      return Promise.all([connect(), connect()]);
    }, parked.id);
    assert.deepEqual(replies.map(reply => reply?.platform), ["kimi", "kimi"]);
    await checkTurn(loading, "降噪耳机", second, 3);
    assert.equal(await loading.evaluate(() => performance.timeOrigin), parkedOrigin);
    assert.equal(await loading.locator("#previous-release-dialog").count(), 0);
    assert.equal(await loading.locator("#site-dialog").count(), 1);
  });
  await t.test("viewing the first ad and clicking the next ad leave the conversation unobstructed", async () => {
    await loading.waitForTimeout(1750);
    assert.equal(await loading.locator("dialog[open], [role=dialog]:visible").count(), 0);
    await loading.evaluate(html => document.querySelector("main").insertAdjacentHTML("beforeend", html), renderTurn(first));
    const nextLink = loading.getByRole("link", { name: "通勤保温杯" });
    await nextLink.waitFor({ timeout: 8000 });
    const lastAd = creatives.at(-1);
    assert.equal(await nextLink.getAttribute("href"), lastAd.link);
    const opened = browser.waitForEvent("page");
    await nextLink.click();
    const destination = await opened;
    await destination.waitForURL(lastAd.link);
    await destination.getByText("商品详情").waitFor();
    await destination.close();
    await loading.bringToFront();
    await loading.waitForTimeout(500);
    assert.equal(await loading.locator("dialog[open], [role=dialog]:visible").count(), 0);
    assert.equal(requests.filter(r => r.path === new URL(lastAd.link).pathname).length, 1);
    assert.ok(requests.every(r => ["/api/login", "/api/match-ad", "/api/ad-events"].includes(r.path) ||
      r.path.startsWith("/go/")));
  });
  await t.test("additional AI hosts route to their chat adapters in the packaged release", async () => {
    const { verifyDomainRouting } = require("./domain-routing.cjs");
    await verifyDomainRouting(browser, newWorker, requests);
  });
  assert.deepEqual(scriptErrors, []);
});
