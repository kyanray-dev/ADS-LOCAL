importScripts("config.js");

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "CONNECT_PAGE" && sender.url?.startsWith(chrome.runtime.getURL("")) && Number.isInteger(msg.tabId)) {
    connectPage(msg.tabId).then(sendResponse);
    return true;
  }
  if (msg.type === "MATCH_AD") {
    matchAd(msg).then(sendResponse);
    return true;
  }
  if (msg.type === "AD_IMPRESSION") {
    reportImpression(msg).then(sendResponse);
    return true;
  }
});

async function postJson(path, payload, timeout) {
  const response = await fetch(`${DEFAULT_SERVER}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    redirect: "error",
    signal: AbortSignal.timeout(timeout),
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function matchAd(msg) {
  try {
    const { enabled, nickname, adStyle } = await chrome.storage.sync.get({
      enabled: true,
      nickname: "",
      adStyle: "native-link",
    });
    if (!enabled || !nickname || (msg.nickname && msg.nickname !== nickname)) return null;
    const ad = await postJson("/api/match-ad", {
      message: msg.userMessage || "",
      ai_content: msg.aiContent || "",
      nickname,
      platform: msg.platform || "",
      url: msg.url || "",
      ad_style: adStyle,
    }, 6000);
    console.info("[AdPlugin]", msg.platform, ad ? "匹配接口已返回候选商品" : "匹配接口返回空结果");
    if (!Number.isSafeInteger(ad?.id) || ad.id <= 0 || !ad.title?.trim() ||
        !/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(ad.tracking_id)) return null;
    const product = new URL(ad.product_url);
    if (product.pathname !== `/shop/products/${ad.id}`) return null;
    const destination = new URL(ad.link, DEFAULT_SERVER);
    if (destination.href !== `${DEFAULT_SERVER}/go/${ad.tracking_id}`) return null;
    return { ...ad, link: destination.href };
  } catch (error) {
    console.warn("[AdPlugin] 广告匹配失败", error.message);
    return { error: "MATCH_UNAVAILABLE" };
  }
}

async function reportImpression(msg) {
  // A retry uses the same match ID. The service counts each impression once.
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      const { enabled, nickname } = await chrome.storage.sync.get({
        enabled: true, nickname: "",
      });
      if (!enabled || !nickname || msg.nickname !== nickname ||
          msg.origin !== DEFAULT_SERVER) return null;
      return await postJson("/api/ad-events", {
        tracking_id: msg.trackingId, event: "impression",
      }, 5000);
    } catch (error) {
      if (attempt === 2) console.warn("[AdPlugin] 广告曝光上报失败", error.message);
    }
  }
  return null;
}

const connecting = new Map();
const contentScript = chrome.runtime.getManifest().content_scripts[0];

async function pageStatus(tabId) {
  try {
    return await chrome.tabs.sendMessage(tabId, { type: "PAGE_STATUS" }, { frameId: 0 });
  } catch {
    return null;
  }
}

async function attachPage(tabId) {
  const existing = await pageStatus(tabId);
  if (existing) return existing;
  const tab = await chrome.tabs.get(tabId);
  if (tab.discarded || !isSupportedTab(tab.url)) return null;
  const target = { tabId, frameIds: [0] };
  await chrome.scripting.executeScript({ target, files: contentScript.js });
  await chrome.scripting.insertCSS({ target, files: contentScript.css });
  const connected = await pageStatus(tabId);
  if (connected) console.info("[AdPlugin]", connected.platform, "已重新连接标签页");
  return connected;
}

function connectPage(tabId) {
  if (!connecting.has(tabId)) {
    connecting.set(tabId, attachPage(tabId).catch(() => null).finally(() => connecting.delete(tabId)));
  }
  return connecting.get(tabId);
}

chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  const openTabs = await chrome.tabs.query({ url: contentScript.matches, status: "complete" });
  await Promise.all(openTabs.map(tab => connectPage(tab.id)));
  if (reason !== "install") return;
  try {
    if (chrome.action.openPopup) {
      await chrome.action.openPopup();
      return;
    }
  } catch {
    // Some Chromium versions cannot open the popup without a user gesture.
  }
  await chrome.action.setBadgeText({ text: "!" });
});
