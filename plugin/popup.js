const DEFAULT_AD_STYLE = "native-link";
const STYLE_LABELS = {
  "native-link": "AI回复末尾文字链",
  card: "独立广告卡片",
};

const byId = (id) => document.getElementById(id);

function showView(id) {
  for (const view of ["loginView", "registerView", "settingsView"]) {
    byId(view).hidden = view !== id;
  }
  for (const message of document.querySelectorAll(".msg")) message.textContent = "";
}

function showSettings(nickname, enabled, adStyle) {
  showView("settingsView");
  byId("currentUser").textContent = nickname;
  byId("enabled").checked = enabled;
  showEnabledStatus(enabled);
  byId("adStyleLabel").textContent = STYLE_LABELS[adStyle] || STYLE_LABELS[DEFAULT_AD_STYLE];
  checkActivePage();
}

async function checkActivePage() {
  if (!chrome.tabs?.query) return;
  const status = byId("pageStatus");
  const reconnect = byId("reconnectPage");
  reconnect.hidden = true;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true }).catch(() => []);
  if (!tab?.id) return;
  status.hidden = false;
  try {
    const reply = await chrome.runtime.sendMessage({ type: "CONNECT_PAGE", tabId: tab.id });
    if (reply?.platform && reply.status) {
      status.textContent = `${reply.platform} · ${reply.status}`;
      return;
    }
  } catch {
    // Tabs opened before installation or an extension reload may have no receiver.
  }
  const supported = isSupportedTab(tab.url);
  if (!supported) {
    status.textContent = tab.url ? "请在支持的 AI 页面打开插件" : "无法读取当前页面，请检查扩展的网站访问权限";
    return;
  }
  status.textContent = "当前页面未连接，请刷新并允许插件访问此网站";
  reconnect.hidden = false;
  reconnect.onclick = () => chrome.tabs.reload(tab.id);
}

function showEnabledStatus(enabled) {
  byId("enabledStatus").textContent = enabled ? "已开启" : "已暂停";
}

function bindAuthForm(viewId, action, messageId, nextActionText) {
  const form = byId(viewId);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    if (button.disabled) return;
    const fields = Object.fromEntries(new FormData(form));
    fields.nickname = fields.nickname.trim();
    const message = byId(messageId);
    if (!fields.nickname) {
      message.textContent = "请填写昵称";
      form.elements.nickname.focus();
      return;
    }

    const originalText = button.textContent;
    message.textContent = "";
    for (const control of form.elements) control.disabled = true;
    button.textContent = nextActionText;

    try {
      const response = await fetch(`${DEFAULT_SERVER}/api/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(fields),
        redirect: "error",
        signal: AbortSignal.timeout(15000),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || data?.status !== "ok") {
        message.textContent = typeof data?.detail === "string"
          ? data.detail
          : `服务器未能确认${originalText}（HTTP ${response.status}）`;
        return;
      }

      const nickname = data.nickname || fields.nickname;
      const adStyle = data.ad_style === "card" ? "card" : DEFAULT_AD_STYLE;
      try {
        const { enabled } = await chrome.storage.sync.get({ enabled: true });
        await chrome.storage.sync.set({ nickname, adStyle });
        byId("loginView").reset();
        byId("registerView").reset();
        showSettings(nickname, enabled, adStyle);
      } catch {
        message.textContent = `${originalText}成功，但未能保存登录状态，请重新登录。`;
      }
    } catch {
      message.textContent = "无法连接研究服务，请检查网络后重试。";
    } finally {
      for (const control of form.elements) control.disabled = false;
      button.textContent = originalText;
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  const name = chrome.runtime.getManifest().name;
  document.title = byId("extensionName").textContent = name;
  bindAuthForm("loginView", "login", "loginMsg", "正在登录…");
  bindAuthForm("registerView", "register", "regMsg", "正在注册…");
  byId("toRegister").addEventListener("click", () => {
    showView("registerView");
    byId("regNick").focus();
  });
  byId("toLogin").addEventListener("click", () => {
    showView("loginView");
    byId("loginNick").focus();
  });

  const toggle = byId("enabled");
  const logout = byId("logoutBtn");
  toggle.addEventListener("change", async () => {
    const enabled = toggle.checked;
    toggle.disabled = logout.disabled = true;
    byId("settingsMsg").textContent = "";
    byId("enabledStatus").textContent = "正在保存…";
    try {
      await chrome.storage.sync.set({ enabled });
      showEnabledStatus(enabled);
      checkActivePage();
    } catch {
      toggle.checked = !enabled;
      showEnabledStatus(toggle.checked);
      byId("settingsMsg").textContent = "保存失败，请重试。";
    } finally {
      toggle.disabled = logout.disabled = false;
    }
  });

  logout.addEventListener("click", async () => {
    toggle.disabled = logout.disabled = true;
    try {
      await chrome.storage.sync.remove(["nickname", "adStyle"]);
      showView("loginView");
      byId("loginNick").focus();
    } catch {
      byId("settingsMsg").textContent = "退出登录失败，请重试。";
    } finally {
      toggle.disabled = logout.disabled = false;
    }
  });

  try {
    const { nickname, enabled, adStyle } = await chrome.storage.sync.get({
      nickname: "", enabled: true, adStyle: DEFAULT_AD_STYLE,
    });
    if (nickname) showSettings(nickname, enabled, adStyle);
    else showView("loginView");
  } catch {
    showView("loginView");
    byId("loginMsg").textContent = "无法读取登录状态，请重新打开插件再试。";
  }
});
