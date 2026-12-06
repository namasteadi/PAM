import { getSettings, normalizeHost, saveSettings, siteDecision } from "./settings.js";

const $ = (id) => document.getElementById(id);

async function render() {
  const s = await getSettings();
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const decision = siteDecision(tab?.url || "", s);
  const status = tab ? await chrome.runtime.sendMessage({ type: "tabStatus", tabId: tab.id }) : null;

  // Page line
  let line = decision.host ? `<b>${decision.host}</b>: ` : "";
  if (status?.state === "stored") line += `<span class="ok">saved to memory</span>`;
  else if (status?.state === "skipped") line += `not saved (${status.detail})`;
  else if (status?.state === "error") line += `<span class="err">${status.detail}</span>`;
  else line += decision.capture ? "allowed, will be captured" : decision.reason;
  $("page").innerHTML = line;

  // Site button
  const inList = decision.host && s.allowlist.map(normalizeHost).includes(decision.host);
  $("toggleSite").textContent = inList ? "Remove this site" : "Allow this site";
  $("toggleSite").disabled = !decision.host || decision.reason === "sensitive site, never captured";
  $("toggleSite").onclick = async () => {
    const list = inList
      ? s.allowlist.filter((h) => normalizeHost(h) !== decision.host)
      : [...s.allowlist, decision.host];
    await saveSettings({ allowlist: list });
    if (!inList) chrome.tabs.reload(tab.id); // capture it now
    render();
  };

  // Pause button
  $("pause").textContent = s.paused ? "Resume capture" : "Pause capture";
  $("pause").className = s.paused ? "primary" : "";
  $("pause").onclick = async () => {
    await saveSettings({ paused: !s.paused });
    chrome.action.setBadgeText({ text: s.paused ? "" : "II" });
    render();
  };

  $("allowlist").value = s.allowlist.join("\n");
  $("serverUrl").value = s.serverUrl;

  // Server health
  try {
    const r = await fetch(`${s.serverUrl}/health`);
    $("server").innerHTML = r.ok ? `<span class="ok">● server running</span>` : `<span class="err">● server error</span>`;
  } catch {
    $("server").innerHTML = `<span class="err">● server not running</span> <span class="muted">(run: uv run pam serve)</span>`;
  }
}

$("saveList").onclick = async () => {
  const list = $("allowlist").value.split("\n").map(normalizeHost).filter(Boolean);
  await saveSettings({ allowlist: [...new Set(list)], serverUrl: $("serverUrl").value.trim().replace(/\/$/, "") });
  $("saved").textContent = "Saved";
  setTimeout(() => ($("saved").textContent = ""), 1500);
  render();
};

render();
