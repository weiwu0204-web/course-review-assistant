import { $, choices, item, option, when } from "./dom.js";
import { json, readEvents, request } from "./api.js";
import { renderMarkdown } from "./markdown.js";

let asking;
let stoppedByUser = false;
let currentBases = new Map();
let selection = 0;
let scopeBaseId = "";

function summaryOf(base) {
  if (!base) return "";
  return base.sources.map(ref => `${ref.name} v${ref.revision}`).join("；") +
    (base.counts.failures?.length ? `（${base.counts.failures.length} 份未能提取）` : "");
}

function paintScope(base) {
  const select = $("kb-scope");
  const sameBase = !!base && base.id === scopeBaseId;
  const prev = sameBase ? select.value : "";
  scopeBaseId = base?.id ?? "";
  const sources = base?.sources || [];
  select.replaceChildren(
    option("", "全部课件"),
    ...sources.map(ref => option(ref.name, `${ref.name}（v${ref.revision}）`)),
  );
  select.value = sameBase && sources.some(ref => ref.name === prev) ? prev : "";
  select.disabled = !base;
}

export function resetStudy() {
  asking?.abort();
  asking = undefined;
  stoppedByUser = false;
  selection++;
  currentBases = new Map();
  $("kb").replaceChildren();
  paintScope(null);
  $("kb-summary").textContent = "";
  $("answer").classList.remove("error", "md-body");
  $("answer").textContent = "选择知识库后即可提问。";
  $("citation-status").hidden = true;
  $("citation-status").textContent = "";
  $("sources").replaceChildren();
  $("history").replaceChildren();
  $("ask").disabled = true;
  $("stop-ask").hidden = true;
}

export async function loadBases(courseId, guard, selected = "") {
  const prev = $("kb").value;
  const rows = await json(`/courses/${courseId}/knowledge-bases`);
  if (!guard()) return;
  currentBases = new Map(rows.map(row => [row.id, row]));
  choices($("kb"), rows, "请选择知识库", row =>
    when(row.created_at) + " · " + `${row.counts.pages} 页`);
  if (asking && prev && currentBases.has(prev)) {
    const cur = currentBases.get(prev);
    $("kb").value = prev;
    $("kb-summary").textContent = summaryOf(cur);
    paintScope(cur);
    return;
  }
  if (!selected && prev && currentBases.has(prev)) {
    const cur = currentBases.get(prev);
    $("kb").value = prev;
    $("kb-summary").textContent = summaryOf(cur);
    paintScope(cur);
    return;
  }
  if (selected && currentBases.has(selected)) $("kb").value = selected;
  if (!$("kb").value && rows.length) $("kb").value = rows[0].id;
  await selectBase(guard);
}

export async function selectBase(guard) {
  const id = $("kb").value;
  const n = ++selection;
  asking?.abort();
  asking = undefined;
  stoppedByUser = false;
  const base = currentBases.get(id);
  $("answer").classList.remove("error", "md-body");
  $("answer").textContent = base ? "可以开始提问。" : "选择知识库后即可提问。";
  $("citation-status").hidden = true;
  $("citation-status").textContent = "";
  $("sources").replaceChildren();
  $("history").replaceChildren();
  $("ask").disabled = !base;
  $("stop-ask").hidden = true;
  paintScope(base);
  $("kb-summary").textContent = summaryOf(base);
  if (base) await history(id, () => guard() && selection === n);
}

async function history(id, guard) {
  const rows = await json(`/knowledge-bases/${id}/history`);
  if (!guard()) return;
  $("history").replaceChildren(...rows.map(row => {
    const entry = document.createElement("li");
    const detail = document.createElement("details");
    const title = document.createElement("summary");
    title.textContent = row.question;
    const body = document.createElement("div");
    body.className = "answer top-gap";
    renderMarkdown(body, row.answer || "未找到相关内容。");
    detail.append(title, body);
    entry.append(detail);
    return entry;
  }));
}

export async function buildBase(courseId, materials) {
  return json(`/courses/${courseId}/knowledge-bases`, { method: "POST", body: { materials } });
}

export function stopAsk() {
  if (!asking) return;
  stoppedByUser = true;
  asking.abort();
}

export async function ask(question, guard) {
  const id = $("kb").value;
  if (!id) return;
  const runSelection = selection;
  const controller = new AbortController();
  asking?.abort();
  asking = controller;
  stoppedByUser = false;
  const active = () => guard() && asking === controller && $("kb").value === id;
  const finishControls = () => {
    if (asking === controller) asking = undefined;
    stoppedByUser = false;
    if (guard() && $("kb").value === id && selection === runSelection) {
      $("ask").disabled = false;
      $("stop-ask").hidden = true;
    }
  };
  $("ask").disabled = true;
  $("stop-ask").hidden = false;
  $("answer").classList.remove("error", "md-body");
  $("answer").textContent = "正在检索课件…";
  $("citation-status").hidden = true;
  $("citation-status").textContent = "";
  $("sources").replaceChildren();
  const scope = $("kb-scope").value || null;
  const payload = scope ? { question, scope } : { question };
  let text = "", completed = false, failed = false;
  try {
    const res = await request(`/knowledge-bases/${id}/ask`, {
      method: "POST", body: payload, signal: controller.signal,
    });
    await readEvents(res, event => {
      if (!active()) return;
      if (event.type === "sources") {
        const hits = event.hits || [];
        $("sources").replaceChildren(...hits.map(hit => item(`${hit.file} · 第 ${hit.page} 页`)));
        if (!hits.length) $("answer").textContent = event.note || "未找到相关内容。";
      } else if (event.type === "delta") {
        text += event.text;
        $("answer").textContent = text;
      } else if (event.type === "citations" && event.summary) {
        const { supported, total } = event.summary;
        $("citation-status").textContent = `引用核验：${supported} / ${total} 条有原文支持`;
        $("citation-status").hidden = false;
      } else if (event.type === "error") {
        failed = true;
        $("answer").classList.add("error");
        $("answer").textContent = text ? text + "\n\n" + event.message : event.message;
      } else if (event.type === "done") {
        completed = true;
        if (text) renderMarkdown($("answer"), text);
        finishControls();
      }
    });
    if (completed) {
      finishControls();
      await history(id, () => guard() && $("kb").value === id && selection === runSelection);
      return;
    }
    if (!active()) return;
    if (!failed) throw new Error("回答连接中断，请重试。");
  } catch (error) {
    if (error.name === "AbortError") {
      if (!completed && stoppedByUser && active()) {
        $("answer").textContent = text ? text + "\n\n（已手动停止生成）" : "已手动停止生成。";
      }
    } else if (active()) {
      throw error;
    }
  } finally {
    finishControls();
  }
}
