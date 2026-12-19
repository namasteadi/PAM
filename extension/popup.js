import { getSettings, missingAccess, normalizeHost, originsFor, saveSettings, siteDecision } from "./settings.js";

const $ = (id) => document.getElementById(id);
let saved = null; // settings as of the last render, so click handlers can ask Chrome without awaiting first

async function render() {
  const s = await getSettings();
  saved = s;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const decision = siteDecision(tab?.url || "", s);
  const status = tab ? await chrome.runtime.sendMessage({ type: "tabStatus", tabId: tab.id }) : null;

  const missing = await missingAccess(s.allowlist);
  const inList = decision.host && s.allowlist.map(normalizeHost).includes(decision.host);
  const needsAccess = inList && missing.includes(decision.host);

  // Page line
  let line = decision.host ? `<b>${decision.host}</b>: ` : "";
  if (status?.state === "stored") line += `<span class="ok">saved to memory</span>`;
  else if (status?.state === "skipped") line += `not saved (${status.detail})`;
  else if (status?.state === "error") line += `<span class="err">${status.detail}</span>`;
  else if (decision.capture && needsAccess) line += "on your list, but Chrome hasn't given PAM access yet";
  else line += decision.capture ? "allowed, will be captured" : decision.reason;
  $("page").innerHTML = line;

  // Site button. Chrome asks you to confirm before PAM can read a new site.
  // permissions.request must run straight from the click, before anything is awaited.
  $("toggleSite").textContent = !inList ? "Allow this site" : needsAccess ? "Grant access" : "Remove this site";
  $("toggleSite").disabled = !decision.host || decision.reason === "sensitive site, never captured";
  $("toggleSite").onclick = async () => {
    if (inList && !needsAccess) {
      await saveSettings({ allowlist: s.allowlist.filter((h) => normalizeHost(h) !== decision.host) });
      await removeAccess([decision.host]);
      return render();
    }
    const granted = await chrome.permissions.request({ origins: originsFor(decision.host) });
    if (!granted) return render();
    if (!inList) await saveSettings({ allowlist: [...s.allowlist, decision.host] });
    chrome.tabs.reload(tab.id); // capture it now
    render();
  };

  // Sites on the list (for example the starter list) that Chrome hasn't granted yet
  const others = missing.filter((h) => h !== decision.host);
  $("access").hidden = others.length === 0;
  $("accessText").textContent =
    others.length === 1 ? `1 site on your list needs Chrome access: ${others[0]}` : `${others.length} sites on your list need Chrome access`;
  $("grantAll").onclick = async () => {
    await chrome.permissions.request({ origins: others.flatMap(originsFor) });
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
  $("token").value = s.token;

  // Server health, and whether this extension is paired (has the right token)
  try {
    const r = await fetch(`${s.serverUrl}/health`, { headers: { "X-PAM-Token": s.token } });
    const h = r.ok ? await r.json() : null;
    if (!h) $("server").innerHTML = `<span class="err">● server error</span>`;
    else if (h.paired) $("server").innerHTML = `<span class="ok">● server running, paired</span>`;
    else {
      $("server").innerHTML = `<span class="err">● not paired</span> <span class="muted">(run: pam token, paste it below)</span>`;
      $("settings").open = true;
    }
  } catch {
    $("server").innerHTML = `<span class="err">● server not running</span> <span class="muted">(run: pam serve)</span>`;
  }
}

$("saveList").onclick = async () => {
  const list = [...new Set($("allowlist").value.split("\n").map(normalizeHost).filter(Boolean))];
  const before = (saved?.allowlist || []).map(normalizeHost);
  const added = list.filter((h) => !before.includes(h));
  const removed = before.filter((h) => !list.includes(h));
  // Ask for the new sites first; you can still save the list if you say no.
  // No await before this line: Chrome only shows the prompt straight from a click.
  if (added.length) await chrome.permissions.request({ origins: added.flatMap(originsFor) }).catch(() => false);
  await removeAccess(removed);
  await saveSettings({
    allowlist: list,
    serverUrl: $("serverUrl").value.trim().replace(/\/$/, ""),
    token: $("token").value.trim(),
  });
  $("saved").textContent = "Saved";
  setTimeout(() => ($("saved").textContent = ""), 1500);
  render();
};

// Give back Chrome access for sites you took off the list.
async function removeAccess(hosts) {
  const origins = hosts.flatMap(originsFor);
  if (origins.length) await chrome.permissions.remove({ origins }).catch(() => false);
}

render();
