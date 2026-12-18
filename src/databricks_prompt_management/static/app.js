const state = { prompts: [], selected: null, versions: [], version: null };

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json", ...(options.headers || {}) }, ...options });
  if (!response.ok) {
    let detail = await response.text();
    try { detail = JSON.parse(detail).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  return response.status === 204 ? null : response.json();
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[char]));
}

function formatTime(value) { return value ? new Date(value).toLocaleString() : "—"; }
function formatMillis(value) { return value ? new Date(value).toLocaleString() : "—"; }

async function init() {
  const identity = await api("/api/v1/whoami");
  document.querySelector("#identity").textContent = `${identity.subject} · ${identity.role}`;
  bindNavigation(); bindDialog();
  await loadPrompts();
}

function bindNavigation() {
  document.querySelectorAll(".nav").forEach(button => button.addEventListener("click", async () => {
    document.querySelectorAll(".nav,.view").forEach(el => el.classList.remove("active"));
    button.classList.add("active");
    document.querySelector(`#${button.dataset.view}-view`).classList.add("active");
    if (button.dataset.view === "reviews") await loadReviews();
    if (button.dataset.view === "audit") await loadAudit();
    if (button.dataset.view === "admin") await loadRoles();
  }));
  document.querySelector("#prompt-search").addEventListener("input", renderPromptList);
  document.querySelector("#new-prompt").addEventListener("click", () => openPromptDialog());
  document.querySelector("#role-form").addEventListener("submit", assignRole);
}

async function loadPrompts(selectName = null) {
  state.prompts = await api("/api/v1/prompts");
  document.querySelector("#prompt-count").textContent = `${state.prompts.length} total`;
  renderPromptList();
  if (selectName) await selectPrompt(selectName);
}

function renderPromptList() {
  const query = document.querySelector("#prompt-search").value.toLowerCase();
  const rows = state.prompts.filter(item => item.name.toLowerCase().includes(query));
  const list = document.querySelector("#prompt-list");
  list.classList.remove("loading");
  list.innerHTML = rows.length ? rows.map(item => `
    <div class="prompt-item ${state.selected === item.name ? "active" : ""}" data-name="${escapeHtml(item.name)}">
      <strong>${escapeHtml(item.name)}</strong>
      <div class="prompt-meta"><span class="muted">v${item.latest_version}</span>${Object.entries(item.aliases).map(([a,v]) => `<span class="badge ${a === "production" ? "production" : ""}">${escapeHtml(a)} · v${v}</span>`).join("")}</div>
    </div>`).join("") : `<div class="empty-state"><p>No prompts found.</p></div>`;
  list.querySelectorAll(".prompt-item").forEach(row => row.addEventListener("click", () => selectPrompt(row.dataset.name)));
}

async function selectPrompt(name) {
  state.selected = name;
  state.versions = await api(`/api/v1/prompt-versions?name=${encodeURIComponent(name)}`);
  state.version = state.versions[0] || null;
  renderPromptList(); renderPromptDetail("versions");
}

function renderPromptDetail(tab = "versions") {
  const detail = document.querySelector("#prompt-detail");
  detail.className = "detail";
  detail.innerHTML = `
    <div class="detail-header"><div><h1>${escapeHtml(state.selected)}</h1><p><code>prompts:/${escapeHtml(state.selected)}@production</code></p></div>
      <div class="detail-actions"><button id="new-version">New version</button><button id="request-promotion" class="primary">Request promotion</button></div></div>
    <div class="tabs"><button class="tab ${tab === "versions" ? "active" : ""}" data-tab="versions">Versions</button><button class="tab ${tab === "compare" ? "active" : ""}" data-tab="compare">Compare</button><button class="tab ${tab === "playground" ? "active" : ""}" data-tab="playground">Playground</button></div>
    <div id="tab-content"></div>`;
  detail.querySelectorAll(".tab").forEach(button => button.addEventListener("click", () => renderPromptDetail(button.dataset.tab)));
  detail.querySelector("#new-version").addEventListener("click", () => openPromptDialog(state.version));
  detail.querySelector("#request-promotion").addEventListener("click", requestPromotion);
  if (tab === "versions") renderVersions();
  if (tab === "compare") renderCompare();
  if (tab === "playground") renderPlayground();
}

function renderVersions() {
  if (!state.version) return;
  const v = state.version;
  document.querySelector("#tab-content").innerHTML = `<div class="version-layout"><div class="panel">
    <div class="panel-heading"><h3>Version ${v.version}</h3><div class="aliases">${v.aliases.map(a => `<span class="badge ${a === "production" ? "production" : ""}">${escapeHtml(a)}</span>`).join("") || '<span class="muted">No aliases</span>'}</div></div>
    <div class="template">${escapeHtml(typeof v.template === "string" ? v.template : JSON.stringify(v.template, null, 2))}</div>
    <div class="metadata"><div><label>Commit message</label>${escapeHtml(v.commit_message || "—")}</div><div><label>Author</label>${escapeHtml(v.user_id || "—")}</div><div><label>Created</label>${formatMillis(v.creation_timestamp)}</div><div><label>Content hash</label><code>${escapeHtml(v.content_hash.slice(0, 12))}</code></div></div>
    <div class="metadata"><div><label>Version tags</label><code>${escapeHtml(JSON.stringify(v.tags))}</code></div><div><label>Model config</label><code>${escapeHtml(JSON.stringify(v.model_config || {}))}</code></div><div><label>Response format</label><code>${escapeHtml(JSON.stringify(v.response_format || {}))}</code></div></div>
  </div><aside class="panel"><div class="panel-heading"><h3>History</h3></div><div class="version-list">${state.versions.map(item => `<button class="version-button ${item.version === v.version ? "active" : ""}" data-version="${item.version}"><strong>Version ${item.version}</strong><span>${escapeHtml(item.commit_message || "No message")}</span></button>`).join("")}</div></aside></div>`;
  document.querySelectorAll(".version-button").forEach(button => button.addEventListener("click", () => { state.version = state.versions.find(v => v.version === Number(button.dataset.version)); renderVersions(); }));
}

function renderCompare() {
  const left = state.versions[1] || state.versions[0]; const right = state.versions[0];
  if (!right) return;
  document.querySelector("#tab-content").innerHTML = `<div class="panel"><div class="panel-heading"><h3>Compare immutable versions</h3></div><div class="diff-grid"><label>Version ${left.version}<textarea readonly>${escapeHtml(typeof left.template === "string" ? left.template : JSON.stringify(left.template, null, 2))}</textarea></label><label>Version ${right.version}<textarea readonly>${escapeHtml(typeof right.template === "string" ? right.template : JSON.stringify(right.template, null, 2))}</textarea></label></div></div>`;
}

function variables(template) {
  const text = typeof template === "string" ? template : JSON.stringify(template);
  return [...new Set([...text.matchAll(/{{\s*([A-Za-z_][A-Za-z0-9_]*)\s*}}/g)].map(match => match[1]))];
}
function renderPlayground() {
  const v = state.version; const vars = variables(v.template);
  document.querySelector("#tab-content").innerHTML = `<div class="playground"><div class="panel"><div class="panel-heading"><h3>Variables</h3><span class="muted">Version ${v.version}</span></div><div class="variable-fields">${vars.map(name => `<label>${escapeHtml(name)}<textarea rows="3" data-variable="${escapeHtml(name)}"></textarea></label>`).join("") || '<p class="muted">This prompt has no simple variables.</p>'}<button id="render-preview" class="primary">Render preview</button></div></div><div class="panel"><div class="panel-heading"><h3>Rendered prompt</h3></div><div id="preview-output" class="template">Enter values and render.</div></div></div>`;
  document.querySelector("#render-preview").addEventListener("click", () => {
    let value = JSON.stringify(v.template, null, 2);
    document.querySelectorAll("[data-variable]").forEach(field => { value = value.replaceAll(new RegExp(`{{\\s*${field.dataset.variable}\\s*}}`, "g"), field.value); });
    try { value = typeof v.template === "string" ? JSON.parse(value) : JSON.stringify(JSON.parse(value), null, 2); } catch (_) {}
    document.querySelector("#preview-output").textContent = value;
  });
}

function bindDialog() {
  document.querySelector("#prompt-form").addEventListener("submit", async event => {
    event.preventDefault(); const error = document.querySelector("#form-error"); error.textContent = "";
    try {
      const type = document.querySelector("#form-type").value;
      const raw = document.querySelector("#form-template").value;
      const payload = { name: document.querySelector("#form-name").value, template: type === "chat" ? JSON.parse(raw) : raw, commit_message: document.querySelector("#form-message").value || null, tags: JSON.parse(document.querySelector("#form-tags").value || "{}"), model_config: JSON.parse(document.querySelector("#form-config").value || "null"), response_format: JSON.parse(document.querySelector("#form-response").value || "null") };
      await api("/api/v1/prompt-versions", { method: "POST", body: JSON.stringify(payload) });
      document.querySelector("#prompt-dialog").close(); await loadPrompts(payload.name);
    } catch (e) { error.textContent = e.message; }
  });
}
function openPromptDialog(source = null) {
  document.querySelector("#dialog-title").textContent = source ? `Create version ${source.version + 1}` : "Create prompt";
  document.querySelector("#form-name").value = source?.name || ""; document.querySelector("#form-name").readOnly = Boolean(source);
  document.querySelector("#form-type").value = Array.isArray(source?.template) ? "chat" : "text";
  document.querySelector("#form-template").value = source ? (typeof source.template === "string" ? source.template : JSON.stringify(source.template, null, 2)) : "";
  document.querySelector("#form-message").value = ""; document.querySelector("#form-tags").value = JSON.stringify(source?.tags || {}); document.querySelector("#form-config").value = source?.model_config ? JSON.stringify(source.model_config, null, 2) : ""; document.querySelector("#form-response").value = source?.response_format ? JSON.stringify(source.response_format, null, 2) : ""; document.querySelector("#form-error").textContent = "";
  document.querySelector("#prompt-dialog").showModal();
}

async function requestPromotion() {
  const reason = prompt(`Why should version ${state.version.version} be promoted to production?`); if (reason === null) return;
  await api("/api/v1/change-requests", { method: "POST", body: JSON.stringify({ name: state.selected, version: state.version.version, alias: "production", reason, evidence: { content_hash: state.version.content_hash } }) });
  alert("Promotion review created.");
}

async function loadReviews() {
  const items = await api("/api/v1/change-requests"); const target = document.querySelector("#reviews-list"); target.classList.remove("loading");
  target.innerHTML = items.length ? items.map(item => `<div class="card"><div class="card-heading"><div><h3>${escapeHtml(item.name)} · version ${item.version} → ${escapeHtml(item.alias)}</h3><p>${escapeHtml(item.reason || "No rationale supplied")}</p><span class="muted">Requested by ${escapeHtml(item.requested_by)} · ${formatTime(item.created_at)}</span></div><span class="badge ${item.status}">${escapeHtml(item.status)}</span></div><div class="metadata"><div><label>Evidence</label><code>${escapeHtml(JSON.stringify(item.evidence))}</code></div>${item.decided_by ? `<div><label>Decision</label>${escapeHtml(item.decided_by)} · ${formatTime(item.decided_at)}</div>` : ""}</div>${item.status === "pending" ? `<div class="card-actions"><button data-decision="approved" data-id="${item.id}" class="primary">Approve</button><button data-decision="rejected" data-id="${item.id}" class="danger">Reject</button></div>` : item.status === "approved" ? `<div class="card-actions"><button data-promote="${item.id}" class="primary">Promote ${escapeHtml(item.alias)}</button></div>` : ""}</div>`).join("") : '<div class="empty-state"><p>No promotion reviews.</p></div>';
  target.querySelectorAll("[data-decision]").forEach(button => button.addEventListener("click", async () => { const reason = prompt(`Reason for ${button.dataset.decision}:`) || null; await api(`/api/v1/change-requests/${button.dataset.id}/${button.dataset.decision}`, { method: "POST", body: JSON.stringify({ reason }) }); await loadReviews(); }));
  target.querySelectorAll("[data-promote]").forEach(button => button.addEventListener("click", async () => { const item = items.find(row => row.id === button.dataset.promote); await api("/api/v1/aliases", { method: "PUT", body: JSON.stringify({ name: item.name, version: item.version, alias: item.alias, change_request_id: item.id, reason: item.reason }) }); await loadReviews(); await loadPrompts(); }));
}

async function loadAudit() {
  const items = await api("/api/v1/audit-events"); document.querySelector("#audit-list").innerHTML = items.map(item => `<tr><td>${formatTime(item.created_at)}</td><td><span class="badge">${escapeHtml(item.event_type)}</span></td><td>${escapeHtml(item.actor)}</td><td><strong>${escapeHtml(item.resource_id)}</strong><br><span class="muted">${escapeHtml(item.resource_type)}</span></td><td>${escapeHtml(item.reason || "—")}</td></tr>`).join("");
}

async function loadRoles() {
  const target = document.querySelector("#role-list");
  try {
    const items = await api("/api/v1/admin/roles");
    target.innerHTML = items.map(item => `<tr><td><strong>${escapeHtml(item.subject)}</strong></td><td><span class="badge">${escapeHtml(item.role)}</span></td><td>${escapeHtml(item.assigned_by)}</td><td>${formatTime(item.assigned_at)}</td></tr>`).join("");
    document.querySelector("#role-error").textContent = "";
  } catch (error) {
    target.innerHTML = ""; document.querySelector("#role-error").textContent = error.message;
  }
}

async function assignRole(event) {
  event.preventDefault(); const error = document.querySelector("#role-error"); error.textContent = "";
  try {
    await api("/api/v1/admin/roles", { method: "PUT", body: JSON.stringify({ subject: document.querySelector("#role-subject").value, role: document.querySelector("#role-value").value }) });
    document.querySelector("#role-subject").value = ""; await loadRoles();
  } catch (e) { error.textContent = e.message; }
}

init().catch(error => { document.body.innerHTML = `<main class="page"><div class="card"><h1>Prompt Management failed to load</h1><p class="error">${escapeHtml(error.message)}</p></div></main>`; });

