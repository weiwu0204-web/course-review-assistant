import { $, choices, option } from "./dom.js";
import { ApiError, json } from "./api.js";
import { changeBatch, download, loadBatches, refreshBatch, resetBatch, submitBatch } from "./handbook.js";
import { ask, buildBase, loadBases, resetStudy, selectBase } from "./study.js";

const AUTH_SYNC_KEY = "ppt_service_auth_sync";
let account = "", course = "", view = 0, session = 0, authGen = 0, signupMode = "closed";
let materials = [], providers = [];
const selected = new Set();

function notifyAuthChange() {
  try {
    const nonce = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    localStorage.setItem(AUTH_SYNC_KEY, nonce);
  } catch {}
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

function notice(text, error = false) {
  $("notice").textContent = text;
  $("notice").dataset.error = error;
  $("notice").hidden = !text;
}

function resetAccount() {
  account = "";
  session++;
  view++;
  course = "";
  materials = [];
  selected.clear();
  resetBatch();
  resetStudy();
  $("course").replaceChildren();
  $("materials").replaceChildren();
  $("account-name").textContent = "";
  $("stats").textContent = "";
  $("model-status").textContent = "";
  $("clear-model-key").hidden = true;
  $("model-tier-wrap").hidden = true;
  $("repair-option").hidden = true;
  $("model-form").reset();
  $("upload-form").reset();
  $("batch-form").reset();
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
          !["ask", "refresh-batch", "download", "retry-batch", "cancel-batch"].includes(control.id)) {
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
  if (status.configured) {
    const tierNote = status.tier ? ` · ${status.tier}` : "";
    $("model-status").textContent = `已绑定个人 Key：${status.provider_name}${tierNote}（${status.key_tail}）`;
    $("model-form").elements.provider_id.value = status.provider_id;
    paintProviderTiers();
    if (status.tier) $("model-form").elements.tier.value = status.tier;
  } else if (status.effective_mode === "byok_unconfigured") {
    $("model-status").textContent = "尚未绑定个人 API Key；生成手册或提问前请先保存你自己的 Key。";
  } else {
    $("model-status").textContent = "未绑定个人 API Key（当前使用演示预览或服务端默认配置）。";
  }
}

function paintMaterials() {
  for (const id of selected) if (!materials.some(row => row.id === id)) selected.delete(id);
  $("materials").replaceChildren(...materials.map(row => {
    const label = document.createElement("label");
    label.className = "item-check";
    const name = document.createElement("span");
    name.textContent = `${row.name} · v${row.revision}${row.kind === "exam" ? "（试题）" : ""}`;
    if (row.kind === "courseware") {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = row.id;
      box.checked = selected.has(row.id);
      box.addEventListener("change", () => box.checked ? selected.add(row.id) : selected.delete(row.id));
      label.append(box);
    }
    label.append(name);
    return label;
  }));
  const exams = materials.filter(row => row.kind === "exam");
  choices($("batch-form").elements.exam, exams, "不附试题", row => `${row.name} v${row.revision}`);
  paintUpload();
}

function paintUpload() {
  const form = $("upload-form");
  const kind = form.elements.kind.value;
  choices(form.elements.material, materials.filter(row => row.kind === kind), "添加新资料",
          row => `发布新版：${row.name} v${row.revision}`);
  form.elements.file.accept = kind === "exam" ? ".txt,.md,.pdf" : ".pptx,.pdf";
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
  if (!id) return;
  const guard = viewGuard();
  try {
    await Promise.all([loadMaterials(id, guard), loadBatches(id, guard), loadBases(id, guard)]);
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
  if (!selected.size) throw new Error("请至少勾选一份课件。");
  if (selected.size > 20) throw new Error("一次最多选择 20 份课件。");
  return [...selected];
}

async function enterWorkspace(username) {
  session++;
  account = username;
  $("login-panel").hidden = true;
  $("workspace").hidden = false;
  $("logout").hidden = false;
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

window.addEventListener("storage", event => {
  if (event.key === AUTH_SYNC_KEY) void restoreSession();
});

void (async () => {
  await loadAuthConfig();
  await restoreSession();
})();

bind("course-form", "submit", async form => {
  const expected = session;
  const value = await json("/courses", { method: "POST", body: { title: form.elements.title.value } });
  if (session !== expected) return;
  form.reset();
  await courses(value.id);
});

bind("course", "change", select => openCourse(select.value));
$("upload-form").elements.kind.addEventListener("change", paintUpload);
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
  const data = new FormData();
  data.set("file", form.elements.file.files[0]);
  data.set("base_revision", target?.revision ?? 0);
  data.set("kind", form.elements.kind.value);
  const root = `/courses/${cid}/materials`;
  try {
    const row = await json(target ? `${root}/${target.id}/revisions` : root, { method: "POST", body: data });
    if (!guard()) return;
    form.elements.file.value = "";
    if (row.kind === "courseware") selected.add(row.id);
    await loadMaterials(cid, guard);
    if (guard()) notice(`${row.name} 已发布 v${row.revision}。`);
  } catch (error) {
    if (guard()) {
      if (error.status === 409) await loadMaterials(cid, guard);
      throw error;
    }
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
  await loadBatches(cid, guard);
  if (!guard()) return;
  $("batch").value = result.id;
  await Promise.all([refreshBatch(result.id, guard, report), stats()]);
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
bind("download", "click", async button => {
  const batch = $("batch").value, guard = viewGuard();
  const active = () => guard() && $("batch").value === batch;
  try { await download(batch, active); }
  finally { if (active()) button.disabled = false; }
});

bind("build-kb", "click", async () => {
  const cid = course, guard = viewGuard();
  const materials = chosen();
  notice("正在读取并整理所选课件…");
  const built = await buildBase(cid, materials);
  if (!guard()) return;
  await Promise.all([loadBases(cid, guard, built.id), stats()]);
  if (guard()) notice("知识库已就绪。");
});

bind("kb", "change", () => selectBase(viewGuard()));
bind("ask-form", "submit", async form => {
  const question = form.elements.question.value.trim();
  if (!question) { $("ask").disabled = false; throw new Error("请输入问题。"); }
  if (!$("kb").value) return;
  const guard = viewGuard();
  await ask(question, guard);
  if (guard()) await stats();
});
