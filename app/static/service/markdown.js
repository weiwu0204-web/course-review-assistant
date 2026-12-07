const PURIFY_CONFIG = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select", "iframe", "object", "embed"],
  FORBID_ATTR: ["style"],
};

export function sanitizeMarkdownHtml(raw, markedLib = globalThis.marked, purifyLib = globalThis.DOMPurify) {
  const text = String(raw ?? "");
  if (!markedLib || typeof markedLib.parse !== "function" || !purifyLib || typeof purifyLib.sanitize !== "function") {
    return null;
  }
  const html = markedLib.parse(text, { gfm: true, breaks: true });
  return purifyLib.sanitize(html, PURIFY_CONFIG);
}

export function renderMarkdown(element, raw) {
  const text = String(raw ?? "");
  const clean = sanitizeMarkdownHtml(text);
  if (clean === null) {
    element.classList.remove("md-body");
    element.textContent = text;
    return false;
  }
  element.classList.add("md-body");
  element.innerHTML = clean;
  for (const link of element.querySelectorAll("a[href]")) {
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
  }
  return true;
}
