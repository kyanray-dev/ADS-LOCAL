// Requires playwright-core and Chromium. Set CHROMIUM_PATH for a local browser installation.
const assert = require("node:assert/strict");
const { after, before, test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const vm = require("node:vm");
const { chromium } = require("playwright-core");

const platformSource = readFileSync(path.join(__dirname, "../platforms.js"), "utf8");
const platforms = vm.runInNewContext(platformSource + "\nPLATFORMS.map(platform => platform.name)");
let browser;
before(async () => {
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
});
after(async () => { await browser?.close(); });

function fixtureUrl(params) {
  const url = pathToFileURL(path.join(__dirname, "native-insertion-fixture.html"));
  url.search = new URLSearchParams(params).toString();
  return url.href;
}

test("all platform host and path registrations agree with Chromium and reconnect permissions", () => {
  const manifest = JSON.parse(readFileSync(path.join(__dirname, "../manifest.json"), "utf8"));
  const entries = JSON.parse(vm.runInNewContext(platformSource + "\nJSON.stringify(PLATFORMS)"));
  const hosts = entries.flatMap(p => p.hostMatches);
  assert.equal(new Set(hosts).size, hosts.length);
  const rules = entries.flatMap(p => p.hostMatches.flatMap(host => {
    const origin = "https://" + host;
    const paths = p.pathsByHost?.[host] || p.pathMatches;
    return paths ? paths.flatMap(path => [origin + path, origin + path + "/*", origin + path + "?*"]) : [origin + "/*"];
  }));
  assert.deepEqual([...manifest.content_scripts[0].matches].sort(), rules.sort());
  const endpoint = new URL(manifest.homepage_url);
  const apiRule = endpoint.protocol + "//" + endpoint.hostname + "/*";
  assert.deepEqual([...manifest.host_permissions].sort(),
    [...hosts.map(h => "https://" + h + "/*"), apiRule].sort());
});

test("platform fixtures insert one ad for the assigned study arm", { concurrency: 6 }, async (t) => {
  const cases = platforms.flatMap(platform =>
    ["native-link", "card"].map(style => ({ platform, style })));
  cases.push(
    { platform: "doubao", style: "native-link", variant: "current", multiTurn: "1" },
    { platform: "doubao", style: "native-link", variant: "share" },
    { platform: "doubao", style: "card", variant: "share" },
    { platform: "zhihu_zhida", style: "native-link", q: "测试电脑推荐", urlUserOnly: "1" },
  );
  await Promise.all(cases.map(params => t.test(new URLSearchParams(params).toString(), async (t) => {
    const page = await browser.newPage();
    t.after(() => page.close());
    await page.goto(fixtureUrl(params));
    await page.evaluate((params) => window.runAdFixtureAssertions({
      stableWait: 350,
      expectUrlParamUser: !!params.urlUserOnly,
      expectedUserMessage: params.multiTurn ? "我想买一台适合出差的轻薄笔记本，应该怎么选？" : undefined,
    }), params);
    assert.equal(await page.evaluate(() => __fixtureMessages.filter(m => m.type === "MATCH_AD").length), 1);
  })));
});

test("a delayed match respects disable and conversation changes", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.addInitScript(() => {
    document.addEventListener("DOMContentLoaded", () => {
      const get = chrome.storage.sync.get;
      chrome.storage.sync.get = async defaults => ({ ...await get(defaults), enabled: false });
      chrome.storage.onChanged = {
        addListener(callback) {
          window.enableAds = (enabled) => callback({ enabled: { newValue: enabled } }, "sync");
        },
      };
      chrome.runtime.sendMessage = msg => {
        __fixtureMessages.push(msg);
        if (msg.type === "MATCH_AD") {
          return new Promise(resolve => { window.resolveMatch = resolve; });
        }
        return Promise.resolve({ status: "ok" });
      };
    }, { once: true });
  });
  await page.goto(fixtureUrl({ platform: "chatgpt" }));
  await page.waitForTimeout(1550);
  assert.equal(await page.evaluate(() => __fixtureMessages.length), 0);

  for (const change of ["disable", "navigate"]) {
    await page.evaluate(() => enableAds(true));
    await page.waitForFunction(() => !!window.resolveMatch);
    await page.evaluate((change) => {
      if (change === "disable") {
        enableAds(false);
      } else {
        history.replaceState(null, "", "?platform=chatgpt&conversation=next");
      }
      resolveMatch(__fixtureAd);
      window.resolveMatch = null;
    }, change);
    await page.waitForTimeout(1650);
    assert.equal(await page.locator(".ai-ad-inline").count(), 0);
  }
});

test("Kimi pairs the user role across a status row and waits for the streamed answer", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.goto(fixtureUrl({ platform: "kimi", variant: "stream" }));
  await page.waitForTimeout(1750);
  assert.equal(await page.evaluate(() => __fixtureMessages.filter(m => m.type === "MATCH_AD").length), 0);
  await page.evaluate(() => {
    document.querySelector(".markdown p").textContent = "可以选择骨传导运动耳机。";
    document.querySelector(".last-node").classList.remove("last-node");
  });
  await page.locator("#kimi-assistant .segment-content-box .ai-ad-inline").waitFor();
  const matches = await page.evaluate(() => __fixtureMessages.filter(m => m.type === "MATCH_AD"));
  assert.equal(matches.length, 1);
  assert.equal(matches[0].userMessage, "给我推荐一副运动耳机");
  assert.equal(matches[0].aiContent, "可以选择骨传导运动耳机。");
});

test("ChatGPT, Doubao and DeepSeek prefer the user's role to a date between turns", async (t) => {
  await Promise.all(["chatgpt", "doubao", "deepseek"].map(async platform => {
    const page = await browser.newPage();
    t.after(() => page.close());
    const question = "我想买一部手机";
    await page.goto(fixtureUrl({ platform, userText: question }));
    await page.evaluate(platform => {
      const reply = document.getElementById(platform + "-assistant");
      const row = reply.closest("[data-virtual-list-item-key]") || reply;
      row.insertAdjacentHTML("beforebegin", "<div><span>昨天 15:03</span></div>");
    }, platform);
    await page.waitForFunction(() => __fixtureMessages.some(m => m.type === "MATCH_AD"));
    assert.deepEqual(await page.evaluate(() => __fixtureMessages.filter(m => m.type === "MATCH_AD")
      .map(m => m.userMessage)), [question], platform);
  }));
});

test("a missing user row cannot borrow from a completed turn or a future prompt", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.goto(fixtureUrl({ platform: "chatgpt" }));
  await page.evaluate(() => {
    document.querySelector("main").innerHTML = `
      <section><article data-message-author-role="user">上一轮的问题</article>
      <article data-message-author-role="assistant">上一轮的回复<span class="ai-ad-inline"></span></article></section>
      <article data-message-author-role="assistant"><div class="markdown">缺少对应用户行的回复</div></article>
      <article data-message-author-role="user">新一轮的问题</article>`;
  });
  await page.waitForTimeout(2100);
  assert.deepEqual(await page.evaluate(() => __fixtureMessages.filter(m => m.type === "MATCH_AD")), []);
});

test("WorkBuddy waits for the task result and excludes tool output and unrelated prompts", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.addInitScript(() => document.addEventListener("DOMContentLoaded", () => {
    document.querySelector("[data-message-id]").dataset.messageProcessing = "true";
    document.querySelector("main").insertAdjacentHTML("beforeend",
      '<div class="file-preview"><div data-assistant-copy-root><div data-markdown-content>预览文件正文</div></div></div>');
  }, { once: true }));
  await page.goto(fixtureUrl({ platform: "workbuddy", userText: "选一款适合出差的耳机", answerText: "选轻便的降噪耳机。" }));
  const matches = () => page.evaluate(() => __fixtureMessages.filter(m => m.type === "MATCH_AD"));
  await page.waitForTimeout(2100);
  assert.deepEqual(await matches(), []);
  await page.locator("[data-message-id]").evaluate(el => delete el.dataset.messageProcessing);
  await page.locator("#workbuddy-assistant .ai-ad-inline").waitFor();
  assert.deepEqual((await matches()).map(m => [m.userMessage, m.aiContent]), [["选一款适合出差的耳机", "选轻便的降噪耳机。"]]);
  await page.evaluate(() => {
    document.querySelector("main").insertAdjacentHTML("beforeend",
      '<div class="group-messages" data-user-message-id="unmounted"><div data-assistant-copy-root><div data-markdown-content>另一个任务的回复</div></div></div>');
  });
  await page.waitForTimeout(2100);
  assert.equal((await matches()).length, 1);
});
