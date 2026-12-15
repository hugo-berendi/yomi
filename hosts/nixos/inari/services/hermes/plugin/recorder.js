// Injected into every page while Hugo demonstrates a workflow. Privacy by
// default: it reports WHAT was used (a selector and a visible label) and never
// a typed value, a password, a selected option or page text beyond labels.
(() => {
  if (window.__cielDemoInstalled) return;
  window.__cielDemoInstalled = true;
  const SENSITIVE = /pass|pwd|otp|one-time|token|secret|iban|card|cc-|cvc|cvv|pin\b|tan\b|ssn|security/i;
  const send = (event) => {
    try { window.__cielDemo(JSON.stringify(event)); } catch (_) { /* binding gone */ }
  };
  const clip = (s) => (s || "").replace(/\s+/g, " ").trim().slice(0, 60);
  const esc = (s) => (window.CSS && CSS.escape ? CSS.escape(s) : s.replace(/[^\w-]/g, "\\$&"));
  const selector = (el) => {
    for (const attr of ["data-testid", "data-test", "name", "aria-label"]) {
      const v = el.getAttribute(attr);
      // Attribute names, not values the user typed: safe to keep.
      if (v) return `${el.tagName.toLowerCase()}[${attr}="${v.replace(/"/g, '\\"')}"]`;
    }
    if (el.id && !/\d{3,}/.test(el.id)) return `#${esc(el.id)}`;
    const parts = [];
    for (let n = el; n && n.nodeType === 1 && parts.length < 4; n = n.parentElement) {
      const same = n.parentElement ? [...n.parentElement.children].filter((c) => c.tagName === n.tagName) : [];
      parts.unshift(n.tagName.toLowerCase() + (same.length > 1 ? `:nth-of-type(${same.indexOf(n) + 1})` : ""));
      if (n.id && !/\d{3,}/.test(n.id)) { parts[0] = `#${esc(n.id)}`; break; }
    }
    return parts.join(" > ");
  };
  const label = (el) => {
    if (el.labels && el.labels[0]) return clip(el.labels[0].innerText);
    return clip(el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.getAttribute("title") ||
      el.getAttribute("name") || (el.matches("input,textarea,select") ? "" : el.innerText) || el.value && el.type === "submit" && el.value);
  };
  const sensitive = (el) => el.type === "password" ||
    SENSITIVE.test(`${el.name || ""} ${el.id || ""} ${el.getAttribute("autocomplete") || ""}`);
  const isField = (el) => el.matches("input:not([type=submit]):not([type=button]):not([type=checkbox]):not([type=radio]), textarea, select, [contenteditable]");

  document.addEventListener("click", (e) => {
    const el = e.target.closest("a,button,input,[role=button],[role=link],[role=menuitem],[role=tab],label,summary") || e.target;
    if (isField(el)) return;  // typing is captured as a fill
    const event = { type: "click", selector: selector(el), label: label(el), tag: el.tagName.toLowerCase() };
    if (el.matches("input[type=checkbox],input[type=radio]")) event.checked = el.checked;
    if (el.tagName === "A" && el.href) { const u = new URL(el.href, location.href); event.href = u.origin + u.pathname; }
    send(event);
  }, true);
  document.addEventListener("change", (e) => {
    const el = e.target;
    if (!isField(el)) return;
    send({ type: el.tagName === "SELECT" ? "select" : "fill", selector: selector(el), label: label(el),
      inputType: el.type || el.tagName.toLowerCase(), sensitive: sensitive(el) });
  }, true);
  document.addEventListener("submit", (e) => {
    const form = e.target;
    send({ type: "submit", selector: selector(form), label: clip(form.getAttribute("aria-label") || form.getAttribute("name") || "form") });
  }, true);
})();
