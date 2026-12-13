// Service worker: decides whether a page may be captured and posts it to the local server.

import { cleanUrl, getSettings, siteDecision } from "./settings.js";

const lastStatus = {}; // tabId -> {state, detail}, shown in the popup

function setBadge(tabId, text, color) {
  chrome.action.setBadgeText({ tabId, text });
  if (color) chrome.action.setBadgeBackgroundColor({ tabId, color });
}

async function postEvent(page) {
  const { serverUrl, token } = await getSettings();
  const res = await fetch(`${serverUrl}/events`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-PAM-Token": token },
    body: JSON.stringify({ source: "browser", url: cleanUrl(page.url), title: page.title, text: page.text }),
  });
  if (res.status === 401) throw new Error("not paired: run `pam token` and paste it in the PAM popup");
  if (!res.ok) throw new Error(`server said ${res.status}`);
  return res.json();
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const tabId = sender.tab?.id;

  if (msg.type === "shouldCapture") {
    getSettings().then((s) => {
      // Never capture incognito tabs, whatever the settings say.
      const decision = sender.tab?.incognito ? { capture: false, reason: "incognito" } : siteDecision(msg.url, s);
      if (tabId !== undefined && !decision.capture) {
        lastStatus[tabId] = { state: "off", detail: decision.reason };
        setBadge(tabId, s.paused ? "II" : "");
      }
      sendResponse(decision);
    });
    return true; // keep the channel open for the async reply
  }

  if (msg.type === "capture") {
    postEvent(msg.page)
      .then((r) => {
        lastStatus[tabId] = { state: r.status, detail: r.reason || "saved to memory" };
        if (tabId !== undefined) setBadge(tabId, r.status === "stored" ? "✓" : "", "#2f855a");
        sendResponse(r);
      })
      .catch((err) => {
        lastStatus[tabId] = { state: "error", detail: `PAM server not reachable (${err.message}). Is "pam serve" running?` };
        if (tabId !== undefined) setBadge(tabId, "!", "#c53030");
        sendResponse({ status: "error", reason: err.message });
      });
    return true;
  }

  if (msg.type === "tabStatus") {
    sendResponse(lastStatus[msg.tabId] || null);
    return false;
  }
});

chrome.tabs.onRemoved.addListener((tabId) => delete lastStatus[tabId]);
