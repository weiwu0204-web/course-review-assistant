const ROOT = "/api/v1";

export function parseRetryAfter(header, nowMs = Date.now()) {
  if (!header) return null;
  const raw = header.trim();
  if (/^\d+$/.test(raw)) {
    const secs = Number(raw);
    return Number.isSafeInteger(secs) ? secs : null;
  }
  const ts = Date.parse(raw);
  if (Number.isNaN(ts)) return null;
  return Math.max(0, Math.ceil((ts - nowMs) / 1000));
}

export class ApiError extends Error {
  constructor(status, detail, retryAfter = null) {
    super(detail);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

export async function request(path, { method = "GET", body, idempotencyKey, signal } = {}) {
  const headers = {};
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  if (body !== undefined && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const response = await fetch(ROOT + path, {
    method, headers, body, signal, cache: "no-store", credentials: "same-origin",
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    let detail = typeof error.detail === "string"
      ? error.detail
      : "请求未完成，请检查输入后重试。";
    const retryAfter = parseRetryAfter(response.headers.get("Retry-After"));
    if (response.status === 429 && retryAfter !== null) {
      detail = retryAfter > 0 ? `${detail}（请 ${retryAfter} 秒后再试）` : `${detail}（请稍后重试）`;
    }
    throw new ApiError(response.status, detail, retryAfter);
  }
  return response;
}

export async function json(path, options) {
  const response = await request(path, options);
  return response.status === 204 ? null : response.json();
}

export async function readEvents(response, receive) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      pending += decoder.decode(value, { stream: !done });
      let end;
      while ((end = pending.indexOf("\n\n")) !== -1) {
        const lines = pending.slice(0, end).split("\n");
        pending = pending.slice(end + 2);
        const payload = lines.filter(line => line.startsWith("data: ")).map(line => line.slice(6)).join("\n");
        if (payload) receive(JSON.parse(payload));
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
  }
}
