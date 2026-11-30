import {
  $, icon, refreshIcons, escape, markdown, button, iconButton, empty, date,
  documentTypes, sources, documentCard, jobCard, matchCard,
} from "./components.js";
import { renderCommandGuide } from "./command-guide.js";

const API = "/career/api";
const pages = {
  assistant: ["AI Assistant", "message-square"],
  documents: ["My Documents", "files"],
  jobs: ["Saved Jobs", "bookmark"],
  applications: ["Application Tracker", "layout-list"],
  guide: ["Command Guide", "file-text"],
};
const shortcuts = [
  ["Find Jobs", "Discover relevant job opportunities.", "search", "find", ""],
  ["Tailor My CV", "Create a job-specific CV.", "file-pen-line", "cv", "blue"],
  ["Analyze My Skills", "Compare your profile with job requirements.", "scan-line", "match", "teal"],
  ["Write a Cover Letter", "Generate a personalized cover letter.", "mail", "letter", "amber"],
];
const commands = {
  cv: ["/generate cv", "Tailor my CV"],
  match: ["/match", "Analyze my skills"],
  letter: ["/generate letter", "Write a cover letter"],
  submit: ["/submit", "Review simulated application"],
};
const state = {
  page: "assistant", id: null, overview: { conversations: [], documents: [], jobs: [] },
  thread: { events: [], busy: false, pending: null, status: "" },
  attachment: null, poll: null, filter: "", loggedIn: false, starting: false,
};

async function api(path = "", options = {}) {
  const headers = options.body && !(options.body instanceof FormData)
    ? { "Content-Type": "application/json" } : undefined;
  const response = await fetch(API + path, { credentials: "same-origin", cache: "no-store", ...options, headers });
  if (response.status === 401) {
    loginDialog();
    throw new Error("Sign in to continue.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : "This action could not be completed.");
  }
  return response.status === 204 ? null : response.json();
}

const json = (method, value) => ({ method, body: JSON.stringify(value) });
const path = () => `/conversations/${state.id}`;
const latest = (kind) => state.thread.events.findLast((event) => event.kind === kind);
const currentJob = () => latest("selected")?.job;
const documentById = (id) => state.overview.documents.find((doc) => doc.id === id);
const jobById = (id) => state.overview.jobs.find((job) => job.id === id);
const jobWithState = (job) => ({ ...job, ...jobById(job.id) });

function toast(message) {
  const node = $("toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 4800);
}

function showDialog(title, html) {
  $("dialog-title").textContent = title;
  $("dialog-body").innerHTML = html;
  if (!$("dialog").open) $("dialog").showModal();
  refreshIcons();
}

function loginDialog() {
  showDialog("Sign in to CareerPilot", `<form id="login-form">
    <label>Username<input name="username" required autocomplete="username"></label>
    <label>Password<input name="password" type="password" required autocomplete="current-password"></label>
    <div id="login-error" role="alert"></div><button class="primary-button">Sign in</button></form>`);
  $("login-form").onsubmit = async (event) => {
    event.preventDefault();
    const response = await fetch("/login", {
      method: "POST", body: new URLSearchParams(new FormData(event.currentTarget)), credentials: "same-origin",
    });
    if (response.ok) window.location.reload();
    else $("login-error").textContent = "Sign-in failed. Check your username and password.";
  };
}

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("career-theme", theme);
  $("theme").innerHTML = theme === "dark" ? `${icon("sun")} <span>Light mode</span>` :
    `${icon("moon")} <span>Dark mode</span>`;
  refreshIcons();
}

function sidebar(open) {
  const small = window.matchMedia("(max-width: 900px)").matches;
  $("shell").classList.toggle(small ? "mobile-open" : "collapsed", small ? open : !open);
  $("sidebar-open").setAttribute("aria-expanded", String(open));
}

function setPage(page, closeMenu = true) {
  if (!pages[page]) return;
  state.page = page;
  const [title, symbol] = pages[page];
  $("page-title").textContent = title;
  $("page-icon").outerHTML = `<i id="page-icon" data-lucide="${symbol}"></i>`;
  $("assistant").hidden = page !== "assistant";
  $("page").hidden = page === "assistant";
  for (const item of document.querySelectorAll("[data-page]")) {
    item.classList.toggle("active", item.dataset.page === page);
    if (item.dataset.page === page) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  if (closeMenu && window.matchMedia("(max-width: 900px)").matches) sidebar(false);
  renderPage();
}

function historyGroup(when) {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const yesterday = new Date(today); yesterday.setDate(today.getDate() - 1);
  const week = new Date(today); week.setDate(today.getDate() - 7);
  const stamp = new Date(when);
  if (stamp >= today) return "Today";
  if (stamp >= yesterday) return "Yesterday";
  if (stamp >= week) return "Previous 7 Days";
  return "Earlier";
}

function renderHistory() {
  const threads = state.overview.conversations.filter((item) => item.title.toLowerCase().includes(state.filter));
  const groups = new Map();
  for (const item of threads) {
    const name = historyGroup(item.updated);
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(item);
  }
  $("history").innerHTML = [...groups.entries()].map(([title, items]) => `<h3>${title}</h3>${
    items.map((item) => `<div class="history-item ${state.id === item.id ? "current" : ""}">
      <button data-action="open-chat" data-value="${item.id}" title="${escape(item.title)}">${escape(item.title)}</button>
      ${iconButton("Conversation options", "ellipsis", "chat-options", item.id)}
    </div>`).join("")
  }`).join("") || `<p class="history-empty">${state.filter ? "No matching conversations." : "Your conversations will appear here."}</p>`;
}

function renderTracker() {
  const rows = state.overview.jobs.filter((job) => job.stage && (job.saved || job.stage !== "Saved"));
  if (!rows.length) return empty("layout-list", "No applications to track", "Save a job or analyze a posting to start tracking your progress.");
  return `<div class="table-wrap"><table class="tracker"><thead><tr>
    <th>Job</th><th>Status</th><th>Documents</th><th>Application date</th><th></th></tr></thead><tbody>${
    rows.map((job) => `<tr>
      <td><strong>${escape(job.title)}</strong><small>${escape(job.company)}</small></td>
      <td><span class="pill ${job.stage === "Submitted" ? "positive" : ""}">${escape(job.stage)}</span></td>
      <td>${(job.documents ?? []).map((id) => documentById(id)).filter(Boolean).map((doc) =>
        button(documentTypes[doc.type], "file-text", "preview", doc.id)).join("")}</td>
      <td>${escape(date(job.submitted) || "Pending")}</td>
      <td>${job.stage !== "Submitted" ? button("Open job", "message-square", "select-job", job.id) : ""}</td></tr>`).join("")
  }</tbody></table></div>`;
}

function renderPage() {
  $("context-label").textContent = state.page === "assistant" ? currentJob()?.title ?? "" : "";
  const [title] = pages[state.page];
  if (state.page === "assistant") {
    renderMessages();
    return;
  }
  const descriptions = {
    documents: "Access your uploaded CVs and job-specific drafts.",
    jobs: "Return to opportunities you want to pursue.",
    applications: "Track your progress from saved job to simulated submission.",
    guide: "Use shortcuts directly in the AI Assistant chat.",
  };
  let content;
  if (state.page === "documents") {
    content = state.overview.documents.length ? `<div class="document-grid">${state.overview.documents.map(documentCard).join("")}</div>` :
      empty("files", "No documents yet", "Upload a CV or create a draft in the assistant.");
  } else if (state.page === "jobs") {
    const saved = state.overview.jobs.filter((job) => job.saved);
    content = saved.length ? `<div class="job-grid">${saved.map((job) => jobCard(job, job.id === currentJob()?.id)).join("")}</div>` :
      empty("bookmark", "No saved jobs yet", "Save a result from the assistant to see it here.");
  } else if (state.page === "guide") {
    content = renderCommandGuide();
  } else {
    content = renderTracker();
  }
  $("page").innerHTML = `<div class="page-inner"><header class="page-heading"><div><h1>${title}</h1>
    <p>${descriptions[state.page]}</p></div>
    ${state.page === "documents" ? button("Upload CV", "upload", "upload", "", "primary-button") : ""}
    </header>${content}</div>`;
  refreshIcons();
}

function renderMessage(event) {
  if (event.kind === "message") {
    if (event.role === "user") return `<div class="message-row user"><div class="message-body">${escape(event.text)}</div></div>`;
    const after = state.thread.events.indexOf(event) > state.thread.events.findLastIndex((item) => item.kind === "message" && item.role === "user");
    return `<div class="message-row"><span class="message-avatar">${icon("sparkles")}</span><div class="message-body">
      <div class="markdown">${markdown(event.text)}</div><div class="message-tools">
      ${iconButton("Copy response", "copy", "copy", event.id)}
      ${after && event === latest("message") && !state.thread.busy && canRegenerate()
        ? iconButton("Regenerate", "rotate-ccw", "regenerate") : ""}
      </div></div></div>`;
  }
  if (event.kind === "jobs") return `<section><h2 class="result-heading">Job search results</h2>
    <div class="job-grid">${event.jobs.map((job) => jobCard(jobWithState(job), job.id === currentJob()?.id)).join("")}</div></section>`;
  if (event.kind === "selected") return `<article class="card"><div class="card-title"><h2>${escape(event.job.title)}</h2><span class="pill selected">Selected job</span></div>
    <p>${escape([event.job.company, sources[event.job.site]].filter(Boolean).join(" / "))}</p>
    <details><summary>Job description</summary><div class="markdown">${markdown(event.description)}</div></details>
    ${event === latest("selected") ? `<div class="card-actions">${button("Analyze skills", "scan-line", "shortcut", "match")}
      ${button("Tailor CV", "file-pen-line", "shortcut", "cv")}
      ${button("Write cover letter", "mail", "shortcut", "letter")}</div>` : ""}</article>`;
  if (event.kind === "match") return matchCard(event);
  if (["draft", "attachment"].includes(event.kind)) {
    const doc = documentById(event.document);
    if (!doc) return "";
    if (event.kind === "attachment") return `<div class="message-row user">${button(doc.name, "paperclip", "preview", doc.id)}</div>`;
    return `<section>${documentCard(doc)}${canApply() && event.document === latest("draft")?.document ?
      `<div class="card-actions">${button("Review application", "clipboard-check", "shortcut", "submit", "primary-button")}</div>` : ""}</section>`;
  }
  if (event.kind === "decision") {
    const open = state.thread.pending === event.request_id;
    return `<article class="card"><div class="markdown">${markdown(event.text)}</div>
      ${open ? `<div class="card-actions">${event.actions.map((item) =>
        button(item.name === "ask_approve" ? "Approve and submit" : item.name === "ask_reject" ? "Reject" : item.label,
          item.name === "ask_approve" ? "check" : "x", "decision", `${event.request_id}:${item.name}`,
          item.name === "ask_approve" ? "primary-button" : "ghost-button")).join("")}</div>` :
      '<p class="muted">Review closed</p>'}</article>`;
  }
  return "";
}

function canApply() {
  const job = currentJob();
  if (!job || jobWithState(job).stage === "Submitted") return false;
  return state.thread.application_ready === true;
}

function canRegenerate() {
  const text = state.thread.events.findLast((event) => event.role === "user")?.text;
  return !!text && !/submit|application|^\//i.test(text);
}

function renderMessages() {
  const view = $("chat-scroll");
  const nearBottom = view.scrollHeight - view.scrollTop - view.clientHeight < 140;
  const html = state.thread.events.map(renderMessage).join("");
  $("welcome").hidden = state.thread.events.length > 0 || state.thread.busy;
  if ($("messages").rendered !== html) {
    $("messages").rendered = html;
    $("messages").innerHTML = html;
  }
  const busy = state.thread.busy || state.starting;
  $("send").hidden = busy;
  $("stop").hidden = !state.thread.busy;
  $("activity").hidden = !busy;
  const status = `<span aria-hidden="true">${icon("loader-circle")}</span><span>${escape(state.thread.status || "Working on your request...")}</span>`;
  if ($("activity").dataset.status !== status) {
    $("activity").dataset.status = status;
    $("activity").innerHTML = status;
  }
  refreshIcons();
  if (nearBottom) view.scrollTop = view.scrollHeight;
}

async function refreshOverview() {
  state.overview = await api();
  state.loggedIn = state.overview.authenticated;
  renderHistory();
  renderPage();
}

async function refreshThread() {
  const id = state.id;
  if (!id) return;
  const thread = await api(path());
  if (id !== state.id) return;
  const lastId = state.thread.events.at(-1)?.id;
  const changed = lastId !== thread.events.at(-1)?.id || state.thread.busy !== thread.busy;
  state.thread = thread;
  if (changed) await refreshOverview();
  else if (state.page === "assistant") renderMessages();
  if (thread.busy && id === state.id) schedule();
}

function schedule() {
  clearTimeout(state.poll);
  state.poll = setTimeout(() => refreshThread().catch((error) => toast(error.message)), 450);
}

async function openThread(id) {
  clearTimeout(state.poll);
  state.id = id;
  localStorage.setItem("career-last-conversation", id);
  state.thread = { events: [], busy: false, pending: null };
  setPage("assistant");
  renderHistory();
  await refreshThread();
  $("chat-scroll").scrollTop = $("chat-scroll").scrollHeight;
}

async function ensureThread() {
  if (!state.id) {
    const { id } = await api("/conversations", { method: "POST" });
    await openThread(id);
    await refreshOverview();
  }
}

async function start(suffix, options) {
  if (state.starting || state.thread.busy) throw new Error("Wait for the current action to finish.");
  state.starting = true;
  renderPage();
  try {
    await ensureThread();
    await api(path() + suffix, options);
    state.thread.busy = true;
    schedule();
  } finally {
    state.starting = false;
    renderPage();
  }
}

async function send(text, label) {
  if (text.trim().toLowerCase() === "/new") {
    await createThread();
    return;
  }
  setPage("assistant");
  await start("/messages", json("POST", { text, label }));
}

async function upload(file) {
  const data = new FormData();
  data.append("file", file);
  setPage("assistant");
  await start("/attachment", { method: "POST", body: data });
}

function setAttachment(file) {
  state.attachment = file;
  $("file-chip").hidden = !file;
  $("file-chip").innerHTML = file
    ? `${icon("file-text")}<span>${escape(file.name)}</span>${iconButton("Remove attachment", "x", "remove-file")}` : "";
  refreshIcons();
}

async function preview(id) {
  const doc = await api(`/documents/${id}`);
  showDialog(doc.name, `<div class="markdown">${markdown(doc.preview)}</div>
    <div class="card-actions"><a class="ghost-button" href="${API}/documents/${id}/download">${icon("download")} Download original</a></div>`);
}

async function action(name, value) {
  if (name === "shortcut") {
    if (value === "find") {
      $("prompt").value = "Find jobs for ";
      $("prompt").focus();
    } else await send(...commands[value]);
  } else if (name === "open-chat") {
    await openThread(value);
  } else if (name === "chat-options") {
    const thread = state.overview.conversations.find((item) => item.id === value);
    showDialog("Conversation options", `<form id="rename-form"><label>Name<input id="rename" value="${escape(thread.title)}" maxlength="100" required></label>
      <div class="card-actions">${button("Delete", "trash-2", "delete-chat", value)}<button class="primary-button">Rename</button></div></form>`);
    $("rename-form").onsubmit = async (event) => {
      event.preventDefault();
      try {
        await api(`/conversations/${value}`, json("PATCH", { title: $("rename").value }));
        $("dialog").close();
        await refreshOverview();
      } catch (error) { toast(error.message); }
    };
  } else if (name === "delete-chat") {
    showDialog("Delete conversation?", `<p>Its messages and conversation context will be removed.</p>
      <div class="card-actions">${button("Delete conversation", "trash-2", "confirm-chat-delete", value, "primary-button")}</div>`);
  } else if (name === "confirm-chat-delete") {
    await api(`/conversations/${value}`, { method: "DELETE" });
    $("dialog").close();
    if (state.id === value) {
      state.id = null;
      state.thread = { events: [], busy: false };
      localStorage.removeItem("career-last-conversation");
    }
    await refreshOverview();
  } else if (name === "upload") {
    $("file").dataset.immediate = "true";
    $("file").click();
  } else if (name === "remove-file") {
    setAttachment(null);
  } else if (name === "save-job") {
    const result = await api(`/jobs/${value}`, json("PUT", { saved: !jobById(value)?.saved }));
    await refreshOverview();
    toast(result.saved ? "Job saved." : "Job removed from saved jobs.");
  } else if (["select-job", "analyze-job", "tailor-job"].includes(name)) {
    setPage("assistant");
    await start("/job", json("POST", { job: value, operation: name.split("-")[0] }));
  } else if (name === "decision") {
    const [request_id, choice] = value.split(":");
    await api(path() + "/decision", json("POST", { request_id, action: choice }));
    schedule();
  } else if (name === "preview") {
    await preview(value);
  } else if (name === "use-cv") {
    $("dialog").close();
    setPage("assistant");
    await start(`/use-cv/${value}`, { method: "POST" });
  } else if (name === "delete-document") {
    showDialog("Delete document?", `<p>This removes the document from your library.</p>
      <div class="card-actions">${button("Delete document", "trash-2", "confirm-doc-delete", value, "primary-button")}</div>`);
  } else if (name === "confirm-doc-delete") {
    await api(`/documents/${value}`, { method: "DELETE" });
    $("dialog").close();
    await refreshOverview();
  } else if (name === "copy") {
    const event = state.thread.events.find((item) => item.id === value);
    if (event) await navigator.clipboard.writeText(event.text);
    toast("Copied.");
  } else if (name === "regenerate" && canRegenerate()) {
    await send(state.thread.events.findLast((event) => event.role === "user").text);
  } else if (name === "logout") {
    await fetch("/logout", { method: "POST", credentials: "same-origin" });
    localStorage.removeItem("career-last-conversation");
    window.location.reload();
  }
}

document.addEventListener("click", (event) => {
  const target = event.target.closest("[data-action]");
  if (target) action(target.dataset.action, target.dataset.value).catch((error) => toast(error.message));
});
$("navigation").addEventListener("click", (event) => {
  const item = event.target.closest("[data-page]");
  if (item) setPage(item.dataset.page);
});
async function createThread() {
  const { id } = await api("/conversations", { method: "POST" });
  await openThread(id);
  await refreshOverview();
  $("prompt").focus();
}
$("new").onclick = () => createThread().catch((error) => toast(error.message));
$("search-toggle").onclick = () => {
  $("search-box").hidden = !$("search-box").hidden;
  if (!$("search-box").hidden) $("history-search").focus();
};
$("history-search").oninput = (event) => {
  state.filter = event.target.value.trim().toLowerCase();
  renderHistory();
  refreshIcons();
};
$("theme").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
$("settings").onclick = () => showDialog("Workspace settings", `<div class="settings-list">
  <div><span>Appearance</span><button type="button" id="dialog-theme" class="ghost-button">Switch theme</button></div>
  ${state.loggedIn ? `<div><span>Account</span>${button("Sign out", "log-out", "logout")}</div>` : ""}
  </div>`);
$("dialog").addEventListener("click", (event) => {
  if (event.target.id === "dialog-theme") $("theme").click();
});
$("dialog-close").onclick = () => $("dialog").close();
$("sidebar-open").onclick = () => sidebar(true);
$("sidebar-close").onclick = () => sidebar(false);
$("scrim").onclick = () => sidebar(false);
$("attach").onclick = () => { $("file").dataset.immediate = "false"; $("file").click(); };
$("file").onchange = async (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    if (event.target.dataset.immediate === "true") await upload(file);
    else { setAttachment(file); $("prompt").focus(); }
  } catch (error) { toast(error.message); }
};
$("stop").onclick = async () => {
  try {
    await api(path() + "/stop", { method: "POST" });
    schedule();
  } catch (error) { toast(error.message); }
};
$("prompt").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});
$("composer").onsubmit = async (event) => {
  event.preventDefault();
  const text = $("prompt").value.trim();
  if (state.thread.busy || state.starting || (!text && !state.attachment)) return;
  try {
    if (state.attachment) {
      await upload(state.attachment);
      setAttachment(null);
      if (text) toast("CV upload started. Your message is ready to send afterward.");
    } else {
      await send(text);
      $("prompt").value = "";
    }
  } catch (error) { toast(error.message); }
};

$("actions").innerHTML = shortcuts.map(([title, desc, symbol, key, color]) =>
  `<button class="action-card" data-action="shortcut" data-value="${key}"><span class="action-icon ${color}">${icon(symbol)}</span>
  <span><strong>${title}</strong><small>${desc}</small></span></button>`).join("");
setTheme(localStorage.getItem("career-theme") === "light" ? "light" : "dark");
refreshOverview().then(async () => {
  const previous = localStorage.getItem("career-last-conversation");
  if (state.overview.conversations.some((item) => item.id === previous)) await openThread(previous);
}).catch((error) => { if (error.message !== "Sign in to continue.") toast(error.message); });
