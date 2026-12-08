import { $, choices, item, when } from "./dom.js";
import { json, request } from "./api.js";
import { renderMarkdown } from "./markdown.js";

const statusLabel = {
  queued: "排队中", running: "生成中", done: "已完成", failed: "失败",
  partial: "部分完成", cancelled: "已取消",
};
let timer;
let sequence = 0;
let listSeq = 0;
let previewSeq = 0;
let detailAbort = null;
let previewAbort = null;
let previousRequest;
let handbookVisible = false;
let currentBatchReady = false;
let pendingPoll = null;
const batchMeta = new Map();

function canPoll() {
  return handbookVisible && !document.hidden;
}

function labelOf(status) {
  return statusLabel[status] || status || "未知状态";
}

function paint(batch) {
  const jobs = batch?.jobs ?? [];
  const inProgress = batch && ["queued", "running"].includes(batch.status);
  const stateEl = $("batch-state");
  stateEl.textContent = batch ? `当前状态：${labelOf(batch.status)}` : "暂无任务";
  stateEl.dataset.status = batch?.status || "";
  $("jobs").replaceChildren(...jobs.map(job => {
    const info = job.diagnostics;
    let coverage = "";
    if (info?.coverage) {
      coverage = info.coverage.reliable
        ? ` · 术语覆盖 ${info.coverage.percent}%（${info.coverage.missing_terms} 项待核对）`
        : " · 术语样本不足";
    }
    const repair = info?.repair;
    const repairLabel = repair ? (repair.rolled_back ? " · 保留补漏前版本" : " · 已完成补漏") : "";
    const detail = document.createElement("li");
    const row = document.createElement("div");
    row.className = "job-row";
    const badge = document.createElement("span");
    badge.className = "status-pill";
    badge.dataset.status = job.status || "";
    badge.textContent = labelOf(job.status);
    const text = document.createElement("span");
    text.textContent = `第 ${job.position} 节：${job.name}（v${job.revision}）${coverage}${repairLabel}`;
    row.append(badge, text);
    detail.append(row);
    const missing = info?.coverage?.missing_detail ?? [];
    if (missing.length) {
      const list = document.createElement("details");
      const label = document.createElement("summary");
      label.textContent = "定位疑似遗漏";
      const terms = document.createElement("ul");
      terms.replaceChildren(...missing.map(entry => item(`${entry.term} · 原课件第 ${entry.page} 页`)));
      list.append(label, terms);
      detail.append(list);
    }
    return detail;
  }));
  $("refresh-batch").disabled = !batch;
  $("retry-batch").disabled = !jobs.some(job => job.status === "failed");
  $("cancel-batch").disabled = !inProgress;
  const ready = !inProgress && jobs.some(job => job.status === "done");
  currentBatchReady = !!ready;
  $("preview-batch").disabled = !ready || !!previewAbort;
  $("download").disabled = !ready;
  if (!ready) closePreview();
  if (batch) {
    const done = jobs.filter(j => j.status === "done").length;
    const meta = batchMeta.get(batch.id);
    const opt = [...$("batch").options].find(o => o.value === batch.id);
    if (opt && meta) {
      opt.textContent = `${when(meta.created_at)} · ${statusLabel[batch.status] ?? batch.status}（${done}/${jobs.length}）`;
    }
  }
}

function resumePollIfNeeded() {
  if (!canPoll()) {
    clearTimeout(timer);
    return;
  }
  if (pendingPoll) {
    const { batchId, guard, report } = pendingPoll;
    if (guard() && $("batch").value === batchId) void refreshBatch(batchId, guard, report);
  }
}

export function setHandbookVisible(visible) {
  handbookVisible = !!visible;
  resumePollIfNeeded();
}

document.addEventListener("visibilitychange", resumePollIfNeeded);

export function closePreview() {
  previewAbort?.abort();
  previewAbort = null;
  previewSeq++;
  $("handbook-preview-box").hidden = true;
  $("handbook-preview").replaceChildren();
}

export async function previewBatch(batchId, guard) {
  if (!batchId || !currentBatchReady) return;
  previewAbort?.abort();
  const controller = new AbortController();
  previewAbort = controller;
  const call = ++previewSeq;
  const active = () => guard() && $("batch").value === batchId && previewSeq === call;
  $("preview-batch").disabled = true;
  $("handbook-preview-box").hidden = false;
  $("handbook-preview").classList.remove("md-body");
  $("handbook-preview").textContent = "正在加载复习手册预览…";
  try {
    const response = await request(`/batches/${batchId}/download`, { signal: controller.signal });
    const text = await response.text();
    if (!active()) return;
    renderMarkdown($("handbook-preview"), text);
    $("handbook-preview-box").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (error) {
    if (error.name !== "AbortError" && active()) {
      closePreview();
      throw error;
    }
  } finally {
    if (previewAbort === controller) {
      previewAbort = null;
      if (guard() && $("batch").value === batchId) $("preview-batch").disabled = !currentBatchReady;
    }
  }
}

export function resetBatch() {
  clearTimeout(timer);
  detailAbort?.abort();
  detailAbort = null;
  closePreview();
  sequence++;
  listSeq++;
  previousRequest = undefined;
  pendingPoll = null;
  batchMeta.clear();
  $("batch").replaceChildren();
  paint();
}

export async function loadBatches(courseId, guard, report, preferred = "") {
  const call = ++listSeq;
  const rows = await json(`/courses/${courseId}/batches?limit=100`);
  if (!guard() || call !== listSeq) return;
  const prev = $("batch").value;
  batchMeta.clear();
  for (const row of rows) batchMeta.set(row.id, row);
  choices($("batch"), rows, "请选择任务", row =>
    `${when(row.created_at)} · ${statusLabel[row.status] ?? row.status}（${row.done_count}/${row.job_count}）`);
  const target = preferred && rows.some(r => r.id === preferred)
    ? preferred
    : (prev && rows.some(r => r.id === prev) ? prev : rows[0]?.id ?? "");
  $("batch").value = target;
  if (target) await refreshBatch(target, guard, report);
  else paint();
}

export async function refreshBatch(batchId, guard, report) {
  clearTimeout(timer);
  detailAbort?.abort();
  detailAbort = null;
  const call = ++sequence;
  if (!batchId) { pendingPoll = null; closePreview(); paint(); return; }
  if (pendingPoll?.batchId !== batchId) { closePreview(); paint(); }
  pendingPoll = { batchId, guard, report };
  const controller = new AbortController();
  detailAbort = controller;
  const active = () => guard() && $("batch").value === batchId && sequence === call;
  try {
    const result = await json("/batches/" + batchId, { signal: controller.signal });
    if (!active()) return;
    paint(result);
    if (["queued", "running"].includes(result.status)) {
      if (canPoll()) timer = setTimeout(() => void refreshBatch(batchId, guard, report), 1250);
    } else {
      pendingPoll = null;
    }
  } catch (error) {
    if (error.name !== "AbortError" && active()) report(error);
  } finally {
    if (detailAbort === controller) detailAbort = null;
  }
}

export async function submitBatch(courseId, payload) {
  const fingerprint = JSON.stringify([courseId, payload]);
  if (previousRequest?.fingerprint !== fingerprint) {
    previousRequest = { fingerprint, key: crypto.randomUUID() };
  }
  const pending = previousRequest;
  const result = await json("/courses/" + courseId + "/batches", {
    method: "POST", body: payload, idempotencyKey: pending.key,
  });
  if (previousRequest === pending) previousRequest = undefined;
  return result;
}

export async function changeBatch(batchId, action) {
  await json(`/batches/${batchId}/${action}`, { method: "POST" });
}

export async function download(batchId, guard) {
  const response = await request(`/batches/${batchId}/download`);
  const blob = await response.blob();
  if (!guard()) return;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "复习手册.md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
