const DEFAULT_SERVER = chrome.runtime.getManifest().homepage_url.replace(/\/$/, "");

function isSupportedTab(url) {
  if (!url) return false;
  const target = url.split("#", 1)[0];
  return chrome.runtime.getManifest().content_scripts[0].matches.some(pattern =>
    pattern.endsWith("*") ? target.startsWith(pattern.slice(0, -1)) : target === pattern
  );
}
