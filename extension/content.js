// Runs in every page, but only reads the page if the background worker says this
// site is allowlisted and capture isn't paused.

(() => {
  const SETTLE_MS = 2500; // let single-page apps finish rendering
  let lastCaptured = null;

  function stripHash(url) {
    return url.split("#")[0];
  }

  function extract() {
    // Readability mutates the DOM it parses, so give it a copy.
    const article = new Readability(document.cloneNode(true)).parse();
    const text = (article?.textContent || document.body?.innerText || "").trim();
    return { url: location.href, title: article?.title || document.title, text };
  }

  async function maybeCapture() {
    const url = stripHash(location.href);
    if (url === lastCaptured) return;
    const decision = await chrome.runtime.sendMessage({ type: "shouldCapture", url: location.href });
    if (!decision?.capture) return;
    lastCaptured = url;
    const page = extract();
    if (page.text.length < 200) return; // the server would skip it anyway
    chrome.runtime.sendMessage({ type: "capture", page });
  }

  setTimeout(maybeCapture, SETTLE_MS);

  // Single-page apps (GitHub, docs sites) change the URL without reloading.
  let current = stripHash(location.href);
  setInterval(() => {
    const now = stripHash(location.href);
    if (now !== current) {
      current = now;
      setTimeout(maybeCapture, SETTLE_MS);
    }
  }, 1000);
})();
