import { $, choices, option } from "./dom.js";
import { ApiError, json } from "./api.js";
import {
  changeBatch, closePreview, download, loadBatches, previewBatch, refreshBatch, resetBatch, setHandbookVisible, submitBatch,
} from "./handbook.js";
import { ask, buildBase, loadBases, resetStudy, selectBase, stopAsk } from "./study.js";

const AUTH_SYNC_KEY = "ppt_service_auth_sync";
const TABS = ["materials", "handbook", "study"];
let account = "", course = "", activeTab = "materials";
let view = 0, session = 0, authGen = 0, fileSelectionGen = 0, signupMode = "closed";
let materials = [], providers = [];
const selected = new Set();

function notifyAuthChange() {
  try {
    const nonce = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    localStorage.setItem(AUTH_SYNC_KEY, nonce);
  } catch {}
}

function notice(text, error = false) {
  $("notice").textContent = text;
  $("notice").dataset.error = error;
  $("notice").hidden = !text;
}

function setAuthMode(mode) {
  const isSignup = mode === "signup" && signupMode !== "closed";
  $("auth-title").textContent = isSignup ? "注册新账号" : "登录";
  $("auth-subtitle").textContent = isSignup
    ? "注册后即可拥有独立的课程空间、个人模型 Key 和问答记录。"
    : "登录后查看自己的课程、复习手册和问答记录。";
  $("login-form").hidden = isSignup;
  $("signup-form").hidden = !isSignup;
  $("tab-login").className = isSignup ? "secondary" : "";
  $("tab-signup").className = isSignup ? "" : "secondary";
}

function setActiveTab(tab) {
  activeTab = TABS.includes(tab) ? tab : "materials";
  for (const name of TABS) {
    const btn = $(`tab-${name}`);
    const on = name === activeTab;
    btn.setAttribute("aria-selected", String(on));
    btn.tabIndex = on ? 0 : -1;
    $(`panel-${name}`).hidden = !on;
  }
  setHandbookVisible(activeTab === "handbook" && !!course && !!account);
}

function closeSettingsDialog() {
  const dialog = $("settings-dialog");
  if (dialog?.open) dialog.close();
}

function openSettingsDialog() {
  const dialog = $("settings-dialog");
  if (dialog && !dialog.open) dialog.showModal();
}

function resetAccount() {
  closeSettingsDialog();
  account = "";
  session++;
  view++;
  course = "";
  materials = [];
  selected.clear();
  setHandbookVisible(false);
  resetBatch();
  resetStudy();
  $("course").replaceChildren();
  $("courseware-list").replaceChildren();
  $("exam-list").replaceChildren();
  $("account-avatar").textContent = "";
  $("account-avatar").hidden = true;
  $("account-name").textContent = "";
  $("stats").textContent = "";
  $("model-status").textContent = "";
  $("open-settings").textContent = "模型设置";
  $("open-settings").hidden = true;
  $("byok-banner").hidden = true;
  $("clear-model-key").hidden = true;
  $("model-tier-wrap").hidden = true;
  $("repair-option").hidden = true;
  $("course-form").hidden = true;
  $("selection-bar").hidden = true;
  $("model-form").reset();
  $("upload-form").reset();
  paintUpload();
  $("batch-form").reset();
  syncStyleOptions();
  $("ask-form").reset();
  $("course-form").reset();
  $("login-form").reset();
  $("signup-form").reset();
  for (const control of document.querySelectorAll("form button[type=submit], #build-kb")) {
    control.disabled = control.id === "ask";
  }
  $("workspace").hidden = true;
  $("logout").hidden = true;
  $("login-panel").hidden = false;
  setAuthMode("login");
}

function report(error) {
  if (error instanceof ApiError && error.status === 401 && account) {
    resetAccount();
    $("login-form").elements.username.focus();
    notice("登录已过期，请重新登录。", true);
  } else notice(error.message || "请求未完成，请稍后重试。", true);
}

function bind(id, eventName, work) {
  $(id).addEventListener(eventName, async event => {
    event.preventDefault();
    const activeSession = session;
    const control = event.submitter || (event.currentTarget.tagName === "BUTTON" ? event.currentTarget : null);
    if (control) control.disabled = true;
    notice("");
    try {
      await work(event.currentTarget);
    } catch (error) {
      if (session === activeSession) report(error);
    } finally {
      if (control && session === activeSession &&
          !["ask", "refresh-batch", "preview-batch", "download", "retry-batch", "cancel-batch"].includes(control.id)) {
        control.disabled = false;
      }
    }
  });
}

const viewGuard = () => {
  const target = view;
  return () => target === view && !!account;
};

async function stats() {
  const expected = session;
  const rollup = await json("/stats");
  if (expected === session) {
    $("stats").textContent = `手册任务 ${rollup.batch_count} · 知识库 ${rollup.kb_count} · 问答 ${rollup.qa_count}`;
  }
}

function paintProviderTiers() {
  const form = $("model-form");
  const current = providers.find(item => item.id === form.elements.provider_id.value);
  const tiers = current?.tiers || [];
  $("model-tier-wrap").hidden = !tiers.length;
  form.elements.tier.replaceChildren(...tiers.map(item => option(item.id, item.label)));
  if (current?.default_tier) form.elements.tier.value = current.default_tier;
}

async function refreshModelSettings(expected = session) {
  const [status, caps] = await Promise.all([json("/model-settings"), json("/capabilities")]);
  if (session !== expected) return;
  $("repair-option").hidden = !caps.auto_repair;
  $("clear-model-key").hidden = !status.configured;
  $("byok-banner").hidden = status.configured || status.effective_mode !== "byok_unconfigured";
  if (status.configured) {
    const tierNote = status.tier ? ` · ${status.tier}` : "";
    $("model-status").textContent = `已绑定个人 Key：${status.provider_name}${tierNote}（${status.key_tail}）`;
    $("open-settings").textContent = `模型：${status.provider_name}`;
    $("model-form").elements.provider_id.value = status.provider_id;
    paintProviderTiers();
    if (status.tier) $("model-form").elements.tier.value = status.tier;
  } else if (status.effective_mode === "byok_unconfigured") {
    $("model-status").textContent = "尚未绑定个人 API Key；生成手册或提问前请先保存你自己的 Key。";
    $("open-settings").textContent = "模型：待配置 Key";
  } else {
    $("model-status").textContent = "未绑定个人 API Key（当前使用演示预览或服务端默认配置）。";
    $("open-settings").textContent = "模型：默认/演示";
  }
}

function paintSelectionSummary() {
  const byId = new Map(materials.filter(row => row.kind === "courseware").map(row => [row.id, row]));
  const picked = [...selected].map(id => byId.get(id)).filter(Boolean);
  const count = picked.length;
  $("selection-bar").hidden = count === 0;
  const names = picked.slice(0, 3).map(r => `${r.name} v${r.revision}`).join("、");
  const suffix = count > 3 ? ` 等 ${count} 份课件` : "";
  const summary = count ? `已选 ${count} 份课件：${names}${suffix}` : "尚未勾选课件，请先在资料库中选择。";
  $("selection-summary").textContent = summary;
  $("handbook-selection").textContent = summary;
  $("study-selection").textContent = count
    ? `当前选中 ${count} 份课件可用于新建固定版本知识库。`
    : "新建知识库前，请先在资料库勾选至少 1 份课件。";
}

function paintMaterials() {
  for (const id of selected) if (!materials.some(row => row.id === id)) selected.delete(id);
  const coursewares = materials.filter(row => row.kind === "courseware");
  const exams = materials.filter(row => row.kind === "exam");

  if (!coursewares.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "暂无课件，请在上方上传 .pptx 或 .pdf 文件。";
    $("courseware-list").replaceChildren(empty);
  } else {
    $("courseware-list").replaceChildren(...coursewares.map(row => {
      const label = document.createElement("label");
      label.className = "item-check";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = row.id;
      box.checked = selected.has(row.id);
      box.addEventListener("change", () => {
        box.checked ? selected.add(row.id) : selected.delete(row.id);
        paintSelectionSummary();
      });
      const name = document.createElement("span");
      name.textContent = `${row.name} · v${row.revision}`;
      label.append(box, name);
      return label;
    }));
  }

  if (!exams.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "暂无试题（可选，支持 .txt / .md / .pdf）。";
    $("exam-list").replaceChildren(empty);
  } else {
    $("exam-list").replaceChildren(...exams.map(row => {
      const div = document.createElement("div");
      div.textContent = `${row.name} · v${row.revision}`;
      return div;
    }));
  }

  choices($("batch-form").elements.exam, exams, "不附试题", row => `${row.name} v${row.revision}`);
  $("exam-empty-hint").hidden = exams.length > 0;
  $("exam-mode-wrap").hidden = !$("batch-form").elements.exam.value;
  paintUpload();
  paintSelectionSummary();
}

function syncStyleOptions() {
  const form = $("batch-form");
  const isExercise = form.elements.template.value === "习题生成";
  for (const opt of form.elements.style.options) {
    if (opt.value === "表格化") {
      opt.disabled = isExercise;
      opt.hidden = isExercise;
    }
  }
  if (isExercise && form.elements.style.value === "表格化") {
    form.elements.style.value = "详细";
  }
}

function allowedExts(kind) {
  return kind === "exam" ? [".txt", ".md", ".pdf"] : [".pptx", ".pdf"];
}

function isAllowedFile(file, kind) {
  const lower = (file?.name || "").toLowerCase();
  return allowedExts(kind).some(ext => lower.endsWith(ext));
}

function validateSelectedFiles(files, kind, isRevision) {
  if (isRevision && files.length > 1) return "发布新版本时一次只能上传 1 个文件。";
  const invalid = files.find(f => !isAllowedFile(f, kind));
  if (invalid) return `${invalid.name} 格式不支持；当前用途仅支持 ${allowedExts(kind).join(" / ")} 文件。`;
  return "";
}

function paintUploadFile() {
  const form = $("upload-form");
  const files = [...(form.elements.file.files || [])];
  const kind = form.elements.kind.value;
  const isRevision = !!form.elements.material.value;
  if (files.length === 1) {
    const sizeMb = (files[0].size / (1024 * 1024)).toFixed(2);
    $("upload-file-name").textContent = `已选：${files[0].name}（${sizeMb} MB）`;
  } else if (files.length > 1) {
    const totalMb = (files.reduce((sum, f) => sum + f.size, 0) / (1024 * 1024)).toFixed(2);
    const preview = files.slice(0, 3).map(f => f.name).join("、");
    const more = files.length > 3 ? ` 等 ${files.length} 个文件` : "";
    $("upload-file-name").textContent = `已选 ${files.length} 个文件（共 ${totalMb} MB）：${preview}${more}`;
  } else {
    const extHint = kind === "exam" ? ".txt / .md / .pdf" : ".pptx / .pdf";
    $("upload-file-name").textContent = isRevision
      ? `发布新版仅支持单文件：${extHint}（不超过 50 MB）`
      : `支持批量选择 ${extHint}（单个不超过 50 MB）`;
  }
}

function paintUpload() {
  const form = $("upload-form");
  const kind = form.elements.kind.value;
  const prevTarget = form.elements.material.value;
  choices(form.elements.material, materials.filter(row => row.kind === kind), "添加新资料",
          row => `发布新版：${row.name} v${row.revision}`);
  if (prevTarget && [...form.elements.material.options].some(o => o.value === prevTarget)) {
    form.elements.material.value = prevTarget;
  }
  syncUploadMode();
}

function syncUploadMode(clearExisting = false) {
  const form = $("upload-form");
  const kind = form.elements.kind.value;
  const isRevision = !!form.elements.material.value;
  form.elements.file.accept = allowedExts(kind).join(",");
  form.elements.file.multiple = !isRevision;
  const curFiles = [...(form.elements.file.files || [])];
  if (clearExisting || validateSelectedFiles(curFiles, kind, isRevision)) {
    form.elements.file.value = "";
    fileSelectionGen++;
  }
  paintUploadFile();
}

async function loadMaterials(cid, guard) {
  const rows = await json("/courses/" + cid + "/materials");
  if (!guard()) return;
  materials = rows;
  paintMaterials();
}

async function openCourse(id) {
  view++;
  course = id;
  materials = [];
  selected.clear();
  resetBatch();
  resetStudy();
  paintMaterials();
  $("course-tools").hidden = !id;
  $("course-empty").hidden = !!id;
  setActiveTab(activeTab);
  if (!id) return;
  const guard = viewGuard();
  try {
    await Promise.all([loadMaterials(id, guard), loadBatches(id, guard, report), loadBases(id, guard)]);
  } catch (error) {
    if (guard()) throw error;
  }
}

async function courses(preferred) {
  const current = session;
  const rows = await json("/courses");
  if (session !== current) return;
  $("course").replaceChildren(...rows.map(row => option(row.id, row.title)));
  $("course").value = rows.some(row => row.id === preferred) ? preferred : rows[0]?.id ?? "";
  await openCourse($("course").value);
}

function chosen() {
  if (!selected.size) throw new Error("请先在资料库至少勾选一份课件。");
  if (selected.size > 20) throw new Error("一次最多选择 20 份课件。");
  return [...selected];
}

async function enterWorkspace(username) {
  session++;
  account = username;
  $("login-panel").hidden = true;
  $("workspace").hidden = false;
  $("open-settings").hidden = false;
  $("logout").hidden = false;
  $("account-avatar").textContent = (account[0] || "U").toUpperCase();
  $("account-avatar").hidden = false;
  $("account-name").textContent = account;
  const expected = session;
  const providerList = await json("/model-providers");
  if (session === expected) {
    providers = providerList.providers || [];
    $("model-form").elements.provider_id.replaceChildren(...providers.map(p => option(p.id, p.name)));
    paintProviderTiers();
  }
  await Promise.all([courses(), stats(), refreshModelSettings(expected)]);
}

async function loadAuthConfig() {
  try {
    const cfg = await json("/auth-config");
    signupMode = cfg.signup_mode || "closed";
  } catch {
    signupMode = "closed";
  }
  const enabled = signupMode !== "closed";
  $("auth-tabs").hidden = !enabled;
  const inviteInput = $("signup-form").elements.invite_code;
  $("signup-invite-wrap").hidden = signupMode !== "invite";
  inviteInput.required = signupMode === "invite";
  if (!enabled) setAuthMode("login");
}

async function restoreSession() {
  const gen = ++authGen;
  try {
    const me = await json("/sessions/current");
    if (gen !== authGen) return;
    if (me?.username) {
      if (account && account !== me.username) resetAccount();
      if (account !== me.username) await enterWorkspace(me.username);
    }
  } catch (error) {
    if (gen !== authGen) return;
    if (error instanceof ApiError && error.status === 401) {
      if (account) resetAccount();
      return;
    }
    notice(error.message || "暂时无法连接服务，请稍后刷新重试。", true);
  }
}

$("tab-login").addEventListener("click", () => { authGen++; notice(""); setAuthMode("login"); });
$("tab-signup").addEventListener("click", () => { authGen++; notice(""); setAuthMode("signup"); });
$("open-settings").addEventListener("click", openSettingsDialog);
$("banner-settings").addEventListener("click", openSettingsDialog);
$("close-settings").addEventListener("click", closeSettingsDialog);
$("settings-dialog").addEventListener("close", () => { $("model-form").elements.api_key.value = ""; });
$("toggle-new-course").addEventListener("click", () => {
  const form = $("course-form");
  form.hidden = !form.hidden;
  if (!form.hidden) form.elements.title.focus();
});

for (const name of TABS) {
  $(`tab-${name}`).addEventListener("click", () => setActiveTab(name));
}
$("workspace-tabs").addEventListener("keydown", event => {
  if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
  const from = event.target?.closest?.("[data-tab]")?.dataset.tab || activeTab;
  const idx = TABS.indexOf(from);
  const next = TABS[(idx + (event.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length];
  event.preventDefault();
  setActiveTab(next);
  $(`tab-${next}`).focus();
});

const dropzone = $("upload-dropzone");
const fileInput = $("upload-form").elements.file;
let dragDepth = 0;
fileInput.addEventListener("change", () => {
  fileSelectionGen++;
  const form = $("upload-form");
  const files = [...(fileInput.files || [])];
  const err = validateSelectedFiles(files, form.elements.kind.value, !!form.elements.material.value);
  if (err) {
    fileInput.value = "";
    notice(err, true);
  }
  paintUploadFile();
});
dropzone.addEventListener("dragenter", event => {
  event.preventDefault();
  dragDepth++;
  dropzone.classList.add("dragover");
});
dropzone.addEventListener("dragover", event => event.preventDefault());
dropzone.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) dropzone.classList.remove("dragover");
});
dropzone.addEventListener("drop", event => {
  event.preventDefault();
  dragDepth = 0;
  dropzone.classList.remove("dragover");
  const files = [...(event.dataTransfer?.files || [])];
  if (!files.length) return;
  const form = $("upload-form");
  const err = validateSelectedFiles(files, form.elements.kind.value, !!form.elements.material.value);
  if (err) {
    notice(err, true);
    return;
  }
  const dt = new DataTransfer();
  for (const f of files) dt.items.add(f);
  fileInput.files = dt.files;
  fileSelectionGen++;
  notice("");
  paintUploadFile();
});
$("batch-form").elements.template.addEventListener("change", syncStyleOptions);
syncStyleOptions();

$("select-all-cw").addEventListener("click", () => {
  for (const row of materials) if (row.kind === "courseware") selected.add(row.id);
  paintMaterials();
});
for (const id of ["select-none-cw", "clear-selection"]) {
  $(id).addEventListener("click", () => { selected.clear(); paintMaterials(); });
}
$("go-handbook").addEventListener("click", () => {
  setActiveTab("handbook");
  $("new-batch-box").open = true;
});
for (const id of ["edit-selection-handbook", "edit-selection-study"]) {
  $(id).addEventListener("click", () => setActiveTab("materials"));
}
$("batch-form").elements.exam.addEventListener("change", event => {
  $("exam-mode-wrap").hidden = !event.target.value;
});
$("stop-ask").addEventListener("click", stopAsk);

bind("login-form", "submit", async form => {
  const gen = ++authGen;
  const data = Object.fromEntries(new FormData(form));
  const login = await json("/sessions?transport=cookie", { method: "POST", body: data });
  if (gen !== authGen) return;
  form.reset();
  notifyAuthChange();
  await enterWorkspace(login.username || data.username.toLowerCase());
});

bind("signup-form", "submit", async form => {
  const gen = ++authGen;
  const data = Object.fromEntries(new FormData(form));
  if (data.password !== data.confirm) throw new Error("两次输入的密码不一致。");
  const payload = { username: data.username, password: data.password };
  if (signupMode === "invite") payload.invite_code = data.invite_code || "";
  const created = await json("/accounts", { method: "POST", body: payload });
  if (gen !== authGen) return;
  form.reset();
  setAuthMode("login");
  $("login-form").elements.username.value = created.username;
  $("login-form").elements.password.value = "";
  $("login-form").elements.password.focus();
  notice(`账号 ${created.username} 注册成功，请输入密码登录。`);
});

bind("logout", "click", async () => {
  const gen = ++authGen;
  try {
    await json("/sessions/current", { method: "DELETE" });
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 401)) {
      if (gen === authGen) $("logout").disabled = false;
      throw error;
    }
  }
  if (gen !== authGen) return;
  resetAccount();
  notifyAuthChange();
  $("logout").disabled = false;
  $("login-form").elements.username.focus();
});

bind("course-form", "submit", async form => {
  const expected = session;
  const value = await json("/courses", { method: "POST", body: { title: form.elements.title.value } });
  if (session !== expected) return;
  form.reset();
  form.hidden = true;
  await courses(value.id);
});

bind("course", "change", select => openCourse(select.value));
$("upload-form").elements.kind.addEventListener("change", () => { paintUpload(); syncUploadMode(true); });
$("upload-form").elements.material.addEventListener("change", () => syncUploadMode(true));
$("model-form").elements.provider_id.addEventListener("change", paintProviderTiers);

bind("model-form", "submit", async form => {
  const expected = session;
  await json("/model-settings", {
    method: "PUT",
    body: {
      provider_id: form.elements.provider_id.value,
      tier: form.elements.tier.value || "",
      api_key: form.elements.api_key.value,
    },
  });
  if (session !== expected) return;
  form.elements.api_key.value = "";
  await refreshModelSettings(expected);
  if (session !== expected) return;
  closeSettingsDialog();
  notice("个人 API Key 已加密保存。");
});

bind("clear-model-key", "click", async button => {
  const expected = session;
  await json("/model-settings", { method: "DELETE" });
  if (session !== expected) return;
  button.disabled = false;
  await refreshModelSettings(expected);
  notice("已清除个人 API Key。");
});

bind("upload-form", "submit", async form => {
  if (!course) return;
  const cid = course, guard = viewGuard();
  const target = materials.find(row => row.id === form.elements.material.value);
  const files = [...(form.elements.file.files || [])];
  if (!files.length) return;
  const kind = form.elements.kind.value;
  const validationError = validateSelectedFiles(files, kind, !!target);
  if (validationError) throw new Error(validationError);
  const batchSelectionGen = fileSelectionGen;
  const root = `/courses/${cid}/materials`;
  let okCount = 0;
  let lastRow = null;
  const failures = [];
  const failedFiles = [];
  for (let i = 0; i < files.length; i++) {
    if (!guard()) return;
    const file = files[i];
    notice(files.length > 1 ? `正在上传 (${i + 1}/${files.length})：${file.name}…` : `正在上传 ${file.name}…`);
    const data = new FormData();
    data.set("file", file);
    data.set("base_revision", target?.revision ?? 0);
    data.set("kind", kind);
    try {
      const row = await json(target ? `${root}/${target.id}/revisions` : root, { method: "POST", body: data });
      if (!guard()) return;
      okCount++;
      lastRow = row;
      if (row.kind === "courseware") selected.add(row.id);
    } catch (error) {
      if (!guard()) return;
      if (error instanceof ApiError && error.status === 401) throw error;
      if (files.length === 1) {
        if (error.status === 409) await loadMaterials(cid, guard);
        throw error;
      }
      failures.push(`${file.name}：${error.message || "上传失败"}`);
      failedFiles.push(file);
    }
  }
  if (!guard()) return;
  if (batchSelectionGen === fileSelectionGen) {
    if (failedFiles.length) {
      const dt = new DataTransfer();
      for (const f of failedFiles) dt.items.add(f);
      form.elements.file.files = dt.files;
    } else {
      form.elements.file.value = "";
    }
    paintUploadFile();
  }
  await loadMaterials(cid, guard);
  if (!guard()) return;
  if (failures.length) {
    notice(`成功上传 ${okCount} 份，失败 ${failures.length} 份（已保留失败文件可直接重试）：${failures.join("；")}`, true);
  } else if (files.length === 1 && lastRow) {
    notice(`${lastRow.name} 已发布 v${lastRow.revision}。`);
  } else {
    notice(`已批量上传 ${okCount} 份资料。`);
  }
});

bind("batch-form", "submit", async form => {
  const cid = course, guard = viewGuard();
  const payload = {
    materials: chosen(), exam: form.elements.exam.value || null, exam_mode: form.elements.exam_mode.value,
    template: form.elements.template.value, style: form.elements.style.value,
    use_vision: form.elements.use_vision.checked, enable_repair: form.elements.enable_repair.checked,
  };
  const result = await submitBatch(cid, payload);
  if (!guard()) return;
  $("new-batch-box").open = false;
  await Promise.all([loadBatches(cid, guard, report, result.id), stats()]);
  if (guard()) notice("复习手册任务已提交，正在后台排队生成。");
});

bind("batch", "change", select => refreshBatch(select.value, viewGuard(), report));
bind("refresh-batch", "click", () => refreshBatch($("batch").value, viewGuard(), report));
for (const [id, action] of [["retry-batch", "retry"], ["cancel-batch", "cancel"]]) {
  bind(id, "click", async () => {
    const batch = $("batch").value, guard = viewGuard();
    try { await changeBatch(batch, action); }
    finally { if (guard() && $("batch").value === batch) await refreshBatch(batch, guard, report); }
  });
}
bind("preview-batch", "click", async () => {
  const batch = $("batch").value, guard = viewGuard();
  await previewBatch(batch, () => guard() && $("batch").value === batch);
});
$("close-preview").addEventListener("click", closePreview);
bind("download", "click", async button => {
  const batch = $("batch").value, guard = viewGuard();
  const active = () => guard() && $("batch").value === batch;
  try { await download(batch, active); }
  finally { if (active()) button.disabled = false; }
});

async function handleBuildKb() {
  const cid = course, guard = viewGuard();
  const picked = chosen();
  notice("正在读取并整理所选课件…");
  const built = await buildBase(cid, picked);
  if (!guard()) return;
  setActiveTab("study");
  await Promise.all([loadBases(cid, guard, built.id), stats()]);
  if (guard()) notice("知识库已就绪，现在可以直接提问。");
}
bind("build-kb", "click", handleBuildKb);
bind("go-build-kb", "click", handleBuildKb);

bind("kb", "change", () => selectBase(viewGuard()));
bind("ask-form", "submit", async form => {
  const question = form.elements.question.value.trim();
  if (!question) { $("ask").disabled = false; throw new Error("请输入问题。"); }
  if (!$("kb").value) return;
  const guard = viewGuard();
  await ask(question, guard);
  if (guard()) await stats();
});

window.addEventListener("storage", event => {
  if (event.key === AUTH_SYNC_KEY) void restoreSession();
});

void (async () => {
  await loadAuthConfig();
  await restoreSession();
})();
