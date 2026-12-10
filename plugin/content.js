(function () {
  "use strict";

  const AD_CLASS = "ai-ad-inline";
  const LOG = "[AdPlugin]";
  const COMPLETE_DELAY = 500;
  const INITIAL_SCAN_DELAY = 800;
  const MAX_WAIT = 45000;
  const MIN_RESPONSE_CHARS = 2;
  const MAX_AI_CONTENT_CHARS = 2000;
  const DEFAULT_AD_STYLE = "native-link";
  const AD_STYLE_CARD = "card";
  const AD_STYLE_NATIVE_LINK = "native-link";
  const NATIVE_AD_CLASS = "ai-ad-native-link";
  const DOCUMENT_POSITION_FOLLOWING = 4;
  const observers = new Map();
  let impressionObserver;
  const settingsDefaults = { enabled: true, nickname: "", adStyle: DEFAULT_AD_STYLE };
  let settings;
  let session;
  let scanTimer;
  let reconcileTimer;
  const USER_FALLBACK_SELECTOR = [
    "article",
    "section",
    "div",
    "p",
    "span",
    "pre",
    "blockquote",
    "cib-message",
    "cib-chat-turn",
    "[class]",
    "[data-role]",
    "[data-testid]",
    "[data-message-author-role]",
  ].join(", ");
  const USER_TEXT_REJECTS = new Set([
    "复制",
    "编辑",
    "分享",
    "删除",
    "更多",
    "点赞",
    "点踩",
    "重新生成",
    "继续生成",
    "停止生成",
    "展开",
    "收起",
    "广告",
  ]);
  const TOOL_STATUS_PATTERNS = [
    /^已(?:为你)?(?:读取|阅读|查看|检索|搜索|浏览)了?\s*\d+\s*个(?:网页|网站|页面|结果|来源|资料|文档|文件)\s*[。.!！,，]?$/,
    /^(?:读取|阅读|查看|检索|搜索|浏览)了?\s*\d+\s*个(?:网页|网站|页面|结果|来源|资料|文档|文件)\s*[。.!！,，]?$/,
    /^正在(?:搜索|检索|读取|阅读|查看|浏览)(?:网页|网站|页面|结果|来源|资料|文档|文件|互联网|网络|Web).{0,30}$/,
    /^(?:搜索|检索|读取|阅读|查看|浏览)(?:网页|网站|页面|结果|来源|资料|文档|文件|互联网|网络|Web)?中.{0,30}$/,
  ];
  const PAGE_CHROME_SELECTORS = [
    `.${AD_CLASS}`,
    "button",
    "textarea",
    "input",
    "select",
    "[contenteditable='true']",
    "[role='button']",
    "[role='banner']",
    "[role='navigation']",
    "nav",
    "aside",
    "header",
    "footer",
    ".sidebar",
    // Yuanbao marks the whole message when its action toolbar is visible.
    "[class*='toolbar' i]:not(.agent-chat__list__item--toolbar-show)",
  ];

  function findPlatform() {
    const testPlatformName = window.__AD_PLUGIN_TEST_PLATFORM__;
    if (testPlatformName) {
      return PLATFORMS.find((p) => p.name === testPlatformName);
    }

    const host = window.location.hostname;
    return PLATFORMS.find((p) => {
      const matches = p.hostMatches || (p.hostMatch ? [p.hostMatch] : []);
      const hostMatched = matches.some(
        (match) => host === match
      );
      if (!hostMatched) return false;

      const pathMatches = p.pathsByHost?.[host] || p.pathMatches || [];
      if (!pathMatches.length) return true;

      const path = window.location.pathname || "/";
      return pathMatches.some((match) => {
        if (match instanceof RegExp) return match.test(path);
        return path === match || path.startsWith(match + "/");
      });
    });
  }

  const platform = findPlatform();
  if (!platform) return;
  if (globalThis.__adPluginRuntime === globalThis.chrome?.runtime && globalThis.__adPluginRuntime) return;
  globalThis.__adPluginRuntime = globalThis.chrome?.runtime;
  let pageStatus = "正在启动";
  function setPageStatus(status) {
    if (pageStatus === status) return;
    pageStatus = status;
    console.info(LOG, platform.name, status);
  }
  globalThis.chrome?.runtime?.onMessage?.addListener((message, sender, respond) => {
    if (message.type === "PAGE_STATUS") respond({ platform: platform.name, status: pageStatus });
  });
  const assistantTurns = platform.responseTurnSelector ? [platform.responseTurnSelector] : [];
  const userTurns = platform.userTurnSelector ? [platform.userTurnSelector] : [];

  function normalizeText(text) {
    return (text || "").replace(/\s+/g, " ").trim();
  }

  function getConversationKey() {
    const url = new window.URL(location.href);
    const transientParams = new Set([
      "chat_enter_method",
      "from",
      "source",
      "spm",
    ]);

    const routeHash = /^#!?\//.test(url.hash) ? url.hash : "";
    for (const key of Array.from(url.searchParams.keys())) {
      if (transientParams.has(key) || key.startsWith("utm_")) {
        url.searchParams.delete(key);
      }
    }

    return `${url.origin}${url.pathname}${url.search}${routeHash}`;
  }

  function getText(el) {
    return normalizeText(el?.innerText || el?.textContent || "");
  }

  function getUrlParamText(names = []) {
    const params = new URLSearchParams(window.location.search || "");
    for (const name of names) {
      const value = normalizeText(params.get(name));
      if (value) return value;
    }
    return "";
  }

  // Selectors cannot cross shadow boundaries. Discover roots once and reuse them
  // across the platform's selectors, including queries scoped to a single turn.
  function* queryRoots(root) {
    yield root;
    for (const observed of observers.keys()) {
      if (!observed.host || observed === root) continue;
      for (let host = observed.host; host; host = host.getRootNode().host) {
        if (root.contains(host)) {
          yield observed;
          break;
        }
      }
    }
  }

  function queryAll(selector, root = document) {
    const out = [];
    for (const currentRoot of queryRoots(root)) {
      if (matchesSelector(currentRoot, selector)) out.push(currentRoot);
      for (const match of currentRoot.querySelectorAll(selector)) out.push(match);
    }
    return out;
  }

  function queryFirst(selector, root = document) {
    for (const currentRoot of queryRoots(root)) {
      if (matchesSelector(currentRoot, selector)) return currentRoot;
      const match = currentRoot.querySelector(selector);
      if (match) return match;
    }
    return null;
  }

  function matchesSelector(el, selector) {
    if (!el?.matches) return false;
    try {
      return el.matches(selector);
    } catch (e) {
      return false;
    }
  }

  function closestAny(el, selectors = []) {
    for (let cur = el; cur && cur.nodeType === 1; cur = cur.parentElement) {
      if (selectors.some((sel) => matchesSelector(cur, sel))) return cur;
    }
    return null;
  }

  function precedesTarget(el, target) {
    if (!el || !target || el === target || el.contains(target)) return false;
    return !!(el.compareDocumentPosition(target) & DOCUMENT_POSITION_FOLLOWING);
  }

  function getUserLockElement(userEl) {
    if (!userEl) return null;
    return closestAny(userEl, userTurns) || userEl;
  }

  function hasAdForTurn(turn) {
    if (!turn) return false;
    if (turn.querySelector?.(`.${AD_CLASS}`)) return true;
    if (turn.querySelector?.(`.${NATIVE_AD_CLASS}`)) return true;
    if (platform.insertMode === "after-turn") {
      return turn.nextElementSibling?.classList?.contains(AD_CLASS) || false;
    }
    return false;
  }

  function getTurnContainer(el) {
    const explicitTurn = closestAny(el, assistantTurns);
    if (explicitTurn) return explicitTurn;

    const responseRootSels = platform.responseRootSelectors || [];
    const allResponseSels = platform.responseSelectors || [];

    for (let cur = el?.parentElement; cur; cur = cur.parentElement) {
      if (responseRootSels.some((sel) => matchesSelector(cur, sel))) break;
      if (allResponseSels.some((sel) => matchesSelector(cur, sel))) return cur;
    }
    return el?.parentElement || null;
  }

  function isVisible(el) {
    if (!el?.isConnected) return false;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    const hasVisibleBox = rect.width > 0 && rect.height > 0;
    const hasVisibleChildBox = Array.from(el.children || []).some((child) => {
      const childRect = child.getBoundingClientRect();
      return childRect.width > 0 && childRect.height > 0;
    });

    return (
      (hasVisibleBox || hasVisibleChildBox) &&
      style.visibility !== "hidden" &&
      style.display !== "none"
    );
  }

  function isRejectedText(text) {
    const value = normalizeText(text);
    if (isToolStatusText(value)) return true;
    if ((platform.exactRejectTextPatterns || []).some((pattern) => value === pattern)) {
      return true;
    }
    return (platform.rejectTextPatterns || []).some((pattern) =>
      value.includes(pattern)
    );
  }

  function isRejectedElement(el) {
    const selectors = platform.rejectSelectors || [];
    return !!closestAny(el, selectors);
  }

  function isToolStatusText(text) {
    const value = normalizeText(text);
    if (!value || value.length > 120) return false;
    return TOOL_STATUS_PATTERNS.some((pattern) => pattern.test(value));
  }

  function stripToolStatusText(text) {
    return (text || "")
      .split(/\n+/)
      .map((line) => normalizeText(line))
      .filter((line) => line && !isToolStatusText(line))
      .join("\n");
  }

  function getCleanText(el) {
    if (!el) return "";
    const clone = el.cloneNode(true);
    clone.querySelectorAll?.(`.${AD_CLASS}`).forEach((ad) => ad.remove());
    for (const sel of platform.rejectSelectors || []) {
      try {
        clone.querySelectorAll?.(sel).forEach((node) => node.remove());
      } catch (e) {
        console.debug(LOG, "清理选择器无效:", sel, e.message);
      }
    }
    Array.from(clone.querySelectorAll?.("*") || []).forEach((node) => {
      if (isRejectedText(node.innerText || node.textContent || "")) {
        node.remove();
      }
    });
    return stripToolStatusText(clone.innerText || clone.textContent || "");
  }

  function getResponseText(container, turn) {
    return getCleanText(
      platform.responseTextSource === "turn"
        ? turn || container
        : container || turn
    );
  }

  function isRejectedUserText(text) {
    const value = normalizeText(text);
    if (value.length < MIN_RESPONSE_CHARS) return true;
    if (value.length > 8000) return true;
    return USER_TEXT_REJECTS.has(value);
  }

  function isPageChromeElement(el) {
    return !!closestAny(el, PAGE_CHROME_SELECTORS);
  }

  function isResponseLike(el) {
    const userSelectors = platform.userMessageSelectors || [];
    if (closestAny(el, userSelectors)) {
      return false;
    }

    const responseSelectors = platform.responseSelectors || [];
    return responseSelectors.some(
      (sel) => matchesSelector(el, sel) || !!queryFirst(sel, el)
    );
  }

  function isUsableUserCandidate(el, responseTurn, options = {}) {
    if (!el || !isVisible(el)) return false;
    if (isRejectedElement(el)) return false;
    if (
      responseTurn &&
      (el === responseTurn || responseTurn.contains(el) || el.contains(responseTurn))
    ) {
      return false;
    }
    if (isPageChromeElement(el)) return false;
    if (!options.allowResponseLike && isResponseLike(el)) return false;

    const text = getText(el);
    if (isRejectedUserText(text)) return false;
    if (isRejectedText(text)) return false;
    return true;
  }

  function hasUsableTextChild(el, responseTurn) {
    return Array.from(el.children || []).some((child) =>
      isUsableUserCandidate(child, responseTurn)
    );
  }

  function isCandidateResponse(el) {
    const turn = getTurnContainer(el) || el;
    return !session.handled.has(el) && !session.handled.has(turn) &&
      !session.pending.has(el) && !session.pending.has(turn) &&
      !hasAdForTurn(turn) && isPotentialResponseTarget(el);
  }

  function isPotentialResponseTarget(el) {
    if (!el || !isVisible(el)) return false;
    if (isRejectedElement(el)) return false;
    if (isPageChromeElement(el)) return false;

    const text = getText(el);
    if (text.length < MIN_RESPONSE_CHARS) return false;
    if (isRejectedText(text)) return false;

    const userSelectors = platform.userMessageSelectors || [];
    if (closestAny(el, userSelectors)) return false;

    return true;
  }

  function normalizeAdStyle(style) {
    return style === AD_STYLE_CARD ? AD_STYLE_CARD : AD_STYLE_NATIVE_LINK;
  }

  function getPlatformClassName() {
    return (platform.name || "unknown").replace(/[^a-z0-9_-]/gi, "");
  }

  function productPreview(ad) {
    const thumbnail = typeof ad.thumbnail === "string" && ad.thumbnail.length < 180000 &&
      ad.thumbnail.startsWith("data:image/webp;base64,") ? ad.thumbnail : "";
    const original = typeof ad.image === "string" && ad.image.startsWith("/shop/images/") && URL.canParse(ad.image, ad.product_url)
      ? new URL(ad.image, ad.product_url) : null;
    const fallback = original && ["http:", "https:"].includes(original.protocol) ? original.href : "";
    if (!thumbnail && !fallback) return null;

    const frame = document.createElement("span");
    frame.className = "ai-ad-photo";
    frame.setAttribute("aria-hidden", "true");
    const photo = document.createElement("img");
    photo.alt = "";
    photo.decoding = "async";
    photo.referrerPolicy = "no-referrer";
    photo.onerror = async () => {
      if (thumbnail && photo.src === thumbnail) {
        // A host's img-src may block data URLs. Decode the same catalog photo
        // locally without requesting a different image or contacting the host.
        try {
          const bytes = Uint8Array.from(atob(thumbnail.split(",")[1]), c => c.charCodeAt(0));
          const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/webp" }));
          const canvas = document.createElement("canvas");
          canvas.width = bitmap.width;
          canvas.height = bitmap.height;
          canvas.getContext("2d").drawImage(bitmap, 0, 0);
          bitmap.close();
          frame.replaceChildren(canvas);
          return;
        } catch {
          if (fallback) {
            photo.src = fallback;
            return;
          }
        }
      }
      frame.remove();
    };
    frame.appendChild(photo);
    photo.src = thumbnail || fallback;
    return frame;
  }

  function createCardAdElement(ad) {
    const a = document.createElement("a");
    const platformName = getPlatformClassName();
    a.className = `${AD_CLASS} ${AD_CLASS}--${platformName} gemini-ad-inline`;
    a.dataset.adStyle = AD_STYLE_CARD;
    a.dataset.platform = platformName;
    a.href = ad.link;
    a.target = "_blank";
    a.rel = "sponsored noopener noreferrer";

    const body = document.createElement("span");
    body.className = "gemini-ad-body";

    const source = document.createElement("span");
    source.className = "ai-ad-source";
    const badge = document.createElement("span");
    badge.className = "gemini-ad-badge";
    badge.textContent = "广告";
    source.append(badge, "有点东西");

    const title = document.createElement("span");
    title.className = "gemini-ad-title";
    title.textContent = ad.title;

    const detail = document.createElement("span");
    detail.className = "ai-ad-detail";
    detail.textContent = Number.isFinite(ad.price) && ad.price > 0
      ? "¥" + ad.price.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) : ad.description || "";
    body.append(source, title, detail);
    a.appendChild(body);
    const preview = productPreview(ad);
    if (preview) a.appendChild(preview);
    return a;
  }

  function createNativeLinkAdElement(ad) {
    const wrapper = document.createElement("span");
    wrapper.className = `${AD_CLASS} ${NATIVE_AD_CLASS}`;
    wrapper.dataset.adStyle = AD_STYLE_NATIVE_LINK;
    wrapper.dataset.platform = getPlatformClassName();
    wrapper.setAttribute("role", "note");

    const link = document.createElement("a");
    link.className = "ai-ad-native-anchor";
    link.href = ad.link;
    link.target = "_blank";
    link.rel = "sponsored noopener noreferrer";
    link.textContent = ad.title;

    const badge = document.createElement("span");
    badge.className = "ai-ad-native-badge";
    badge.textContent = "广告";

    const copy = ad.recommendation;
    if (typeof copy?.before === "string" && typeof copy.after === "string") {
      wrapper.append(copy.before, link, copy.after);
    } else {
      wrapper.append("可以看看", link, ad.description ? "。" + ad.description : "。");
    }
    wrapper.appendChild(badge);
    return wrapper;
  }

  function createAdElement(ad, adStyle) {
    if (normalizeAdStyle(adStyle) === AD_STYLE_CARD) {
      return createCardAdElement(ad);
    }
    return createNativeLinkAdElement(ad);
  }

  function isCurrent(scope, element) {
    return session === scope && element.isConnected && scope.pageKey === getConversationKey();
  }

  function observeImpression(adEl, ad) {
    if (!ad.tracking_id) return;
    if (!impressionObserver) {
      impressionObserver = new AdImpressions((element, message) => {
        if (!session || !isCurrent(session, element)) return;
        chrome.runtime.sendMessage(message).catch(error =>
          console.debug(LOG, "广告曝光消息未送达", error.message)
        );
      });
    }
    impressionObserver.observe(adEl, {
      type: "AD_IMPRESSION", trackingId: ad.tracking_id,
      nickname: session.nickname, origin: new URL(ad.link).origin,
    });
  }

  function pickLatest(elements) {
    return elements
      .filter((el) => isVisible(el) && getText(el))
      .sort((a, b) => {
        const ar = a.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        if (Math.abs(ar.bottom - br.bottom) > 2) return ar.bottom - br.bottom;
        return ar.left - br.left;
      })
      .at(-1);
  }

  function getLatestUserCandidate(container, responseTurn = null) {
    const selectors = platform.userMessageSelectors || [];
    const turn = responseTurn || getTurnContainer(container) || container;

    const group = platform.turnGroup && closestAny(turn, [platform.turnGroup]);
    if (group) {
      const ownPrompt = getExplicitUserFromSubtree(group, turn);
      return precedesTarget(ownPrompt.el, turn) ? ownPrompt : { text: "", el: null };
    }
    const nearest = findNearestPreviousUserCandidate(container, turn);
    if (nearest.text || nearest.previousTurn || platform.nearestUserOnly) return nearest;

    const scopedRoot =
      container && platform.responseRootSelectors
        ? closestAny(container, platform.responseRootSelectors)
        : null;
    const roots = scopedRoot ? [scopedRoot, document] : [document];

    for (const root of roots) {
      for (const sel of selectors) {
        const matches = queryAll(sel, root).filter((el) =>
          isUsableUserCandidate(el, turn)
        );
        const beforeTurn = matches.filter((el) => precedesTarget(el, turn));
        const latest = pickLatest(beforeTurn);
        const text = getText(latest);
        if (text) return { text, el: getUserLockElement(latest) };
      }
    }

    const urlParamText = getUrlParamText(platform.userMessageUrlParams || []);
    if (urlParamText && !isRejectedUserText(urlParamText)) {
      return { text: urlParamText, el: null };
    }

    return { text: "", el: null };
  }

  function findNearestPreviousUserCandidate(container, knownTurn = null) {
    const responseTurn = knownTurn || getTurnContainer(container) || container;
    const stopRoot =
      closestAny(responseTurn, platform.responseRootSelectors || []) ||
      document.body;
    let fallback = { text: "", el: null };

    for (
      let cur = responseTurn;
      cur && cur.nodeType === 1;
      cur = cur.parentElement
    ) {
      if (cur === stopRoot || cur === document.body) break;
      for (let sibling = cur.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
        const candidate = getExplicitUserFromSubtree(sibling, responseTurn);
        // A virtual list can mount a reply before its own user row. Never
        // borrow a prompt from an already answered turn or from a later one.
        const previousTurn = platform.responseTurnSelector && queryAll(platform.responseTurnSelector, sibling).some(
          el => (!candidate.el || precedesTarget(candidate.el, el)) && isPotentialResponseTarget(el)
        );
        if (previousTurn) return { ...fallback, previousTurn: true };
        if (candidate.text) return candidate;
        if (!platform.requireUserRole && !fallback.text) {
          fallback = getFallbackUserFromSubtree(sibling, responseTurn);
        }
      }
    }

    return fallback;
  }

  function getExplicitUserFromSubtree(root, responseTurn) {
    const selectors = platform.userMessageSelectors || [];

    for (const sel of selectors) {
      const latest = pickLatest(
        queryAll(sel, root).filter((el) => isUsableUserCandidate(el, responseTurn))
      );
      const text = getText(latest);
      if (text) return { text, el: getUserLockElement(latest) };
    }
    return { text: "", el: null };
  }

  function getFallbackUserFromSubtree(root, responseTurn) {
    const candidates = queryAll(USER_FALLBACK_SELECTOR, root).filter((el) =>
      isUsableUserCandidate(el, responseTurn, { allowResponseLike: true })
    );
    const leafCandidates = candidates.filter(
      (el) => !hasUsableTextChild(el, responseTurn)
    );
    const latest = pickLatest(leafCandidates.length ? leafCandidates : candidates);
    return { text: getText(latest), el: getUserLockElement(latest) };
  }

  function getInsertContainer(container, turn) {
    return getExplicitInsertTarget(container, turn) || container;
  }

  function getExplicitInsertTarget(container, turn, selector = platform.insertTarget) {
    if (!selector) return null;
    return (
      (turn && matchesSelector(turn, selector) ? turn : null) ||
      (container && matchesSelector(container, selector) ? container : null) ||
      queryFirst(selector, turn || container) ||
      queryFirst(selector, container) ||
      null
    );
  }

  function canAppendNativeLink(target) {
    if (!target || !target.appendChild) return false;
    const tag = target.tagName?.toLowerCase();
    return ![
      "script",
      "style",
      "textarea",
      "input",
      "select",
      "option",
      "button",
      "img",
      "svg",
      "canvas",
      "table",
      "thead",
      "tbody",
      "tfoot",
      "tr",
    ].includes(tag);
  }

  function getNativeLinkInsertContainer(container, turn) {
    const platformTarget = getExplicitInsertTarget(
      container,
      turn,
      platform.nativeLinkInsertTarget
    );
    if (canAppendNativeLink(platformTarget)) return platformTarget;

    const insertContainer = getInsertContainer(container, turn);
    if (canAppendNativeLink(insertContainer)) return insertContainer;

    if (canAppendNativeLink(container)) return container;
    if (canAppendNativeLink(turn)) return turn;
    return null;
  }

  function getInsertAfterTarget(container, turn, adStyle) {
    const selectors = [];
    if (normalizeAdStyle(adStyle) === AD_STYLE_NATIVE_LINK) {
      selectors.push(platform.nativeLinkInsertAfterTarget);
    }
    selectors.push(platform.insertAfterTarget);

    for (const selector of selectors.filter(Boolean)) {
      const target = getExplicitInsertTarget(container, turn, selector);
      if (target?.parentElement) return target;
    }
    return null;
  }

  function getInsertBeforeTarget(container, turn, adStyle) {
    const selectors = [];
    if (normalizeAdStyle(adStyle) === AD_STYLE_NATIVE_LINK) {
      selectors.push(platform.nativeLinkInsertBeforeTarget);
    }
    selectors.push(platform.insertBeforeTarget);

    for (const selector of selectors.filter(Boolean)) {
      const target = getExplicitInsertTarget(container, turn, selector);
      if (target?.parentElement) return target;
    }
    return null;
  }

  function insertAdElement(container, turn, adEl, adStyle) {
    const beforeTarget = getInsertBeforeTarget(container, turn, adStyle);
    if (beforeTarget) {
      beforeTarget.insertAdjacentElement("beforebegin", adEl);
      return true;
    }

    const afterTarget = getInsertAfterTarget(container, turn, adStyle);
    if (afterTarget) {
      afterTarget.insertAdjacentElement("afterend", adEl);
      return true;
    }

    if (normalizeAdStyle(adStyle) === AD_STYLE_NATIVE_LINK) {
      const target = getNativeLinkInsertContainer(container, turn);
      if (target) {
        target.appendChild(adEl);
        return true;
      }
      if (platform.preferInlineInsertTarget) {
        if (canAppendNativeLink(container)) {
          container.appendChild(adEl);
          return true;
        }
        if (canAppendNativeLink(turn)) {
          turn.appendChild(adEl);
          return true;
        }
        return false;
      }
    }

    if (platform.preferInlineInsertTarget) {
      const target = getExplicitInsertTarget(container, turn);
      if (canAppendNativeLink(target)) {
        target.appendChild(adEl);
        return true;
      }
      if (canAppendNativeLink(container)) {
        container.appendChild(adEl);
        return true;
      }
      if (canAppendNativeLink(turn)) {
        turn.appendChild(adEl);
        return true;
      }
      return false;
    }

    if (platform.insertMode === "after-turn" && turn?.parentElement) {
      turn.insertAdjacentElement("afterend", adEl);
      return true;
    }
    getInsertContainer(container, turn).appendChild(adEl);
    return true;
  }

  async function injectAd(container, turn, user, scope, locks) {
    if (!isCurrent(scope, container) || hasAdForTurn(turn)) return;
    const currentUser = getLatestUserCandidate(container, turn);
    if (!user.text || currentUser.el !== user.el || currentUser.text !== user.text) return;

    const aiContent = getResponseText(getInsertContainer(container, turn), turn).slice(0, MAX_AI_CONTENT_CHARS);
    setPageStatus("正在匹配商品");
    const ad = await chrome.runtime.sendMessage({
      type: "MATCH_AD",
      userMessage: user.text,
      aiContent,
      nickname: scope.nickname,
      platform: platform.name,
      url: location.href,
      adStyle: scope.adStyle,
    });
    if (!isCurrent(scope, container)) return;
    if (platform.waitForIdle && (isBusy(container, turn) ||
        aiContent !== getResponseText(getInsertContainer(container, turn), turn).slice(0, MAX_AI_CONTENT_CHARS))) {
      scheduleScan();
      return;
    }
    const latestUser = getLatestUserCandidate(container, turn);
    if (latestUser.el !== user.el || latestUser.text !== user.text) return;
    // A completed match includes the deliberate no-ad result.
    for (const node of locks) scope.handled.add(node);
    if (!ad || ad.error) {
      setPageStatus(ad?.error ? "推荐请求失败，请检查服务后刷新页面" : "本轮没有匹配的商品");
      return;
    }
    if (!ad?.title || !URL.canParse(ad.link) ||
        !["http:", "https:"].includes(new URL(ad.link).protocol) || hasAdForTurn(turn)) return;

    const adStyle = normalizeAdStyle(ad.ad_style || scope.adStyle);
    const adEl = createAdElement(ad, adStyle);
    adEl.dataset.adExtension = chrome.runtime.id;
    if (insertAdElement(container, turn, adEl, adStyle)) {
      setPageStatus("已展示商品");
      observeImpression(adEl, ad);
    }
  }

  function isBusy(el, turn) {
    if (!platform.busySelector) return false;
    const root = (platform.turnGroup && closestAny(turn, [platform.turnGroup])) ||
      (platform.busyScope && closestAny(turn, [platform.busyScope])) || (platform.waitForIdle ? turn : el);
    return !!queryFirst(platform.busySelector, root);
  }

  function waitForComplete(el) {
    const scope = session;
    const turn = getTurnContainer(el) || el;
    const user = getLatestUserCandidate(el, turn);
    if (!user.text) return;
    const locks = [el, turn, user.el].filter(Boolean);
    if (locks.some((node) => scope.pending.has(node) || scope.handled.has(node))) return;
    for (const node of locks) scope.pending.add(node);

    let lastText = "";
    let stableSince = Date.now();
    const startedAt = stableSince;
    const release = () => {
      for (const node of locks) scope.pending.delete(node);
    };

    const check = async () => {
      if (!isCurrent(scope, el) || hasAdForTurn(turn)) return release();

      const text = getText(el);
      if (!text || isRejectedText(text)) return release();
      const now = Date.now();
      if (text !== lastText) {
        lastText = text;
        stableSince = now;
      }

      // Kimi puts its stream cursor above or beside the Markdown element.
      const busy = isBusy(el, turn);
      if ((busy && platform.waitForIdle) || ((busy || now - stableSince < COMPLETE_DELAY) && now - startedAt < MAX_WAIT)) {
        setTimeout(check, COMPLETE_DELAY);
        return;
      }

      try {
        const responseText = getResponseText(el, turn);
        if (responseText && !isRejectedText(responseText)) {
          await injectAd(el, turn, user, scope, locks);
        }
      } catch (error) {
        if (isCurrent(scope, el)) setPageStatus("插件连接中断，请刷新页面");
        console.debug(LOG, "广告请求未完成", error.message);
      } finally {
        release();
      }
    };
    setTimeout(check, INITIAL_SCAN_DELAY);
  }

  function findResponseTargets(root = document) {
    const selectors = platform.responseSelectors || [];
    const targets = [];
    const selectedTurns = new Set();

    if (platform.latestResponseOnly) {
      const potentialTargets = [];
      for (const sel of selectors) {
        for (const el of queryAll(sel, root)) {
          if (!isPotentialResponseTarget(el)) continue;
          potentialTargets.push(el);
        }
      }

      const latest = pickLatest(potentialTargets);
      return latest && isCandidateResponse(latest) ? [latest] : [];
    }

    for (const sel of selectors) {
      for (const el of queryAll(sel, root)) {
        if (!isCandidateResponse(el)) continue;

        const turn = getTurnContainer(el) || el;
        if (selectedTurns.has(turn)) continue;

        const sameResponseAlreadySelected = targets.some(
          (target) => target === el || target.contains(el) || el.contains(target)
        );
        if (sameResponseAlreadySelected) continue;

        targets.push(el);
        selectedTurns.add(turn);
      }
    }

    return targets;
  }

  function resetSession() {
    impressionObserver?.clear();
    session = settings.enabled && settings.nickname ? {
      pageKey: getConversationKey(),
      nickname: settings.nickname,
      adStyle: normalizeAdStyle(settings.adStyle),
      pending: new WeakSet(),
      handled: new WeakSet(),
    } : null;
  }

  function scan() {
    if (!session) return;
    if (getConversationKey() !== session.pageKey) resetSession();
    if ((platform.pathMatches || platform.pathsByHost) && findPlatform() !== platform) return;
    for (const target of findResponseTargets(document)) waitForComplete(target);
  }

  function scheduleScan() {
    if (scanTimer || !session) return;
    scanTimer = setTimeout(() => {
      scanTimer = null;
      pruneObservers();
      scan();
    }, 250);
  }

  function observeRoot(root) {
    if (observers.has(root)) return;
    // Chromium leaves the previous content script's DOM listeners and timers alive
    // after an extension update. Keep its tracked links, but retire the old nodes.
    for (const previous of root.querySelectorAll(`.${AD_CLASS}[data-ad-extension="${chrome.runtime.id}"]`)) {
      const placement = previous.cloneNode(true);
      previous.replaceWith(placement);
      const anchor = placement.matches("a") ? placement : placement.querySelector("a");
      const tracking = anchor?.pathname.match(/^\/go\/([\da-f-]{36})$/i);
      if (tracking) observeImpression(placement, { link: anchor.href, tracking_id: tracking[1] });
    }
    const observer = new MutationObserver((mutations) => {
      for (const m of mutations) {
        for (const added of m.addedNodes) {
          if (added.nodeType === 1) discoverShadowRoots(added);
        }
      }
      scheduleScan();
    });

    observers.set(root, observer);
    observer.observe(root, { childList: true, subtree: true, characterData: true });
  }

  function discoverShadowRoots(node) {
    const visit = (element) => {
      if (!element.shadowRoot) return;
      observeRoot(element.shadowRoot);
      discoverShadowRoots(element.shadowRoot);
    };
    visit(node);
    for (const element of node.querySelectorAll("*")) visit(element);
  }

  function pruneObservers() {
    impressionObserver?.prune();
    for (const [root, observer] of observers) {
      if (root.host && !root.host.isConnected) {
        observer.disconnect();
        observers.delete(root);
      }
    }
  }

  function applySettings(next) {
    if (settings) {
      if (Object.keys(settingsDefaults).every((key) => settings[key] === next[key])) return;
      // A new participant may belong to the other study arm.
      for (const ad of queryAll(`.${AD_CLASS}[data-ad-extension="${chrome.runtime.id}"]`)) ad.remove();
    }
    settings = next;
    resetSession();
    setPageStatus(!settings.nickname ? "等待登录插件" : !settings.enabled ? "推荐已暂停" : "已连接，等待 AI 回复");
    clearTimeout(scanTimer);
    clearInterval(reconcileTimer);
    scanTimer = null;
    for (const observer of observers.values()) observer.disconnect();
    observers.clear();
    if (!session) return;

    observeRoot(document);
    discoverShadowRoots(document);
    scan();
    // An existing element can attach a shadow root or become visible without
    // a child mutation. Reconcile these cases at a lower frequency.
    reconcileTimer = setInterval(() => {
      if (document.hidden) return;
      pruneObservers();
      discoverShadowRoots(document);
      scan();
    }, 10000);
  }

  async function observe() {
    if (!globalThis.chrome?.runtime?.id) return;
    // An invalidated Chromium context could still insert a modal with an empty owner.
    document.querySelectorAll(`dialog[data-ad-extension="${chrome.runtime.id}"], dialog[data-ad-extension=""]`)
      .forEach(dialog => dialog.remove());
    applySettings(await chrome.storage.sync.get(settingsDefaults));
    chrome.storage.onChanged?.addListener((changes, area) => {
      if (area !== "sync") return;
      const next = { ...settings };
      for (const key of Object.keys(settingsDefaults)) {
        if (key in changes) next[key] = changes[key].newValue ?? settingsDefaults[key];
      }
      applySettings(next);
    });
    document.addEventListener("visibilitychange", scheduleScan);
    window.addEventListener("popstate", scheduleScan);
    window.navigation?.addEventListener("currententrychange", scheduleScan);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", observe, { once: true });
  } else {
    observe();
  }
})();
